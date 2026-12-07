"""进程内工具注册缓存：按命名空间查找，并通过 TTL 与失效通知保持数据新鲜。"""

from __future__ import annotations

import threading
import time

from sqlalchemy.orm import Session

from app.database.models import MCPServerConfig, MCPToolRegistry
from app.database.repositories import list_servers, list_tools
from app.mcp.client import MCPClient
from app.mcp.discovery import discover_tools

CACHE_TTL_SECONDS = 60


class ToolRegistry:
    """以命名空间工具名为键的进程内缓存；读路径只在 TTL 到期时回源数据库。"""

    def __init__(self):
        self._tools: dict[str, MCPToolRegistry] = {}
        self._servers: dict[str, MCPServerConfig] = {}
        self._loaded_at = 0.0
        self._lock = threading.RLock()

    def reload(self, session: Session, force: bool = False) -> None:
        """按 TTL 重新加载服务器与工具；force=True 用于发现后强制刷新。"""

        with self._lock:
            if not force and self._tools and time.time() - self._loaded_at < CACHE_TTL_SECONDS:
                return
            self._servers = {server.id: server for server in list_servers(session)}
            self._tools = {
                tool.namespaced_tool_name: tool for tool in list_tools(session)
            }
            self._loaded_at = time.time()

    def invalidate(self, server_id: str | None = None) -> None:
        """清除缓存，使下次读取回源；可仅失效单个服务器相关条目。"""

        with self._lock:
            if server_id:
                self._servers.pop(server_id, None)
                for name, tool in list(self._tools.items()):
                    if tool.server_id == server_id:
                        self._tools.pop(name, None)
            self._loaded_at = 0.0

    def get(self, name: str, session: Session) -> MCPToolRegistry | None:
        """按完整命名空间名查找工具；未找到返回 None，由调用方决定错误类型。"""

        self.reload(session)
        with self._lock:
            return self._tools.get(name)

    def server_for(self, server_id: str, session: Session) -> MCPServerConfig | None:
        self.reload(session)
        with self._lock:
            return self._servers.get(server_id)

    def all(self, session: Session) -> list[MCPToolRegistry]:
        """返回所有缓存工具（含不可用项），供治理接口展示与筛选。"""

        self.reload(session)
        with self._lock:
            return list(self._tools.values())

    async def refresh_server(
        self, session: Session, server: MCPServerConfig, risk_overrides: dict[str, str] | None = None
    ) -> dict:
        """重新发现指定服务器工具，随后失效缓存并强制重载，使结果立即可见。"""

        async with MCPClient(server, "default", session) as client:
            summary = await discover_tools(session, server, client, risk_overrides)
        self.invalidate(server.id)
        self.reload(session, force=True)
        return summary

    def agent_tools(self, session: Session) -> list[dict]:
        """生成 Function Calling 工具定义；描述中拼接业务数据源，帮助模型选择工具。"""
        definitions: list[dict] = []
        for tool in self.all(session):
            server = self.server_for(tool.server_id, session)
            if not server or not server.enabled or not tool.enabled or not tool.available:
                continue
            source = f"[数据源: {server.name} - {server.domain_description or '未标注业务域'}] "
            definitions.append(
                {
                    "name": tool.namespaced_tool_name,
                    "description": (source + tool.description)[:2000],
                    "parameters": tool.normalized_schema,
                    "risk_level": tool.risk_level,
                }
            )
        return definitions


tool_registry = ToolRegistry()
