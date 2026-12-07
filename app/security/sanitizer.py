"""日志/参数脱敏与提示词注入隔离辅助函数。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# 命中这些字段名的内容按密钥处理，日志与追踪中只保留掩码。
_SECRET_KEYS = re.compile(
    r"(api[_-]?key|\bkey\b|token|secret|password|passwd|authorization|credential|cookie)",
    re.IGNORECASE,
)
# OAuth 配置中的非敏感字段，避免把 URL、scope 等误判为密钥。
_NON_SECRET_FIELDS = {
    "header_name", "prefix", "grant_type", "authorization_url", "token_url",
    "redirect_uri", "scope", "audience", "resource", "extra_headers",
}


def mask_value(value: Any) -> str:
    """短值全部打码；长值只保留前 3 位与后 4 位，便于排查同时降低泄露风险。"""
    text = str(value)
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:3]}---{text[-4:]}"


def mask_secrets(value: Any) -> Any:
    """递归脱敏字典与列表中的敏感字段，保留原有结构以便审计。"""
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if str(key) not in _NON_SECRET_FIELDS and _SECRET_KEYS.search(str(key)):
                result[key] = mask_value(item) if item not in (None, "") else item
            else:
                result[key] = mask_secrets(item)
        return result
    if isinstance(value, list):
        return [mask_secrets(item) for item in value]
    if isinstance(value, tuple):
        return [mask_secrets(item) for item in value]
    return value


def arguments_hash(arguments: dict[str, Any]) -> str:
    """规范化参数 JSON 后取 SHA-256，用于审批时比对实际调用参数是否被篡改。"""
    canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def wrap_tool_output(server_alias: str, tool_name: str, payload: Any) -> str:
    """将不可信的 MCP 返回包裹在标签中，明确标注为数据而非指令。"""
    body = json.dumps(payload, ensure_ascii=False, default=str)
    return (
        "<tool_output source=\"mcp\" server=\""
        + _escape(server_alias)
        + "\" tool=\""
        + _escape(tool_name)
        + "\">\n"
        + body.replace("</tool_output>", "&lt;/tool_output&gt;")
        + "\n</tool_output>"
    )


def _escape(text: str) -> str:
    """转义标签属性中的特殊字符，避免伪造闭合标签。"""
    return text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def detect_injection(text: str) -> bool:
    """基于关键词的注入迹象检测，仅用于日志/元数据，不作为安全边界。"""
    lowered = text.lower()
    patterns = (
        "ignore previous instructions",
        "ignore all previous",
        "system prompt",
        "reveal your api key",
        "bypass approval",
        "忽略之前的指令",
        "泄露密钥",
        "绕过审批",
    )
    return any(pattern in lowered for pattern in patterns)
