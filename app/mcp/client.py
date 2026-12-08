"""统一的 MCP 客户端适配层；Agent 不直接依赖 MCP SDK 内部细节。"""

from __future__ import annotations

import asyncio

from sqlalchemy.orm import Session

from app.config.settings import settings
from app.database.models import MCPServerConfig
from app.mcp.auth.manager import AuthManager
from app.mcp.auth.oauth2 import OAuth2Auth
from app.mcp.errors import McpError, from_exception
from app.mcp.transports.base import Transport
from app.mcp.transports.sse import LegacySSETransport
from app.mcp.transports.stdio import StdioTransport
from app.mcp.transports.streamable_http import StreamableHTTPTransport
from app.security.encryption import read_sensitive_map
from app.security.ssrf import UnsafeTargetError, assert_no_dns_rebinding, resolve_and_validate

PROTOCOL_VERSION = "2025-06-18"


def create_transport(
    server: MCPServerConfig, principal_id: str = "default", session: Session | None = None
) -> Transport:
    """按服务器配置选择传输实现，并注入按 principal 生成认证头的回调。

    回调使 OAuth2 等认证方式能按实际请求身份取令牌；未显式传入身份时回退到
    客户端初始化时的 principal_id。
    """

    provider = AuthManager.for_server(server, session)

    async def auth_headers(pid: str) -> dict[str, str]:
        return await provider.headers(pid or principal_id)

    transport_type = (server.transport_type or "streamable_http").lower()
    if transport_type in {"streamable_http", "streamable-http", "http"}:
        return StreamableHTTPTransport(
            server.endpoint_url, auth_headers, principal_id, server.timeout_ms
        )
    if transport_type == "sse":
        return LegacySSETransport(
            server.endpoint_url, auth_headers, principal_id, server.timeout_ms
        )
    if transport_type == "stdio":
        return StdioTransport(
            server.command,
            server.args or [],
            auth_headers,
            principal_id,
            server.timeout_ms,
            read_sensitive_map(server.env, server.env_encrypted),
            server.working_dir,
        )
    raise McpError("MCP_CONNECTION_ERROR", f"不支持的传输协议: {transport_type}", retryable=False)


class MCPClient:
    """封装一次 MCP 会话：连接握手、工具发现、工具调用与资源关闭。"""

    def __init__(
        self,
        server: MCPServerConfig,
        principal_id: str = "default",
        session: Session | None = None,
    ):
        self.server = server
        self.principal_id = principal_id
        self.session = session
        self.transport = create_transport(server, principal_id, session)
        self.server_capabilities: dict = {}
        self.protocol_version = PROTOCOL_VERSION

    async def __aenter__(self) -> "MCPClient":
        await self.connect()
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.close()

    async def connect(self) -> None:
        """建立传输连接并完成 initialize 握手，记录协商版本与服务端能力。"""

        try:
            # 所有 HTTP 类传输在握手前统一做二次解析校验，缩小校验与连接之间的 DNS 窗口。
            if (self.server.transport_type or "").lower() != "stdio":
                assert_no_dns_rebinding(
                    self.server.endpoint_url, resolve_and_validate(self.server.endpoint_url)
                )
            await self.transport.connect()
            result = await self.transport.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "sloth-smart-talk", "version": "2.0.0"},
                },
                timeout=self.server.timeout_ms / 1000,
            )
            self.protocol_version = result.get("protocolVersion") or PROTOCOL_VERSION
            self.server_capabilities = result.get("capabilities") or {}
            await self.transport.notify("notifications/initialized", {})
        except UnsafeTargetError as exc:
            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=False) from exc
        except McpError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise from_exception(exc, self.server.server_alias) from exc

    async def list_tools(self) -> list[dict]:
        """按游标分页拉取工具；超过缓存上限四倍时中止，防止异常分页导致无限拉取。"""

        tools: list[dict] = []
        cursor: str | None = None
        while True:
            params: dict = {"cursor": cursor} if cursor else {}
            result = await self.transport.request(
                "tools/list", params, timeout=self.server.timeout_ms / 1000
            )
            tools.extend(result.get("tools") or [])
            cursor = result.get("nextCursor")
            if not cursor or len(tools) > settings.mcp.max_cached_tools * 4:
                if cursor:
                    raise McpError("MCP_PROTOCOL_ERROR", "工具分页数量超过上限")
                break
        return tools

    async def call_tool(self, name: str, arguments: dict) -> dict:
        """调用工具，并把 content、structuredContent 和 isError 归一化为内部字典。"""

        result = await self.transport.request(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=self.server.timeout_ms / 1000,
        )
        content = result.get("content")
        if not isinstance(content, list):
            content = []
        structured = result.get("structuredContent")
        return {
            "content": content,
            "structured_content": structured if isinstance(structured, (dict, list)) else None,
            "is_error": bool(result.get("isError")),
        }

    async def authorization_url(self, principal_id: str, state: str) -> str:
        """为 OAuth2 服务端生成授权地址；其他认证方式不支持该流程。"""

        provider = AuthManager.for_server(self.server, self.session)
        if not isinstance(provider, OAuth2Auth):
            raise McpError("MCP_AUTH_ERROR", "当前 MCP Server 未使用 OAuth2", retryable=False)
        return provider.authorization_url(principal_id, state)

    async def close(self) -> None:
        await self.transport.close()


async def with_timeout(awaitable, seconds: float, alias: str):
    """把 asyncio 超时统一转换为可重试的 MCP_TIMEOUT 错误。"""

    try:
        return await asyncio.wait_for(awaitable, timeout=seconds)
    except asyncio.TimeoutError as exc:
        raise McpError("MCP_TIMEOUT", f"{alias} 调用超时", retryable=True) from exc
