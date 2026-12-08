"""端到端验证聊天请求调用 MCP 工具后能产出流式事件和完整运行记录。"""

import threading
from http.server import ThreadingHTTPServer

from fastapi.testclient import TestClient
from langchain_core.messages import ToolMessage

from app.api import app
from app.agent.nodes import decision as decision_module
from app.agent.nodes import synthesize as synthesize_module
from app.mcp.circuit_breaker import circuit_breakers
from app.mcp.registry import tool_registry
from tests.base import DatabaseTestCase
from tests.mcp.test_client import Handler

HEADERS = {"sec-fetch-site": "same-origin"}


class FakeResponse:
    """模拟模型响应，承载文本、工具调用与 token 统计。"""

    def __init__(self, content="", tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls or []
        self.usage_metadata = {"total_tokens": 20}


class FakeModel:
    """按是否收到 ToolMessage 返回工具调用或最终答案的假模型。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    def bind_tools(self, *_args, **_kwargs):
        return self

    async def ainvoke(self, messages):
        if any(isinstance(message, ToolMessage) for message in messages):
            return FakeResponse("本月销售额为 100 万元。")
        return FakeResponse(
            "",
            [
                {
                    "name": self.tool_name,
                    "args": {"month": "2026-12"},
                    "id": "call_revenue_1",
                    "type": "tool_call",
                }
            ],
        )


class AgentFlowTests(DatabaseTestCase):
    """共享前置条件：setUpClass 启动本地 MCP HTTP 服务，setUp 隔离数据库、重置注册表与熔断器并注入假模型。"""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        super().setUp()
        tool_registry.invalidate()
        circuit_breakers.reset()
        original_decision = decision_module.chat_model
        original_synthesize = synthesize_module.chat_model
        decision_module.chat_model = lambda *a, **k: FakeModel("sales_mcp__query_revenue")
        synthesize_module.chat_model = lambda *a, **k: FakeModel("sales_mcp__query_revenue")
        self._restore = (original_decision, original_synthesize)

    def tearDown(self):
        decision_module.chat_model, synthesize_module.chat_model = self._restore
        super().tearDown()

    def test_chat_invokes_mcp_tool_and_streams_answer(self):
        """验证聊天请求调用只读 MCP 工具后流式输出答案、落库 COMPLETED 并支持 Last-Event-ID 续播；前置条件为已创建无认证方式、刷新工具并标记 READ 风险。"""
        with TestClient(app) as client:
            auth = client.post(
                "/api/auth-methods",
                headers=HEADERS,
                json={"name": "无认证", "auth_type": "NONE", "config": {}},
            )
            self.assertEqual(auth.status_code, 201, auth.text)
            auth_method_id = auth.json()["id"]
            created = client.post(
                "/api/mcp/servers",
                headers=HEADERS,
                json={
                    "name": "销售 MCP",
                    "server_alias": "sales_mcp",
                    "domain_description": "销售数据域",
                    "transport_type": "streamable_http",
                    "endpoint_url": f"http://127.0.0.1:{self.port}/mcp",
                    "auth_method_id": auth_method_id,
                    "permission_mode": "read_only",
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            server_id = created.json()["id"]

            refreshed = client.post(
                f"/api/mcp/servers/{server_id}/refresh-tools", headers=HEADERS
            )
            self.assertEqual(refreshed.status_code, 200, refreshed.text)
            self.assertEqual(refreshed.json()["added"], 1)
            tools = client.get(f"/api/mcp/servers/{server_id}/tools", headers=HEADERS).json()
            patched = client.patch(
                f"/api/mcp/servers/{server_id}/tools/{tools[0]['id']}",
                headers=HEADERS,
                json={"risk_level": "READ"},
            )
            self.assertEqual(patched.status_code, 200, patched.text)

            chat = client.post(
                "/api/chat", headers=HEADERS, json={"message": "本月销售额是多少？"}
            ).json()
            stream = client.get(
                f"/api/runs/{chat['run_id']}/events", headers=HEADERS
            )
            self.assertIn("tool_call_completed", stream.text)
            self.assertIn("本月销售额为 100 万元", stream.text)
            run = client.get(f"/api/runs/{chat['run_id']}", headers=HEADERS).json()
            self.assertEqual(run["status"], "COMPLETED")
            self.assertEqual(run["total_tool_calls"], 1)

            replay = client.get(
                f"/api/runs/{chat['run_id']}/events",
                headers={**HEADERS, "Last-Event-ID": "2"},
            )
            self.assertIn("id: 3", replay.text)
            self.assertNotIn("id: 1\n", replay.text)
