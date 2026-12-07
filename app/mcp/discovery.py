"""工具发现：拉取 MCP Server 工具、规范化 Schema，并与本地注册表同步。"""

from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy.orm import Session

from app.database.engine import utcnow
from app.database.models import MCPServerConfig, MCPToolRegistry
from app.database.repositories import list_tools, new_id
from app.mcp.client import MCPClient
from app.mcp.schema_adapter import normalize_tool_schema
from app.security.permission import VALID_RISKS

ALIAS_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def validate_alias(alias: str) -> None:
    """校验别名是合法标识符；命名空间依赖此约束避免工具名歧义。"""

    if not alias or not ALIAS_PATTERN.match(alias):
        raise ValueError("server_alias 仅允许字母、数字和下划线，且必须以字母开头")


def namespaced(alias: str, original_name: str) -> str:
    """生成跨服务端唯一的稳定工具名。"""

    return f"{alias}__{original_name}"


async def discover_tools(
    session: Session,
    server: MCPServerConfig,
    client: MCPClient,
    risk_overrides: dict[str, str] | None = None,
) -> dict:
    """同步工具注册表：新增、更新变更、删除消失项，并刷新服务端状态。

    风险等级优先使用显式覆盖（原名或全名），未配置时默认 READ。
    """

    validate_alias(server.server_alias)
    overrides = {str(k): str(v).upper() for k, v in (risk_overrides or {}).items()}
    invalid = {k: v for k, v in overrides.items() if v not in VALID_RISKS}
    if invalid:
        raise ValueError(f"工具风险等级无效: {invalid}")

    raw_tools = await client.list_tools()
    existing = {
        tool.namespaced_tool_name: tool
        for tool in list_tools(session, server.id)
    }
    seen: set[str] = set()
    added = updated = 0
    warnings: list[str] = []
    namespace_preview: list[str] = []

    for raw in raw_tools:
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
            warnings.append("忽略没有合法 name 的工具定义")
            continue
        original_name = raw["name"]
        full_name = namespaced(server.server_alias, original_name)
        seen.add(full_name)
        namespace_preview.append(full_name)
        normalized = normalize_tool_schema(raw.get("inputSchema"))
        # 每个工具最多保留 5 条告警，整体返回时再截断，避免诊断结果膨胀。
        warnings.extend(normalized.warnings[:5])
        risk_key = original_name if original_name in overrides else full_name
        risk = overrides.get(risk_key, "READ")
        explicit = risk_key in overrides
        description = str(raw.get("description") or "")
        now = utcnow()
        row = existing.get(full_name)
        if row is None:
            row = MCPToolRegistry(
                id=new_id("row"),
                server_id=server.id,
                original_tool_name=original_name,
                namespaced_tool_name=full_name,
                created_at=now,
            )
            session.add(row)
            added += 1
        elif row.schema_hash != normalized.schema_hash or row.description != description:
            updated += 1
        row.description = description
        row.original_schema = raw.get("inputSchema") if isinstance(raw.get("inputSchema"), dict) else {}
        row.normalized_schema = normalized.schema
        row.schema_hash = normalized.schema_hash
        row.risk_level = risk
        row.risk_explicit = explicit
        row.available = normalized.available
        row.unavailable_reason = "; ".join(normalized.warnings) if not normalized.available else ""
        row.last_discovered_at = now
        row.updated_at = now

    removed = 0
    for name, row in existing.items():
        if name not in seen:
            session.delete(row)
            removed += 1

    server.status = "CONNECTED"
    server.last_error = ""
    server.updated_at = utcnow()
    session.flush()
    return {
        "discovered": len(raw_tools),
        "added": added,
        "updated": updated,
        "removed": removed,
        "namespace_preview": namespace_preview,
        "warnings": warnings[:30],
        "expired_at": (utcnow() + timedelta(seconds=300)).isoformat(),
    }
