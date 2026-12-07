"""工具路由：解析命名空间工具名、执行权限/熔断准入，并通过 MCP 适配层调用。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.config.settings import settings
from app.mcp.circuit_breaker import circuit_breakers
from app.mcp.client import MCPClient
from app.mcp.errors import McpError
from app.mcp.registry import tool_registry
from app.security.permission import decide
from app.security.ssrf import UnsafeTargetError, resolve_and_validate

APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


@dataclass
class RoutedTool:
    """已解析的工具调用上下文，包含权限决策与熔断所需的服务端别名。"""

    name: str
    original_name: str
    server_id: str
    server_alias: str
    server_name: str
    risk_level: str
    arguments: dict
    decision: str
    decision_reason: str


class ToolRouter:
    """路由入口；并发信号量按 server_alias 隔离，避免单个服务端被压垮。"""

    def __init__(self):
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    def _semaphore(self, alias: str) -> asyncio.Semaphore:
        """按别名懒加载信号量，把并发限制作用到单个 MCP Server。"""

        if alias not in self._semaphores:
            self._semaphores[alias] = asyncio.Semaphore(settings.agent.max_server_concurrency)
        return self._semaphores[alias]

    def resolve(
        self,
        name: str,
        arguments: dict,
        user_id: str,
        session: Session,
    ) -> RoutedTool:
        """校验工具、服务端、命名空间、权限与熔断状态，生成可执行调用描述。"""

        tool = tool_registry.get(name, session)
        if tool is None:
            raise McpError("MCP_TOOL_NOT_FOUND", f"工具不存在或已从注册中心移除: {name}", retryable=False)
        server = tool_registry.server_for(tool.server_id, session)
        if server is None or not server.enabled:
            raise McpError("MCP_SERVER_UNAVAILABLE", f"MCP Server 已停用: {tool.server_id}", retryable=False)
        if not tool.enabled or not tool.available:
            raise McpError(
                "MCP_TOOL_NOT_FOUND",
                tool.unavailable_reason or "工具不可用",
                server_alias=server.server_alias,
                tool_name=name,
                retryable=False,
            )
        # 工具名必须严格是 alias__原名，额外分隔符或不匹配别名都视为解析失败。
        if "___" in name or not name.startswith(f"{server.server_alias}__"):
            raise McpError("MCP_PROTOCOL_ERROR", "命名空间解析失败", retryable=False)

        permission = decide(session, user_id, server, tool)
        if permission.action == "DENY":
            raise McpError(
                "MCP_AUTH_ERROR",
                permission.reason,
                server_alias=server.server_alias,
                tool_name=name,
                retryable=False,
            )
        breaker = circuit_breakers.get(server.server_alias)
        if not breaker.allow():
            raise McpError(
                "MCP_CIRCUIT_OPEN",
                f"MCP Server {server.server_alias} 处于熔断状态",
                server_alias=server.server_alias,
                tool_name=name,
                retryable=True,
            )
        return RoutedTool(
            name=name,
            original_name=tool.original_tool_name,
            server_id=server.id,
            server_alias=server.server_alias,
            server_name=server.name,
            risk_level=tool.risk_level,
            arguments=arguments or {},
            decision=permission.action,
            decision_reason=permission.reason,
        )

    async def invoke(self, routed: RoutedTool, principal_id: str, session: Session) -> dict:
        """执行已解析工具：非 STDIO 目标先做 SSRF 校验，READ 工具可重试。

        只有可重试错误才累计熔断失败；工具返回的 isError 属于业务错误，不触发重试。
        """

        server = tool_registry.server_for(routed.server_id, session)
        if server is None:
            raise McpError("MCP_SERVER_UNAVAILABLE", "MCP Server 配置已删除", retryable=False)
        breaker = circuit_breakers.get(routed.server_alias)
        attempts = 1
        if routed.risk_level == "READ":
            attempts += settings.agent.max_retries

        last_error: McpError | None = None
        async with self._semaphore(routed.server_alias):
            for attempt in range(attempts):
                try:
                    if server.transport_type != "stdio":
                        try:
                            resolve_and_validate(server.endpoint_url)
                        except UnsafeTargetError as exc:
                            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=False) from exc
                    async with MCPClient(server, principal_id, session) as client:
                        result = await client.call_tool(routed.original_name, routed.arguments)
                    breaker.record_success()
                    if result["is_error"]:
                        raise McpError(
                            "MCP_TOOL_EXECUTION_ERROR",
                            "MCP Tool 返回错误",
                            server_alias=routed.server_alias,
                            tool_name=routed.name,
                            retryable=False,
                            details=result["content"][:5],
                        )
                    return result
                except McpError as exc:
                    last_error = exc
                    if exc.retryable:
                        breaker.record_failure()
                    if attempt + 1 < attempts and exc.retryable:
                        await asyncio.sleep(min(2 ** attempt, 4))
                        continue
                    break
        assert last_error is not None
        raise last_error


tool_router = ToolRouter()
