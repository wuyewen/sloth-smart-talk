"""验证 STDIO 传输能启动本地 MCP 脚本并完成工具发现与调用。"""

import os
import tempfile
import textwrap
import unittest

from app.database.engine import utcnow
from app.database.models import MCPServerConfig
from app.mcp.client import MCPClient

SERVER_SCRIPT = textwrap.dedent(
    """
    import json, sys
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if 'id' not in msg:
            continue
        method = msg.get('method')
        if method == 'initialize':
            result = {'protocolVersion': '2025-06-18', 'capabilities': {}}
        elif method == 'tools/list':
            result = {'tools': [{'name': 'ping_tool', 'description': 'ping', 'inputSchema': {'type': 'object', 'properties': {}}}]}
        elif method == 'tools/call':
            result = {'content': [{'type': 'text', 'text': 'pong'}], 'isError': False}
        else:
            result = {}
        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': result}) + '\\n')
        sys.stdout.flush()
    """
)


class StdioTransportTests(unittest.IsolatedAsyncioTestCase):
    """共享前置条件：setUp 在临时目录写入假 MCP 脚本，配置通过 python3 启动该脚本。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.script = os.path.join(self.temp.name, "mcp_server.py")
        with open(self.script, "w", encoding="utf-8") as handle:
            handle.write(SERVER_SCRIPT)

    def tearDown(self):
        self.temp.cleanup()

    def _config(self) -> MCPServerConfig:
        """构造通过 python3 启动临时假 MCP 脚本的只读配置。"""
        now = utcnow()
        return MCPServerConfig(
            id="mcp_stdio", name="STDIO", server_alias="local_mcp", domain_description="本地",
            transport_type="stdio", endpoint_url="", command="python3",
            args=["-u", self.script], env={}, working_dir="", timeout_ms=5000,
            failure_threshold=5, permission_mode="read_only", auth_method_id=None,
            headers={}, enabled=True, status="DISCONNECTED",
            last_error="", created_at=now, updated_at=now,
        )

    async def test_stdio_initialize_and_call(self):
        """验证 STDIO 客户端能发现 ping_tool 并拿到文本结果 pong；前置条件为临时脚本已写入并能被 python3 执行。"""
        async with MCPClient(self._config()) as client:
            tools = await client.list_tools()
            self.assertEqual(tools[0]["name"], "ping_tool")
            result = await client.call_tool("ping_tool", {})
            self.assertEqual(result["content"][0]["text"], "pong")
