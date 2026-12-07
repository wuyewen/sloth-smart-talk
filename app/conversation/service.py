"""会话服务：会话增删改查、归属校验、活跃时间维护及删除时的关联数据清理。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.engine import utcnow
from app.database.models import (
    AgentExecutionTrace,
    AgentPendingApproval,
    AgentRun,
    ChatConversation,
    ChatMessage,
    ToolResultSnapshot,
)
from app.database.repositories import conversation_messages, create_conversation, get, list_conversations


class ConversationService:
    """会话业务操作的静态集合，通过模块级单例 conversation_service 使用。"""
    @staticmethod
    def create(session: Session, user_id: str, title: str = "新会话") -> ChatConversation:
        """为指定用户创建会话。"""
        return create_conversation(session, user_id, title)

    @staticmethod
    def list(session: Session, user_id: str) -> list[ChatConversation]:
        """列出指定用户的会话。"""
        return list_conversations(session, user_id)

    @staticmethod
    def owned(session: Session, conversation_id: str, user_id: str) -> ChatConversation:
        """校验会话归属；不存在、已软删或不属于该用户时抛 PermissionError。"""
        conversation = get(session, ChatConversation, conversation_id)
        if conversation is None or conversation.deleted_at or conversation.user_id != user_id:
            raise PermissionError("会话不存在或无权访问")
        return conversation

    @staticmethod
    def touch(session: Session, conversation: ChatConversation, title: str | None = None) -> None:
        """刷新最后活跃时间；传入标题时截断到 80 字后一并更新。"""
        conversation.last_active_at = utcnow()
        if title:
            conversation.title = title[:80]
        conversation.updated_at = utcnow()
        session.flush()

    @staticmethod
    def delete(session: Session, conversation: ChatConversation) -> None:
        """删除会话及其关联数据：先软删会话，再按运行清理轨迹与审批，最后删除运行、消息和快照。"""
        conversation.deleted_at = utcnow()
        # 先收集运行 ID，便于按运行清理关联的执行轨迹与审批记录。
        run_ids = list(
            session.scalars(
                select(AgentRun.run_id).where(AgentRun.conversation_id == conversation.id)
            )
        )
        for run_id in run_ids:
            for event in session.scalars(
                select(AgentExecutionTrace).where(AgentExecutionTrace.run_id == run_id)
            ):
                session.delete(event)
            for approval in session.scalars(
                select(AgentPendingApproval).where(AgentPendingApproval.run_id == run_id)
            ):
                session.delete(approval)
        for run in session.scalars(select(AgentRun).where(AgentRun.conversation_id == conversation.id)):
            session.delete(run)
        for message in conversation_messages(session, conversation.id):
            session.delete(message)
        # 最后清理会话维度保存的工具结果快照。
        for snapshot in session.scalars(
            select(ToolResultSnapshot).where(ToolResultSnapshot.conversation_id == conversation.id)
        ):
            session.delete(snapshot)
        session.flush()

    @staticmethod
    def to_dict(conversation: ChatConversation) -> dict:
        """将会话对象转换为 API 返回字典。"""
        return {
            "id": conversation.id,
            "title": conversation.title,
            "rolling_summary": conversation.rolling_summary,
            "last_active_at": conversation.last_active_at.isoformat(),
            "created_at": conversation.created_at.isoformat(),
        }

    @staticmethod
    def messages_to_dict(messages: list[ChatMessage]) -> list[dict]:
        """将消息列表转换为 API 返回结构，保留工具调用、快照与状态关联字段。"""
        return [
            {
                "id": m.id,
                "role": m.role,
                "message_type": m.message_type,
                "content": m.content,
                "tool_call_id": m.tool_call_id,
                "tool_name": m.tool_name,
                "snapshot_id": m.snapshot_id,
                "trace_id": m.trace_id,
                "metadata": m.message_metadata,
                "status": m.message_status,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ]


# 全局单例：API 层通过该实例调用会话业务操作。
conversation_service = ConversationService()
