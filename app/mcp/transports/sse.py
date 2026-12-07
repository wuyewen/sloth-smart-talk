"""兼容旧版 MCP Server 的 HTTP + SSE 传输。"""

from __future__ import annotations

import asyncio
import itertools
from urllib.parse import urljoin, urlparse

import httpx

from app.config.settings import settings
from app.mcp.errors import McpError, from_status, parse_jsonrpc_error
from app.mcp.transports.base import AuthHeaders, Transport, parse_sse_events
from app.security.ssrf import UnsafeTargetError, resolve_and_validate


class LegacySSETransport(Transport):
    """GET 长连接承载响应，请求 POST 到服务端公布的 endpoint。"""

    def __init__(
        self,
        endpoint_url: str,
        auth_headers: AuthHeaders,
        principal_id: str,
        timeout_ms: int = 15000,
    ):
        super().__init__(auth_headers, principal_id)
        self.endpoint_url = endpoint_url
        self.timeout_ms = timeout_ms
        self.post_url = ""
        self.ids = itertools.count(1)
        self._client: httpx.AsyncClient | None = None
        self._reader: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._endpoint_ready = asyncio.Event()
        self._failure = ""

    async def connect(self) -> None:
        """建立 GET 长连接并启动后台读取任务；endpoint 就绪由请求路径等待。"""

        if self._client is not None:
            return
        try:
            resolve_and_validate(self.endpoint_url)
        except UnsafeTargetError as exc:
            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=False) from exc
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(None, connect=self.timeout_ms / 1000),
            follow_redirects=False,
            headers={"Accept": "text/event-stream"},
        )
        self._reader = asyncio.create_task(self._read_stream())

    async def _read_stream(self) -> None:
        """按 SSE 分帧读取事件；异常时唤醒所有等待中的请求。"""

        assert self._client is not None
        try:
            async with self._client.stream(
                "GET", self.endpoint_url, headers=await self.auth_headers(self.principal_id)
            ) as response:
                if response.status_code >= 400:
                    raise from_status(response.status_code, await response.aread(), "")
                buffer = ""
                async for chunk in response.aiter_text():
                    buffer += chunk
                    while "\n\n" in buffer:
                        block, buffer = buffer.split("\n\n", 1)
                        for event in parse_sse_events(block + "\n\n"):
                            self._handle_event(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 将异常传递给等待中的请求
            self._failure = str(exc)
            self._endpoint_ready.set()
            for future in list(self._pending.values()):
                if not future.done():
                    future.set_exception(
                        McpError("MCP_CONNECTION_ERROR", str(exc), retryable=True)
                    )

    def _handle_event(self, event: dict) -> None:
        """处理 endpoint 公告和 JSON-RPC 响应，按 id 唤醒对应请求。"""

        data = event["data"]
        if event["event"] == "endpoint" and isinstance(data, str):
            candidate = urljoin(self.endpoint_url, data)
            # 禁止服务端把请求重定向到不同源，避免绕过目标校验。
            if urlparse(candidate).netloc != urlparse(self.endpoint_url).netloc:
                self._failure = "SSE endpoint points to a different origin"
            else:
                self.post_url = candidate
            self._endpoint_ready.set()
            return
        if not isinstance(data, dict):
            return
        request_id = data.get("id")
        if request_id in self._pending and not self._pending[request_id].done():
            if "error" in data:
                self._pending[request_id].set_exception(parse_jsonrpc_error(data))
            else:
                self._pending[request_id].set_result(data.get("result") or {})

    async def request(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        """等待 endpoint 就绪后 POST 请求，并等待 GET 流返回同 id 的结果。"""

        await self.connect()
        try:
            await asyncio.wait_for(self._endpoint_ready.wait(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise McpError("MCP_TIMEOUT", "SSE endpoint 事件超时", retryable=True) from exc
        if self._failure:
            raise McpError("MCP_CONNECTION_ERROR", self._failure, retryable=False)
        assert self._client is not None
        request_id = next(self.ids)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message: dict = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            response = await self._client.post(
                self.post_url,
                json=message,
                headers=await self.auth_headers(self.principal_id),
                timeout=timeout,
            )
            if response.status_code >= 400:
                raise from_status(response.status_code, response.text, "")
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(request_id, None)

    async def notify(self, method: str, params: dict | None = None) -> None:
        """发送无 id 的通知；通道未就绪时直接报错。"""

        await self.connect()
        if not self._endpoint_ready.is_set():
            raise McpError("MCP_PROTOCOL_ERROR", "SSE 通道尚未就绪")
        message: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        assert self._client is not None
        response = await self._client.post(
            self.post_url,
            json=message,
            headers=await self.auth_headers(self.principal_id),
        )
        if response.status_code >= 400:
            raise from_status(response.status_code, response.text, "")

    async def close(self) -> None:
        """取消后台读取任务并关闭 HTTP 客户端。"""

        if self._reader:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):
                pass
            self._reader = None
        if self._client:
            await self._client.aclose()
            self._client = None
