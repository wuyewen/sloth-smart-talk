"""认证提供方：为每次 MCP 请求注入认证头。"""

from __future__ import annotations

from abc import ABC, abstractmethod


class AuthProvider(ABC):
    """认证提供方统一接口；principal_id 用于需要按用户隔离令牌的场景。"""

    @abstractmethod
    async def headers(self, principal_id: str = "default") -> dict[str, str]:
        """返回单次请求所需的认证头；不得记录或向外暴露其值。"""


class StaticHeaderAuth(AuthProvider):
    """直接复用静态请求头；无需取令牌或按用户刷新。"""

    def __init__(self, headers: dict[str, str] | None = None):
        self._headers = dict(headers or {})

    async def headers(self, principal_id: str = "default") -> dict[str, str]:
        return dict(self._headers)


class ApiKeyAuth(StaticHeaderAuth):
    """把 API Key 放入可配置请求头；masked 仅保留首尾字符用于展示。"""

    def __init__(self, config: dict):
        header = config.get("header_name") or "X-API-Key"
        prefix = config.get("prefix") or ""
        key = config.get("key") or ""
        self.masked = f"{key[:3]}---{key[-4:]}" if key else ""
        super().__init__({header: f"{prefix}{key}", **config.get("extra_headers", {})})


class BearerAuth(StaticHeaderAuth):
    """生成 Authorization: Bearer 请求头；masked 仅用于安全展示。"""

    def __init__(self, config: dict):
        token = config.get("token") or ""
        self.masked = f"{token[:3]}---{token[-4:]}" if token else ""
        super().__init__(
            {"Authorization": f"Bearer {token}", **config.get("extra_headers", {})}
        )
