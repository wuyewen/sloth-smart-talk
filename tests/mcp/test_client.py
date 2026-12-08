"""验证 Streamable HTTP 传输的初始化、工具发现、调用及 JSON-RPC 错误归一。"""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.database.engine import utcnow
from app.database.models import MCPServerConfig
from app.mcp.client import MCPClient
from app.mcp.errors import McpError

TOOLS = [
    {
        "name": "query_revenue",
        "description": "查询销售额",
        "inputSchema": {"type": "object", "properties": {"month": {"type": "string"}}},
    }
]


class Handler(BaseHTTPRequestHandler):
    """本地假 MCP HTTP 处理器，按方法返回协议响应并抑制访问日志。"""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        message = json.loads(self.rfile.read(length) or b"{}")
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        method = message.get("method")
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = {
                "content": [{"type": "text", "text": '{"revenue": 100}'}],
                "structuredContent": {"revenue": 100},
                "isError": False,
            }
        elif method == "ping":
            result = {}
        else:
            payload = json.dumps(
                {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "Method not found"}}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        payload = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Mcp-Session-Id", "session-1")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


class StreamableHTTPTests(unittest.IsolatedAsyncioTestCase):
    """共享前置条件：setUpClass 启动支持 initialize、tools/list、tools/call 与 ping 的本地假 MCP 服务。"""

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

    def _config(self) -> MCPServerConfig:
        """构造指向本地假服务的只读 MCP 配置。"""
        now = utcnow()
        return MCPServerConfig(
            id="mcp_fake", name="Fake", server_alias="fake_mcp", domain_description="测试域",
            transport_type="streamable_http", endpoint_url=f"http://127.0.0.1:{self.port}/mcp",
            command="", args=[], env={}, working_dir="", timeout_ms=5000, failure_threshold=5,
            permission_mode="read_only", auth_method_id=None, headers={},
            enabled=True, status="DISCONNECTED", last_error="", created_at=now, updated_at=now,
        )

    async def test_initialize_discover_and_call(self):
        """验证 Streamable HTTP 客户端能完成初始化、拿到会话 ID、发现工具并调用工具；前置条件为假服务返回对应 JSON-RPC 结果。"""
        async with MCPClient(self._config()) as client:
            self.assertEqual(client.protocol_version, "2025-06-18")
            self.assertEqual(client.transport.session_id, "session-1")
            tools = await client.list_tools()
            self.assertEqual(tools[0]["name"], "query_revenue")
            result = await client.call_tool("query_revenue", {"month": "2026-12"})
            self.assertEqual(result["structured_content"], {"revenue": 100})
            self.assertFalse(result["is_error"])

    async def test_jsonrpc_error_is_normalized(self):
        """验证未知方法的 JSON-RPC 错误被归一为 MCP_TOOL_NOT_FOUND；前置条件为假服务对该请求返回 Method not found 错误。"""
        async with MCPClient(self._config()) as client:
            with self.assertRaises(McpError) as ctx:
                await client.transport.request("unknown/method", {})
            self.assertEqual(ctx.exception.error_type, "MCP_TOOL_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
