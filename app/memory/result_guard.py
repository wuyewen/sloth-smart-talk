"""工具结果护栏：拦截过大或不可信的 MCP 载荷，必要时转存为结果快照。"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config.settings import PROJECT_ROOT, settings
from app.database.engine import utcnow
from app.database.models import ChatConversation
from app.database.repositories import create_snapshot, get, get_snapshot, new_id
from app.memory.token_budget import count_tokens

_ID_FIELDS = re.compile(r"(id$|no$|code$|phone|mobile|token|secret|timestamp|^ts$|^time$|^date$)", re.IGNORECASE)
_FILE_THRESHOLD_BYTES = 1024 * 1024
SNAPSHOT_DIR = PROJECT_ROOT / "data" / "snapshots"


def extract_payload(result: dict) -> Any:
    """优先取结构化内容；否则拼接文本段并尝试解析 JSON，失败时按纯文本返回。"""
    structured = result.get("structured_content")
    if isinstance(structured, (dict, list)):
        return structured
    texts = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            texts.append(str(item.get("text") or ""))
    joined = "\n".join(texts)
    if not joined:
        return {}
    try:
        return json.loads(joined)
    except (json.JSONDecodeError, TypeError):
        # 保留完整原文：摘要裁剪只发生在喂给模型的结果里，快照必须保存全量内容。
        return {"text": joined}


def rows_of(payload: Any) -> list[Any]:
    """把不同 MCP 返回形态统一成行列表，便于统计、抽样与截断。"""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("rows", "records", "data", "results", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return [payload]
    return [payload]


def numeric_summary(rows: list[Any]) -> dict[str, dict[str, float]]:
    """对数值列做轻量统计；跳过 ID、时间、布尔等字段，避免把标识符当成度量。"""
    summary: dict[str, dict[str, float]] = {}
    sample = rows[:5000]
    for row in sample:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if _ID_FIELDS.search(str(key)) or isinstance(value, bool):
                continue
            if not isinstance(value, (int, float)):
                continue
            values = summary.setdefault(
                str(key), {"sum": 0.0, "count": 0, "min": float(value), "max": float(value)}
            )
            values["sum"] += float(value)
            values["count"] += 1
            values["min"] = min(values["min"], float(value))
            values["max"] = max(values["max"], float(value))
    for values in summary.values():
        values["avg"] = round(values["sum"] / values["count"], 4)
        values["sum"] = round(values["sum"], 4)
        values["min"] = round(values["min"], 4)
        values["max"] = round(values["max"], 4)
    return summary


def _depth(value: Any, level: int = 0) -> int:
    """限制检测深度与遍历宽度，防止深层或超长嵌套拖慢上下文组装。"""
    if level > 32:
        return level
    if isinstance(value, dict):
        return max((_depth(v, level + 1) for v in value.values()), default=level)
    if isinstance(value, list):
        return max((_depth(v, level + 1) for v in value[:100]), default=level)
    return level


def analyze(payload: Any, text: str) -> dict[str, Any]:
    """统计字节数、Token、嵌套深度、行数与最长字符串，作为是否转存快照的依据。"""
    rows = rows_of(payload)
    return {
        "bytes": len(text.encode("utf-8")),
        "tokens": count_tokens(text),
        "depth": _depth(payload),
        "rows": len(rows),
        "max_string": max(
            (
                len(value)
                for row in rows[:100]
                if isinstance(row, dict)
                for value in row.values()
                if isinstance(value, str)
            ),
            default=0,
        ),
    }


class ToolResultGuard:
    def __init__(self, session: Session):
        """持有当前数据库会话，用于写入结果快照。"""
        self.session = session

    def process(
        self,
        result: dict,
        *,
        conversation_id: str,
        trace_id: str,
        server_alias: str,
        tool_name: str,
    ) -> dict:
        """检查工具结果规模；超限时写入快照，只把摘要与样本返回给模型。

        超过 1MB 的载荷落盘为 JSON 文件，快照表只保存相对路径；快照按
        context.snapshot_ttl_hours 设置过期时间。未超限的载荷原样返回，避免不必要截断。
        """
        payload = extract_payload(result)
        text = json.dumps(payload, ensure_ascii=False, default=str)
        stats = analyze(payload, text)
        ctx = settings.context
        # 触发条件同时覆盖字节数、Token、嵌套深度、行数与单字符串长度。
        too_large = (
            stats["bytes"] > ctx.tool_result_max_bytes
            or stats["tokens"] > ctx.tool_result_max_tokens
            or stats["depth"] > 12
            or stats["rows"] > 200
            or stats["max_string"] > 20000
        )
        if not too_large:
            return {
                "error": bool(result.get("is_error")),
                "truncated": False,
                "payload": payload,
                "stats": stats,
            }

        snapshot_id = new_id("snap")
        stored_payload: Any = payload
        if stats["bytes"] > _FILE_THRESHOLD_BYTES:
            SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
            path = SNAPSHOT_DIR / f"{snapshot_id}.json"
            path.write_text(text, encoding="utf-8")
            stored_payload = {"__storage__": "file", "path": str(path.relative_to(PROJECT_ROOT))}
        schema_meta = {
            "fields": sorted({key for row in rows_of(payload)[:50] if isinstance(row, dict) for key in row}),
            "stats": stats,
        }
        create_snapshot(
            self.session,
            stored_payload,
            conversation_id=conversation_id,
            trace_id=trace_id,
            server_alias=server_alias,
            tool_name=tool_name,
            schema_meta=schema_meta,
            expires_at=utcnow() + timedelta(hours=ctx.snapshot_ttl_hours),
            snapshot_id=snapshot_id,
        )
        rows = rows_of(payload)
        return {
            "error": False,
            "truncated": True,
            "stats": stats,
            "summary": {
                "snapshot_id": snapshot_id,
                "total_records": stats["rows"],
                "schema_fields": schema_meta["fields"],
                "numeric_summary": numeric_summary(rows),
                "sample_rows": rows[: ctx.sample_rows],
                "truncation_notice": "完整数据已保存，需要时可进一步查询",
            },
        }


def get_owned_snapshot(
    session: Session,
    snapshot_id: str,
    *,
    user_id: str | None = None,
    role: str = "user",
    conversation_id: str | None = None,
):
    """读取快照并校验归属；未传 user_id/conversation_id 时仅做低层查询。

    面向用户或 Agent 工具的入口必须传入 user_id 与 conversation_id，避免跨用户/跨会话读取。
    """
    row = get_snapshot(session, snapshot_id)
    if row is None:
        raise ValueError(f"快照不存在: {snapshot_id}")
    if user_id is None and conversation_id is None:
        return row
    if conversation_id and row.conversation_id and row.conversation_id != conversation_id:
        raise PermissionError("快照不属于当前会话")
    if role == "admin":
        return row
    if not row.conversation_id:
        raise PermissionError("无权访问该快照")
    conversation = get(session, ChatConversation, row.conversation_id)
    if conversation is None or conversation.user_id != user_id:
        raise PermissionError("无权访问该快照")
    return row


def read_snapshot(
    session: Session,
    snapshot_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    fields: list[str] | None = None,
    condition: dict | None = None,
    aggregate: dict | None = None,
    user_id: str | None = None,
    role: str = "user",
    conversation_id: str | None = None,
) -> dict:
    """内部快照读取工具，不作为 MCP Server 工具暴露给模型。

    支持条件过滤、字段投影与简单聚合；分页单次最多返回 500 行，避免把完整快照重新灌入上下文。
    传入 user_id/conversation_id 时先执行归属校验。
    """
    row = get_owned_snapshot(
        session, snapshot_id, user_id=user_id, role=role, conversation_id=conversation_id
    )
    payload = row.raw_payload
    # 超大规模载荷在快照表中只保存文件路径，读取时再回填完整内容。
    if isinstance(payload, dict) and payload.get("__storage__") == "file":
        path = PROJECT_ROOT / payload["path"]
        payload = json.loads(path.read_text(encoding="utf-8"))

    rows = rows_of(payload)
    if condition:
        rows = [
            item for item in rows
            if isinstance(item, dict)
            and all(item.get(key) == value for key, value in condition.items())
        ]
    if fields and all(isinstance(item, dict) for item in rows):
        rows = [{key: item.get(key) for key in fields} for item in rows]
    if aggregate and all(isinstance(item, dict) for item in rows):
        field = aggregate.get("field")
        operation = aggregate.get("operation", "sum")
        values = [
            float(item[field]) for item in rows
            if isinstance(item.get(field), (int, float)) and not isinstance(item.get(field), bool)
        ]
        result = {
            "sum": round(sum(values), 4),
            "avg": round(sum(values) / len(values), 4) if values else 0,
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "count": len(values),
        }.get(operation)
        return {"snapshot_id": snapshot_id, "aggregate": {field: {operation: result}}}
    return {
        "snapshot_id": snapshot_id,
        "total": len(rows),
        "offset": offset,
        "limit": limit,
        "rows": rows[offset : offset + max(1, min(limit, 500))],
    }
