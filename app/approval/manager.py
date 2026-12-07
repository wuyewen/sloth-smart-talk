"""人工审批管理：创建待审批记录、处理审批决定、校验参数绑定并清理过期记录。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.config.settings import settings
from app.database.engine import utcnow
from app.database.models import AgentPendingApproval
from app.database.repositories import create_approval, get_approval
from app.security.sanitizer import arguments_hash, mask_secrets


class ApprovalManager:
    """审批记录的无状态操作集合，通过模块级单例 approval_manager 使用。"""
    @staticmethod
    def request(
        session: Session,
        *,
        run_id: str,
        conversation_id: str,
        user_id: str,
        tool_name: str,
        arguments: dict,
    ) -> AgentPendingApproval:
        """创建待审批记录：保存参数哈希与脱敏参数，默认 5 分钟后过期。"""
        return create_approval(
            session,
            run_id=run_id,
            conversation_id=conversation_id,
            user_id=user_id,
            tool_name=tool_name,
            arguments_hash=arguments_hash(arguments),
            masked_arguments=mask_secrets(arguments),
            expires_at=utcnow() + timedelta(minutes=5),
        )

    @staticmethod
    def resolve(
        session: Session, approval: AgentPendingApproval, approved: bool, actor: str
    ) -> AgentPendingApproval:
        """记录审批决定；重复处理或已过期时抛 ValueError，并记录处理人和处理时间。"""
        if approval.status != "PENDING":
            raise ValueError("审批记录已处理，不能重复使用")
        # 过期审批先落库为 EXPIRED，再拒绝本次决定。
        if approval.expires_at < utcnow():
            approval.status = "EXPIRED"
            session.flush()
            raise ValueError("审批已过期")
        approval.status = "APPROVED" if approved else "REJECTED"
        approval.approved_by = actor
        approval.approved_at = utcnow()
        session.flush()
        return approval

    @staticmethod
    def verify_arguments(approval: AgentPendingApproval, arguments: dict) -> bool:
        """比对当前参数哈希与审批时保存的哈希，防止审批后调用参数被改写。"""
        return approval.arguments_hash == arguments_hash(arguments)

    @staticmethod
    def expire_stale(session: Session) -> int:
        """把超时且仍为 PENDING 的审批批量置为 EXPIRED，返回处理条数。"""
        rows = session.query(AgentPendingApproval).filter(
            AgentPendingApproval.status == "PENDING",
            AgentPendingApproval.expires_at < utcnow(),
        ).all()
        for row in rows:
            row.status = "EXPIRED"
        return len(rows)


# 全局单例：执行节点与审批接口共享同一套审批逻辑。
approval_manager = ApprovalManager()
