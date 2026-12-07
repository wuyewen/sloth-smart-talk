"""工具风险分级与用户/服务端权限决策。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.database.models import MCPServerConfig, MCPToolRegistry
from app.database.repositories import user_permissions

READ = "READ"
WRITE = "WRITE"
DANGEROUS = "DANGEROUS"
VALID_RISKS = {READ, WRITE, DANGEROUS}


@dataclass
class PermissionDecision:
    """权限判定结果：ALLOW 放行、APPROVE 需人工确认、DENY 拒绝。"""

    action: str  # ALLOW 放行 | APPROVE 需审批 | DENY 拒绝
    reason: str = ""


def _ordered_permissions(user_id: str, server_id: str, tool_id: str, session: Session) -> list[str]:
    """收集对该服务端、该工具生效的用户权限；未指定 server_id/tool_id 的记录视为全局规则。"""
    rows = user_permissions(session, user_id)
    values = []
    for row in rows:
        if row.server_id and row.server_id != server_id:
            continue
        if row.tool_id and row.tool_id != tool_id:
            continue
        values.append(row.permission_level)
    return values


def decide(
    session: Session,
    user_id: str,
    server: MCPServerConfig,
    tool: MCPToolRegistry,
) -> PermissionDecision:
    """按显式拒绝 > 显式高危授权 > 工具状态 > 风险等级 > 服务端权限模式的顺序判定。

    未由管理员显式配置风险等级的工具一律拒绝；read_only 仅放行 READ，
    confirm_write 对 WRITE 返回 APPROVE、对 DANGEROUS 拒绝。
    """
    explicit = _ordered_permissions(user_id, server.id, tool.id, session)
    # 显式拒绝优先级最高；allow_dangerous 可对 DANGEROUS 工具做单独放行。
    if "deny" in explicit:
        return PermissionDecision("DENY", "用户权限显式拒绝")
    if "allow_dangerous" in explicit:
        return PermissionDecision("ALLOW", "用户已获得 DANGEROUS 工具显式授权")

    if not tool.enabled or not tool.available:
        return PermissionDecision("DENY", "工具已禁用或不可用")

    risk = tool.risk_level.upper()
    if risk not in VALID_RISKS or not getattr(tool, "risk_explicit", False):
        return PermissionDecision("DENY", "工具风险等级未由管理员显式配置")

    mode = server.permission_mode
    if mode == "read_only":
        if risk == READ:
            return PermissionDecision("ALLOW")
        return PermissionDecision("DENY", "read_only 模式禁止写操作")

    if mode == "confirm_write":
        if risk == READ:
            return PermissionDecision("ALLOW")
        if risk == WRITE:
            return PermissionDecision("APPROVE", "WRITE 工具需要人工确认")
        return PermissionDecision("DENY", "DANGEROUS 工具默认拒绝")

    return PermissionDecision("DENY", f"未知权限模式: {mode}")
