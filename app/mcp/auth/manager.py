"""根据托管 AuthMethod 构建对应的认证提供方。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.database.engine import session_scope
from app.database.models import MCPServerConfig
from app.mcp.auth.base import ApiKeyAuth, AuthProvider, BearerAuth, StaticHeaderAuth
from app.mcp.auth.method_service import load_config
from app.mcp.auth.oauth2 import OAuth2Auth
from app.mcp.errors import McpError
from app.security.encryption import read_sensitive_map


class AuthManager:
    """把数据库中的认证配置转换为运行时 AuthProvider。"""

    @staticmethod
    def for_server(server: MCPServerConfig, session: Session | None = None) -> AuthProvider:
        """读取服务器绑定的认证方式；未传 session 时自行管理短会话。"""

        if session is not None:
            return AuthManager._build(server, session)
        with session_scope() as owned_session:
            return AuthManager._build(server, owned_session)

    @staticmethod
    def _build(server: MCPServerConfig, session: Session) -> AuthProvider:
        """按认证类型分发；CUSTOM_HEADER 会合并服务器静态头与方法配置头。"""

        headers = read_sensitive_map(server.headers, server.headers_encrypted)
        auth_type, config, headers = load_config(session, server.auth_method_id, headers)
        if auth_type == "NONE":
            return StaticHeaderAuth(headers)
        if auth_type == "API_KEY":
            return ApiKeyAuth(config)
        if auth_type == "BEARER":
            return BearerAuth(config)
        if auth_type == "CUSTOM_HEADER":
            return StaticHeaderAuth({**headers, **config.get("headers", {})})
        if auth_type == "OAUTH2":
            return OAuth2Auth(server.id, config)
        raise McpError("MCP_AUTH_ERROR", f"不支持的认证类型: {auth_type}", retryable=False)
