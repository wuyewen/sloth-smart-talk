"""传输层接口，以及 HTTP 类传输共用的 SSE 帧解析。"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

AuthHeaders = Callable[[str], Awaitable[dict[str, str]]]


def parse_sse_events(text: str) -> list[dict]:
    """解析 SSE 文本块；data 能解析为 JSON 时保留结构，否则保留原始文本。"""

    events: list[dict] = []
    data_lines: list[str] = []
    event_name = "message"
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            if data_lines:
                body = "\n".join(data_lines)
                try:
                    events.append({"event": event_name, "data": json.loads(body)})
                except json.JSONDecodeError:
                    events.append({"event": event_name, "data": body})
            data_lines = []
            event_name = "message"
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        body = "\n".join(data_lines)
        try:
            events.append({"event": event_name, "data": json.loads(body)})
        except json.JSONDecodeError:
            events.append({"event": event_name, "data": body})
    return events


class Transport(ABC):
    """MCP 传输抽象；上层客户端只依赖 JSON-RPC 语义，不关心底层通道。"""

    def __init__(self, auth_headers: AuthHeaders, principal_id: str):
        self.auth_headers = auth_headers
        self.principal_id = principal_id
        self.initialized = False

    @abstractmethod
    async def connect(self) -> None:
        """建立传输连接；对于无连接模型的实现可以为空操作。"""

    @abstractmethod
    async def request(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        """发送 JSON-RPC 请求并返回 result 对象。"""

    @abstractmethod
    async def notify(self, method: str, params: dict | None = None) -> None:
        """发送 JSON-RPC 通知，不等待响应。"""

    async def close(self) -> None:
        """传输持有资源时由子类覆盖实现释放逻辑。"""
