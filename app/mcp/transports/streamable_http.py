"""MCP Streamable HTTP 传输：响应可以是 JSON，也可以是服务端 SSE 流。"""

from __future__ import annotations

import itertools
import json

import httpx

from app.mcp.errors import McpError, from_status, parse_jsonrpc_error
from app.mcp.transports.base import AuthHeaders, Transport, parse_sse_events


class StreamableHTTPTransport(Transport):
    """POST 请求统一走同一端点，并保存服务端下发的 Mcp-Session-Id。"""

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
        self.session_id = ""
        self._ids = itertools.count(1)
        self._client: httpx.AsyncClient | None = None

    async def connect(self) -> None:
        """懒加载 HTTP 客户端，并接受 JSON 与 SSE 两种响应类型。"""

        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_ms / 1000),
                follow_redirects=False,
                headers={"Accept": "application/json, text/event-stream"},
            )

    def _headers(self, extra: dict[str, str]) -> dict[str, str]:
        """合并会话头与认证头；认证头由回调动态生成。"""

        headers = {"Content-Type": "application/json"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        headers.update(extra)
        return headers

    async def request(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        """发送带 id 的 JSON-RPC 请求，并把 HTTP/JSON-RPC 错误转成 McpError。"""

        await self.connect()
        request_id = next(self._ids)
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        assert self._client is not None
        try:
            response = await self._client.post(
                self.endpoint_url,
                json=message,
                headers=self._headers(await self.auth_headers(self.principal_id)),
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise McpError("MCP_TIMEOUT", f"{method} 调用超时", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=True) from exc

        if sid := response.headers.get("Mcp-Session-Id"):
            self.session_id = sid
        if response.status_code >= 400:
            raise from_status(response.status_code, response.text, "")

        payload = await self._decode(response, request_id)
        if "error" in payload:
            raise parse_jsonrpc_error(payload)
        result = payload.get("result")
        if not isinstance(result, dict):
            raise McpError("MCP_PROTOCOL_ERROR", f"{method} 响应缺少 result")
        return result

    async def _decode(self, response: httpx.Response, request_id: int) -> dict:
        """从 JSON 或 SSE 响应中定位与请求 id 匹配的 JSON-RPC 负载。"""

        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            events = parse_sse_events(response.text)
            for event in events:
                data = event["data"]
                if isinstance(data, dict) and data.get("id") == request_id:
                    return data
            raise McpError("MCP_PROTOCOL_ERROR", "SSE 响应中没有匹配的 JSON-RPC 结果")
        if not response.content:
            raise McpError("MCP_PROTOCOL_ERROR", "空响应")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise McpError("MCP_PROTOCOL_ERROR", "响应不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise McpError("MCP_PROTOCOL_ERROR", "响应格式错误")
        return payload

    async def notify(self, method: str, params: dict | None = None) -> None:
        """发送无 id 的 JSON-RPC 通知，仅检查 HTTP 状态。"""

        await self.connect()
        message: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        assert self._client is not None
        try:
            response = await self._client.post(
                self.endpoint_url,
                json=message,
                headers=self._headers(await self.auth_headers(self.principal_id)),
            )
        except httpx.HTTPError as exc:
            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=True) from exc
        if response.status_code >= 400:
            raise from_status(response.status_code, response.text, "")

    async def close(self) -> None:
        """释放底层 HTTP 客户端。"""

        if self._client:
            await self._client.aclose()
            self._client = None
