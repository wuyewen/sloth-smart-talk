"""验证工具路由的命名空间解析、权限决策、熔断拦截与业务数据源标注。"""

from app.database.engine import session_scope, utcnow
from app.database.models import MCPServerConfig, MCPToolRegistry
from app.database.repositories import add
from app.mcp.circuit_breaker import circuit_breakers
from app.mcp.errors import McpError
from app.mcp.registry import tool_registry
from app.mcp.router import tool_router
from tests.base import DatabaseTestCase


class RouterTests(DatabaseTestCase):
    """共享前置条件：setUp 重置熔断器和工具缓存，并创建启用的销售 MCP 服务及只读工具。"""

    def setUp(self):
        super().setUp()
        circuit_breakers.reset()
        tool_registry.invalidate()
        now = utcnow()
        with session_scope() as session:
            self.server = add(
                session,
                MCPServerConfig(
                    id="mcp_1", name="销售", server_alias="sales_mcp", domain_description="销售域",
                    transport_type="streamable_http", endpoint_url="http://127.0.0.1:9/mcp",
                    command="", args=[], env={}, working_dir="", timeout_ms=1000,
                    failure_threshold=5, permission_mode="confirm_write", auth_method_id=None,
                    headers={}, enabled=True, status="CONNECTED",
                    last_error="", created_at=now, updated_at=now,
                ),
            )
            self.tool = add(
                session,
                MCPToolRegistry(
                    id="tool_1", server_id=self.server.id, original_tool_name="query_revenue",
                    namespaced_tool_name="sales_mcp__query_revenue", description="查询销售额",
                    original_schema={}, normalized_schema={"type": "object", "properties": {}},
                    schema_hash="abc", risk_level="READ", risk_explicit=True, enabled=True,
                    available=True, unavailable_reason="", last_discovered_at=now,
                    created_at=now, updated_at=now,
                ),
            )

    def test_resolve_namespace_and_permission(self):
        """验证命名空间工具名能解析回原名与数据源别名，并因 READ 风险得到 ALLOW；前置条件为 setUp 已注册只读工具。"""
        with session_scope() as session:
            routed = tool_router.resolve(
                "sales_mcp__query_revenue", {"month": "2026-12"}, "u1", session
            )
        self.assertEqual(routed.original_name, "query_revenue")
        self.assertEqual(routed.server_alias, "sales_mcp")
        self.assertEqual(routed.decision, "ALLOW")

    def test_missing_tool(self):
        """验证未注册工具抛 MCP_TOOL_NOT_FOUND；前置条件为使用同一命名空间下的缺失工具名。"""
        with session_scope() as session:
            with self.assertRaises(McpError) as ctx:
                tool_router.resolve("sales_mcp__missing", {}, "u1", session)
        self.assertEqual(ctx.exception.error_type, "MCP_TOOL_NOT_FOUND")

    def test_write_requires_approval_in_confirm_mode(self):
        """验证 confirm_write 模式下 WRITE 风险工具决策为 APPROVE；前置条件为将已注册工具风险改为 WRITE 并使缓存失效。"""
        with session_scope() as session:
            tool = session.get(MCPToolRegistry, self.tool.id)
            tool.risk_level = "WRITE"
            session.flush()
            tool_registry.invalidate()
            routed = tool_router.resolve("sales_mcp__query_revenue", {}, "u1", session)
        self.assertEqual(routed.decision, "APPROVE")

    def test_open_circuit_blocks_call(self):
        """验证熔断达到阈值后工具调用被拦截并抛 MCP_CIRCUIT_OPEN；前置条件为对 sales_mcp 连续记录 5 次失败。"""
        circuit_breakers.get("sales_mcp").record_failure()
        circuit_breakers.get("sales_mcp").record_failure()
        circuit_breakers.get("sales_mcp").record_failure()
        circuit_breakers.get("sales_mcp").record_failure()
        circuit_breakers.get("sales_mcp").record_failure()
        with session_scope() as session:
            with self.assertRaises(McpError) as ctx:
                tool_router.resolve("sales_mcp__query_revenue", {}, "u1", session)
        self.assertEqual(ctx.exception.error_type, "MCP_CIRCUIT_OPEN")

    def test_agent_tools_include_business_source(self):
        """验证 agent 工具描述包含业务数据源与域描述；前置条件为 setUp 已注册销售域工具。"""
        with session_scope() as session:
            definitions = tool_registry.agent_tools(session)
        self.assertEqual(len(definitions), 1)
        self.assertIn("[数据源: 销售 - 销售域]", definitions[0]["description"])
