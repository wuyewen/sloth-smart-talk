"""留存清理：按保留期限删除过期快照、轨迹与审批，并对长期未活跃会话做软删除。"""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.database.engine import session_scope
from app.database.models import AgentExecutionTrace, AgentPendingApproval, ChatConversation, ToolResultSnapshot
from app.mcp.service import retention_cutoffs

logger = logging.getLogger(__name__)


def cleanup_expired() -> dict[str, int]:
    """按留存期限清理各类过期数据，并返回每类数据的处理条数。

    快照、执行轨迹和审批记录直接删除；长期未活跃的会话仅写入 deleted_at 做软删除。
    """
    cutoffs = retention_cutoffs()
    counts: dict[str, int] = {}
    with session_scope() as session:
        # 按配置的截止时间删除过期记录；会话区别于其他数据，采用软删除。
        for name, model, column in (
            ("snapshots", ToolResultSnapshot, "expires_at"),
            ("traces", AgentExecutionTrace, "created_at"),
            ("approvals", AgentPendingApproval, "created_at"),
        ):
            rows = session.scalars(
                select(model).where(getattr(model, column) < cutoffs[name])
            ).all()
            for row in rows:
                session.delete(row)
            counts[name] = len(rows)
        conversations = session.scalars(
            select(ChatConversation).where(
                ChatConversation.last_active_at < cutoffs["conversation"],
                ChatConversation.deleted_at.is_(None),
            )
        ).all()
        for conversation in conversations:
            conversation.deleted_at = cutoffs["conversation"]
        counts["conversations"] = len(conversations)
    logger.info("过期数据清理完成: %s", counts)
    return counts
