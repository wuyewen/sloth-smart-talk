"""将 MCP inputSchema 裁剪、转换为安全的 LLM Function Calling Schema。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

ALLOWED_TYPES = {"string", "number", "integer", "boolean", "array", "object", "null"}
MAX_DEPTH = 8
MAX_PROPERTIES = 200


@dataclass
class NormalizedSchema:
    """规范化结果：可用 Schema、稳定哈希及被丢弃/修正项的告警。"""

    schema: dict[str, Any]
    schema_hash: str
    available: bool
    warnings: list[str] = field(default_factory=list)
    dropped_fields: list[str] = field(default_factory=list)


def schema_hash(raw: dict) -> str:
    """对原始 Schema 生成稳定哈希，供发现流程判断是否真正变化。"""

    canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _type_of(value: Any) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if value is None:
        return "null"
    return None


def _normalize_value_schema(value: Any, depth: int, path: str, result: NormalizedSchema) -> dict | None:
    """递归裁剪字段定义；超出类型/深度/复杂度限制时丢弃或安全补全。"""

    if depth > MAX_DEPTH:
        result.warnings.append(f"{path}: 嵌套层级过深，已移除")
        return None
    if not isinstance(value, dict):
        result.dropped_fields.append(path)
        result.warnings.append(f"{path}: 字段定义不是对象，已移除")
        return None
    # Function Calling 不支持引用/组合 Schema，直接丢弃比误传更安全。
    if any(key in value for key in ("$ref", "oneOf", "anyOf", "allOf")):
        result.dropped_fields.append(path)
        result.warnings.append(f"{path}: 不支持组合/引用 Schema，已移除")
        return None

    raw_type = value.get("type")
    schema_type = raw_type if isinstance(raw_type, str) else None
    if schema_type is None:
        inferred = _type_of(value.get("default")) if value.get("default") is not None else None
        schema_type = inferred or "string"
        result.warnings.append(f"{path}: 缺失 type，安全补全为 {schema_type}")
    if isinstance(raw_type, list):
        allowed = [item for item in raw_type if item in ALLOWED_TYPES]
        if not allowed:
            result.dropped_fields.append(path)
            return None
        schema_type = allowed[0]

    if schema_type not in ALLOWED_TYPES:
        result.dropped_fields.append(path)
        result.warnings.append(f"{path}: 不支持的字段类型 {schema_type}，已移除")
        return None

    clean: dict[str, Any] = {"type": schema_type}
    if isinstance(value.get("description"), str):
        clean["description"] = value["description"][:2000]
    if isinstance(value.get("title"), str):
        clean["title"] = value["title"][:200]

    if "enum" in value and isinstance(value["enum"], list):
        enum = [item for item in value["enum"] if _type_of(item) == schema_type]
        if enum:
            clean["enum"] = enum

    if schema_type == "object":
        properties = value.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        if len(properties) > MAX_PROPERTIES:
            result.warnings.append(f"{path}: 属性数量超过 {MAX_PROPERTIES}，已截断")
            properties = dict(list(properties.items())[:MAX_PROPERTIES])
        clean_properties: dict[str, Any] = {}
        for key, child in properties.items():
            normalized = _normalize_value_schema(child, depth + 1, f"{path}.{key}", result)
            if normalized is not None:
                clean_properties[str(key)] = normalized
        clean["properties"] = clean_properties
        required = value.get("required")
        if isinstance(required, list):
            valid_required = [
                item for item in required
                if isinstance(item, str) and item in clean_properties
            ]
            if len(valid_required) != len(required):
                result.warnings.append(f"{path}: required 与 properties 不一致，已修正")
            if valid_required:
                clean["required"] = valid_required
        additional = value.get("additionalProperties")
        if isinstance(additional, bool) and not additional:
            clean["additionalProperties"] = False
    elif schema_type == "array":
        if "items" in value:
            items = _normalize_value_schema(value["items"], depth + 1, f"{path}[]", result)
            if items is not None:
                clean["items"] = items
            else:
                clean["items"] = {"type": "string"}
                result.warnings.append(f"{path}[]: items 无法转换，已回退为 string")
        else:
            clean["items"] = {"type": "string"}
            result.warnings.append(f"{path}: 缺失 items，安全补全为 string")

    return clean


def normalize_tool_schema(raw: Any) -> NormalizedSchema:
    """规范化顶层 inputSchema；顶层非 object 时标记不可用。"""

    if not isinstance(raw, dict):
        return NormalizedSchema({}, "", False, ["inputSchema 不是对象"])

    result = NormalizedSchema(
        schema={}, schema_hash=schema_hash(raw), available=True
    )
    if raw.get("type") not in (None, "object"):
        result.available = False
        result.warnings.append("顶层 inputSchema 必须为 object 类型")
        return result

    normalized = _normalize_value_schema(
        {**raw, "type": "object"}, 0, "root", result
    )
    if normalized is None:
        result.available = False
        return result
    clean = {
        "type": "object",
        "properties": normalized.get("properties", {}),
        "title": normalized.get("title", ""),
        "description": normalized.get("description", ""),
    }
    if normalized.get("required"):
        clean["required"] = normalized["required"]
    if normalized.get("additionalProperties") is False:
        clean["additionalProperties"] = False
    # 清理空注解；部分 Function Calling 供应商会拒绝空字段。
    clean = {key: value for key, value in clean.items() if value not in ("", None)}
    result.schema = clean
    return result
