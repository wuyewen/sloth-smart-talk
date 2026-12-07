"""统一的 MCP 错误类型与异常归一化，供路由、诊断和 API 层消费。"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

# 仅这些错误类型默认可重试；其他类型保持不可重试，避免写操作被误重试。
RETRYABLE = {
    "MCP_TIMEOUT",
    "MCP_CONNECTION_ERROR",
    "MCP_SERVER_UNAVAILABLE",
    "MCP_RATE_LIMITED",
    "MCP_CIRCUIT_OPEN",
}
# HTTP 状态码到错误类型的稳定映射；未知 4xx 归类为协议错误。
STATUS_TO_TYPE = {
    401: "MCP_AUTH_ERROR",
    403: "MCP_AUTH_ERROR",
    404: "MCP_TOOL_NOT_FOUND",
    429: "MCP_RATE_LIMITED",
}


@dataclass
class McpError(Exception):
    """携带错误类型、调用上下文与重试建议的 MCP 异常。

    details 用于安全传递结构化上下文，避免把原始异常对象暴露给上层。
    """

    error_type: str
    message: str
    server_alias: str = ""
    tool_name: str = ""
    retryable: bool = False
    http_status: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.error_type}] {self.message}"

    def to_dict(self) -> dict[str, Any]:
        """转换为可序列化字典，供 API 与诊断结果输出。"""

        return asdict(self)


def from_status(status: int, body: str, alias: str = "") -> McpError:
    """把 HTTP 响应转换为 McpError；5xx 视为可重试。"""

    error_type = STATUS_TO_TYPE.get(status)
    if error_type is None:
        error_type = "MCP_PROTOCOL_ERROR" if status >= 400 else "MCP_TOOL_EXECUTION_ERROR"
    return McpError(
        error_type=error_type,
        message=f"MCP HTTP {status}: {body[:500]}",
        server_alias=alias,
        retryable=error_type in RETRYABLE or status >= 500,
        http_status=status,
    )


def from_exception(exc: Exception, alias: str = "", tool_name: str = "") -> McpError:
    """根据异常文本做保守分类，并保留原始异常类型名以便排查。"""

    if isinstance(exc, McpError):
        return exc
    text = str(exc)
    lowered = text.lower()
    if "timeout" in lowered or "timed out" in lowered:
        error_type = "MCP_TIMEOUT"
    elif "connect" in lowered or "network" in lowered or "unreachable" in lowered:
        error_type = "MCP_CONNECTION_ERROR"
    elif "auth" in lowered or "unauthorized" in lowered:
        error_type = "MCP_AUTH_ERROR"
    elif "initialize" in lowered:
        error_type = "MCP_INITIALIZATION_ERROR"
    elif "schema" in lowered:
        error_type = "MCP_SCHEMA_ERROR"
    else:
        error_type = "MCP_TOOL_EXECUTION_ERROR"
    return McpError(
        error_type=error_type,
        message=text,
        server_alias=alias,
        tool_name=tool_name,
        retryable=error_type in RETRYABLE,
        details={"exception": type(exc).__name__},
    )


def parse_jsonrpc_error(payload: dict, alias: str = "") -> McpError:
    """按 JSON-RPC 错误码/消息归类，避免把 Schema 问题误判为执行失败。"""

    error = payload.get("error") or {}
    message = str(error.get("message", "MCP JSON-RPC error"))
    code = error.get("code")
    if code in (-32001, -32000) or "not found" in message.lower():
        error_type = "MCP_TOOL_NOT_FOUND"
    elif "auth" in message.lower():
        error_type = "MCP_AUTH_ERROR"
    elif "schema" in message.lower() or "invalid params" in message.lower():
        error_type = "MCP_SCHEMA_ERROR"
    else:
        error_type = "MCP_TOOL_EXECUTION_ERROR"
    return McpError(error_type, message, server_alias=alias, details={"code": code})


def compact_error(error: McpError) -> dict[str, Any]:
    """规整空白并把消息压缩到 500 字符，避免冗长服务端响应进入日志/会话。"""

    data = error.to_dict()
    data["message"] = re.sub(r"\s+", " ", data["message"]).strip()[:500]
    return data
