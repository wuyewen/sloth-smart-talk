"""领域服务共用的轻量持久化辅助函数。"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.engine import utcnow
from app.database.models import (
    AgentCheckpoint,
    AgentExecutionTrace,
    AgentPendingApproval,
    AgentRun,
    ChatConversation,
    ChatMessage,
    MCPOAuthToken,
    MCPServerConfig,
    MCPToolRegistry,
    ToolResultSnapshot,
    UserMCPPermission,
)

T = TypeVar("T")


def new_id(prefix: str) -> str:
    """生成带业务前缀的 UUID 十六进制 ID，便于从 ID 判断实体类型。"""
    return f"{prefix}_{uuid.uuid4().hex}"


def add(session: Session, entity: T) -> T:
    """新增实体并立即 flush，使调用方可拿到主键与数据库默认值。"""
    session.add(entity)
    session.flush()
    return entity


def get(session: Session, model: type[T], entity_id: str) -> T | None:
    """按主键查询实体，不存在时返回 None。"""
    return session.get(model, entity_id)


def list_by(session: Session, model: type[T], **filters: Any) -> list[T]:
    """按传入字段精确过滤并返回列表；不传条件时返回全表。"""
    stmt = select(model)
    for field, value in filters.items():
        stmt = stmt.where(getattr(model, field) == value)
    return list(session.scalars(stmt))


# ── 会话与消息 ──────────────────────────────────────────────────────
def create_conversation(session: Session, user_id: str, title: str = "新会话") -> ChatConversation:
    """创建会话，并初始化空摘要、摘要水位线与时间戳。"""
    now = utcnow()
    return add(
        session,
        ChatConversation(
            id=new_id("conv"),
            user_id=user_id,
            title=title,
            rolling_summary={},
            summary_until_msg_id="",
            summary_version=0,
            last_active_at=now,
            created_at=now,
            updated_at=now,
        ),
    )


def list_conversations(session: Session, user_id: str, limit: int = 100) -> list[ChatConversation]:
    """按用户列出未软删除的会话，按最近活跃时间倒序并限制条数。"""
    stmt = (
        select(ChatConversation)
        .where(ChatConversation.user_id == user_id, ChatConversation.deleted_at.is_(None))
        .order_by(ChatConversation.last_active_at.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


def conversation_messages(session: Session, conversation_id: str) -> list[ChatMessage]:
    """按创建时间升序读取会话全部消息，供上下文压缩与拼装使用。"""
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    )
    return list(session.scalars(stmt))


def create_message(
    session: Session,
    conversation_id: str,
    role: str,
    content: Any,
    message_type: str = "TEXT",
    trace_id: str = "",
    tool_call_id: str = "",
    tool_name: str = "",
    snapshot_id: str = "",
    token_count: int = 0,
    message_status: str = "OK",
    metadata: dict | None = None,
) -> ChatMessage:
    """持久化一条消息；工具调用与结果通过 tool_call_id 关联。"""
    message = ChatMessage(
        id=new_id("msg"),
        conversation_id=conversation_id,
        trace_id=trace_id,
        role=role,
        message_type=message_type,
        content=content,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        snapshot_id=snapshot_id,
        token_count=token_count,
        message_status=message_status,
        metadata=metadata or {},
        created_at=utcnow(),
    )
    return add(session, message)


# ── 运行与轨迹 ──────────────────────────────────────────────────────
def create_run(
    session: Session, conversation_id: str, user_id: str, trace_id: str, input_message_id: str = ""
) -> AgentRun:
    """创建一次 Agent 执行，初始状态为 PENDING。"""
    run = AgentRun(
        id=new_id("row"),
        run_id=new_id("run"),
        trace_id=trace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        status="PENDING",
        input_message_id=input_message_id,
        started_at=utcnow(),
    )
    return add(session, run)


def next_event_seq(session: Session, run_id: str) -> int:
    """返回该次运行下一个事件序号，保证轨迹事件顺序稳定。"""
    stmt = select(AgentExecutionTrace.event_seq).where(
        AgentExecutionTrace.run_id == run_id
    ).order_by(AgentExecutionTrace.event_seq.desc()).limit(1)
    value = session.scalar(stmt)
    return (value or 0) + 1


def record_event(
    session: Session,
    run_id: str,
    trace_id: str,
    event_type: str,
    payload: dict | None = None,
    *,
    step_index: int = 0,
    target_mcp: str = "",
    tool_name: str = "",
    status: str = "",
    latency_ms: int = 0,
    tokens: int = 0,
    error_message: str = "",
) -> AgentExecutionTrace:
    """记录一条执行轨迹事件；payload 应由调用方先脱敏再传入。"""
    payload = payload or {}
    event = AgentExecutionTrace(
        id=new_id("row"),
        run_id=run_id,
        trace_id=trace_id,
        event_seq=next_event_seq(session, run_id),
        step_index=step_index,
        event_type=event_type,
        target_mcp=target_mcp,
        tool_name=tool_name,
        status=status,
        latency_ms=latency_ms,
        tokens=tokens,
        masked_metadata=payload,
        error_message=error_message,
        created_at=utcnow(),
    )
    return add(session, event)


def run_events(session: Session, run_id: str, after_seq: int = 0) -> list[AgentExecutionTrace]:
    """按序号升序读取指定序号之后的轨迹事件，用于增量推送。"""
    stmt = (
        select(AgentExecutionTrace)
        .where(
            AgentExecutionTrace.run_id == run_id,
            AgentExecutionTrace.event_seq > after_seq,
        )
        .order_by(AgentExecutionTrace.event_seq.asc())
    )
    return list(session.scalars(stmt))


# ── MCP 配置与工具 ──────────────────────────────────────────────────
def save_server(session: Session, server: MCPServerConfig) -> MCPServerConfig:
    """更新 MCP Server 配置与更新时间；新增对象也会一并写入。"""
    server.updated_at = utcnow()
    return add(session, server)


def list_servers(session: Session, only_enabled: bool = False) -> list[MCPServerConfig]:
    """列出 MCP Server，可选仅返回已启用的配置。"""
    stmt = select(MCPServerConfig)
    if only_enabled:
        stmt = stmt.where(MCPServerConfig.enabled.is_(True))
    return list(session.scalars(stmt.order_by(MCPServerConfig.created_at.asc())))


def list_tools(session: Session, server_id: str | None = None) -> list[MCPToolRegistry]:
    """列出工具注册表；传入 server_id 时只返回该服务端的工具。"""
    stmt = select(MCPToolRegistry)
    if server_id:
        stmt = stmt.where(MCPToolRegistry.server_id == server_id)
    return list(session.scalars(stmt))


def oauth_token(session: Session, server_id: str, principal_id: str) -> MCPOAuthToken | None:
    """按服务端与主体查询 OAuth 凭据，密文由调用方负责解密。"""
    return session.scalar(
        select(MCPOAuthToken).where(
            MCPOAuthToken.server_id == server_id,
            MCPOAuthToken.principal_id == principal_id,
        )
    )


def user_permissions(session: Session, user_id: str) -> list[UserMCPPermission]:
    """读取用户全部权限记录，服务端/工具粒度的过滤由权限决策层完成。"""
    return list_by(session, UserMCPPermission, user_id=user_id)


# ── 快照、审批与检查点 ──────────────────────────────────────────────
def create_snapshot(
    session: Session,
    payload: Any,
    *,
    conversation_id: str,
    trace_id: str,
    server_alias: str,
    tool_name: str,
    schema_meta: dict,
    expires_at,
    snapshot_id: str | None = None,
) -> ToolResultSnapshot:
    """写入工具结果快照；可选复用调用方生成的 snapshot_id。"""
    snapshot_id = snapshot_id or new_id("snap")
    row = ToolResultSnapshot(
        id=new_id("row"),
        snapshot_id=snapshot_id,
        conversation_id=conversation_id,
        trace_id=trace_id,
        server_alias=server_alias,
        tool_name=tool_name,
        raw_payload=payload,
        row_count=len(payload) if isinstance(payload, list) else 0,
        schema_meta=schema_meta,
        expires_at=expires_at,
        created_at=utcnow(),
    )
    return add(session, row)


def get_snapshot(session: Session, snapshot_id: str) -> ToolResultSnapshot | None:
    """按业务快照 ID 查询记录，供内部读取工具使用。"""
    return session.scalar(
        select(ToolResultSnapshot).where(ToolResultSnapshot.snapshot_id == snapshot_id)
    )


def create_approval(
    session: Session,
    *,
    run_id: str,
    conversation_id: str,
    user_id: str,
    tool_name: str,
    arguments_hash: str,
    masked_arguments: dict,
    expires_at,
) -> AgentPendingApproval:
    """创建待审批记录，只保存参数哈希与脱敏参数。"""
    approval = AgentPendingApproval(
        id=new_id("row"),
        approval_id=new_id("appr"),
        run_id=run_id,
        conversation_id=conversation_id,
        user_id=user_id,
        tool_name=tool_name,
        arguments_hash=arguments_hash,
        masked_arguments=masked_arguments,
        status="PENDING",
        expires_at=expires_at,
        created_at=utcnow(),
    )
    return add(session, approval)


def get_approval(session: Session, approval_id: str) -> AgentPendingApproval | None:
    """按审批 ID 查询待审批记录。"""
    return session.scalar(
        select(AgentPendingApproval).where(
            AgentPendingApproval.approval_id == approval_id
        )
    )


def list_approvals(session: Session, user_id: str | None = None, status: str | None = None):
    """按用户与状态列出审批记录，按创建时间倒序。"""
    stmt = select(AgentPendingApproval)
    if user_id:
        stmt = stmt.where(AgentPendingApproval.user_id == user_id)
    if status:
        stmt = stmt.where(AgentPendingApproval.status == status)
    return list(session.scalars(stmt.order_by(AgentPendingApproval.created_at.desc())))


def save_checkpoint(session: Session, run_id: str, data: dict) -> AgentCheckpoint:
    """新增一条检查点记录，版本号固定为 1。"""
    row = AgentCheckpoint(
        id=new_id("row"),
        run_id=run_id,
        checkpoint_id=new_id("ckpt"),
        checkpoint_data=data,
        checkpoint_version=1,
        created_at=utcnow(),
    )
    return add(session, row)


def get_checkpoint(session: Session, checkpoint_id: str) -> AgentCheckpoint | None:
    """先按主键查找，再按业务 checkpoint_id 查找，兼容两种调用方式。"""
    row = session.get(AgentCheckpoint, checkpoint_id)
    if row:
        return row
    return session.scalar(
        select(AgentCheckpoint).where(AgentCheckpoint.checkpoint_id == checkpoint_id)
    )


def expire_old_rows(session: Session, model: type[T], column: str, limit) -> Iterable[T]:
    """查询指定时间列早于 limit 的行，供 TTL 清理任务批量处理。"""
    stmt = select(model).where(getattr(model, column) < limit)
    return session.scalars(stmt).all()
