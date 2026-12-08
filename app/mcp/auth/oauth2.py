"""OAuth2 认证提供方：按 principal 缓存令牌，并支持刷新与客户端凭证模式。"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from urllib.parse import urlencode

import httpx

from app.database.engine import session_scope, utcnow
from app.database.models import MCPOAuthToken
from app.database.repositories import new_id, oauth_token
from app.mcp.auth.base import AuthProvider
from app.mcp.errors import McpError
from app.security.encryption import decrypt, encrypt
from app.security.ssrf import UnsafeTargetError, assert_no_dns_rebinding, resolve_and_validate

# 提前刷新的安全边界，避免令牌在请求途中过期。
REFRESH_MARGIN_SECONDS = 60


class OAuth2Auth(AuthProvider):
    """按 principal 隔离令牌与刷新锁；同一用户并发刷新只触发一次。"""

    def __init__(self, server_id: str, config: dict):
        self.server_id = server_id
        self.config = config
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, principal_id: str) -> asyncio.Lock:
        """为每个身份提供独立刷新锁，避免不同用户相互阻塞。"""

        return self._locks.setdefault(principal_id, asyncio.Lock())

    def authorization_url(self, principal_id: str, state: str) -> str:
        """生成授权码流程的跳转地址；空参数被剔除，state 由调用方校验。"""

        base = self.config.get("authorization_url", "")
        if not base:
            raise McpError("MCP_AUTH_ERROR", "authorization_url 未配置", retryable=False)
        params = {
            "response_type": "code",
            "client_id": self.config.get("client_id", ""),
            "redirect_uri": self.config.get("redirect_uri", ""),
            "scope": self.config.get("scope", ""),
            "audience": self.config.get("audience", ""),
            "state": state,
            "resource": self.config.get("resource", ""),
        }
        return base + ("&" if "?" in base else "?") + urlencode(
            {key: value for key, value in params.items() if value}
        )

    async def exchange_code(
        self, principal_id: str, code: str, state: str, expected_state: str
    ) -> None:
        """用授权码换取令牌，state 通过后才写入该 principal 的令牌缓存。"""

        if not state or state != expected_state:
            raise McpError("MCP_AUTH_ERROR", "OAuth2 state 校验失败", retryable=False)
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.get("redirect_uri", ""),
            "client_id": self.config.get("client_id", ""),
            "client_secret": self.config.get("client_secret", ""),
        }
        token = await self._fetch(data)
        self._save(principal_id, token)

    async def headers(self, principal_id: str = "default") -> dict[str, str]:
        """返回当前有效的 Authorization 头，必要时先刷新令牌。"""

        token = await self._valid_token(principal_id)
        return {"Authorization": f"{token.get('token_type') or 'Bearer'} {token['access_token']}"}

    async def _valid_token(self, principal_id: str) -> dict:
        """读取缓存令牌；接近过期时加锁刷新，刷新失败回退客户端凭证。"""

        with session_scope() as session:
            row = oauth_token(session, self.server_id, principal_id)
            cached = None
            if row:
                cached = {
                    "access_token": decrypt(row.access_token_encrypted),
                    "refresh_token": decrypt(row.refresh_token_encrypted)
                    if row.refresh_token_encrypted
                    else "",
                    "token_type": row.token_type,
                    "expires_at": row.expires_at.timestamp(),
                    "scope": row.scope,
                }
        if cached and cached["expires_at"] - time.time() > REFRESH_MARGIN_SECONDS:
            return cached

        async with self._lock(principal_id):
            # 获取锁后再次检查，确保同一身份的并发调用只刷新一次。
            with session_scope() as session:
                row = oauth_token(session, self.server_id, principal_id)
                if row and row.expires_at.timestamp() - time.time() > REFRESH_MARGIN_SECONDS:
                    return {
                        "access_token": decrypt(row.access_token_encrypted),
                        "refresh_token": decrypt(row.refresh_token_encrypted)
                        if row.refresh_token_encrypted
                        else "",
                        "token_type": row.token_type,
                        "expires_at": row.expires_at.timestamp(),
                    }
                refresh_token = decrypt(row.refresh_token_encrypted) if row and row.refresh_token_encrypted else ""

            if refresh_token:
                data = {
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": self.config.get("client_id", ""),
                    "client_secret": self.config.get("client_secret", ""),
                }
                try:
                    token = await self._fetch(data)
                except McpError:
                    token = await self._client_credentials()
            else:
                token = await self._client_credentials()
            self._save(principal_id, token)
            return token

    async def _client_credentials(self) -> dict:
        """无刷新令牌时使用客户端凭证；授权码模式则要求用户重新授权。"""

        if self.config.get("grant_type") == "authorization_code":
            raise McpError("MCP_AUTH_ERROR", "授权已失效，需要重新授权", retryable=False)
        return await self._fetch(
            {
                "grant_type": "client_credentials",
                "client_id": self.config.get("client_id", ""),
                "client_secret": self.config.get("client_secret", ""),
                "scope": self.config.get("scope", ""),
                "audience": self.config.get("audience", ""),
            }
        )

    async def _fetch(self, data: dict) -> dict:
        """请求令牌端点并把响应归一化为带过期时间的字典。"""

        token_url = self.config.get("token_url", "")
        if not token_url:
            raise McpError("MCP_AUTH_ERROR", "token_url 未配置", retryable=False)
        # 令牌端点与 MCP 端点同等对待：地址校验 + 连接前二次解析，禁止重定向绕过。
        try:
            assert_no_dns_rebinding(token_url, resolve_and_validate(token_url))
        except UnsafeTargetError as exc:
            raise McpError("MCP_AUTH_ERROR", f"OAuth2 Token URL 不安全: {exc}", retryable=False) from exc
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                response = await client.post(
                    token_url,
                    data={key: value for key, value in data.items() if value},
                    headers={"Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            raise McpError("MCP_AUTH_ERROR", f"OAuth2 Token 请求失败: {exc}", retryable=True) from exc
        if response.status_code >= 400:
            raise McpError(
                "MCP_AUTH_ERROR",
                f"OAuth2 Token 请求失败: HTTP {response.status_code}",
                retryable=response.status_code >= 500 or response.status_code == 429,
                http_status=response.status_code,
            )
        payload = response.json()
        expires_in = int(payload.get("expires_in") or 3600)
        return {
            "access_token": payload["access_token"],
            "refresh_token": payload.get("refresh_token", ""),
            "token_type": payload.get("token_type", "Bearer"),
            "expires_at": time.time() + expires_in,
            "scope": payload.get("scope", self.config.get("scope", "")),
        }

    def _save(self, principal_id: str, token: dict) -> None:
        """按 principal upsert 令牌；访问与刷新令牌均加密存储。"""

        with session_scope() as session:
            row = oauth_token(session, self.server_id, principal_id)
            if row is None:
                row = MCPOAuthToken(
                    id=new_id("row"), server_id=self.server_id, principal_id=principal_id
                )
                session.add(row)
            row.access_token_encrypted = encrypt(token["access_token"])
            row.refresh_token_encrypted = encrypt(token["refresh_token"]) if token["refresh_token"] else ""
            row.token_type = token.get("token_type") or "Bearer"
            row.expires_at = utcnow() + timedelta(seconds=max(1, int(token["expires_at"] - time.time())))
            row.scope = token.get("scope", "")
            row.updated_at = utcnow()
