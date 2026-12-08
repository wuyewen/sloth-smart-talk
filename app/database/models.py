"""MySQL、PostgreSQL 与 SQLite 共用的 SQLAlchemy 2.x 数据模型。"""

from __future__ import annotations

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """声明式基类，供所有表模型继承。"""

    pass


def _id() -> Mapped[str]:
    """主键统一为 String(64)，由仓储层生成带业务前缀的 ID。"""
    return mapped_column(String(64), primary_key=True)


def _now() -> Mapped[DateTime]:
    """时间列不带时区，统一写入 UTC 时间。"""
    return mapped_column(DateTime, nullable=False)


class UserAccount(Base):
    """用户账号：口令与 API Token 只保存哈希，绝不存明文。"""

    __tablename__ = "user_account"

    id: Mapped[str] = _id()
    username: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="user", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    api_token_hash: Mapped[str] = mapped_column(String(128), default="", nullable=False)  # Token 只存 SHA-256 摘要
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class LLMConfig(Base):
    """模型配置：运行期从数据库读取，密钥字段以密文存储。"""

    __tablename__ = "llm_config"

    id: Mapped[str] = _id()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="openai", nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    api_base: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)  # AES-256-GCM 密文
    model_parameters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 如 temperature、max_tokens
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class AuthMethod(Base):
    """MCP 认证方式：按名称唯一，配置内容加密存储。"""

    __tablename__ = "auth_method"
    __table_args__ = (UniqueConstraint("name", name="uq_auth_method_name"),)

    id: Mapped[str] = _id()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    config_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class MCPServerConfig(Base):
    """MCP Server 配置：HTTP 端点或 STDIO 命令二选一；权限模式决定是否需审批。"""

    __tablename__ = "mcp_server_config"
    __table_args__ = (UniqueConstraint("server_alias", name="uq_mcp_server_alias"),)

    id: Mapped[str] = _id()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    server_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    domain_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    transport_type: Mapped[str] = mapped_column(String(32), default="streamable_http", nullable=False)
    endpoint_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)  # 连接前经 SSRF 校验
    command: Mapped[str] = mapped_column(String(512), default="", nullable=False)  # STDIO 命令须在白名单内
    args: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    env: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 非敏感环境变量明文
    env_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 敏感环境变量 AES-256-GCM 密文
    working_dir: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    timeout_ms: Mapped[int] = mapped_column(Integer, default=15000, nullable=False)
    failure_threshold: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    permission_mode: Mapped[str] = mapped_column(String(32), default="confirm_write", nullable=False)  # read_only / confirm_write
    auth_method_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    headers: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 非敏感静态头明文
    headers_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 敏感静态头 AES-256-GCM 密文
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="DISCONNECTED", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class MCPToolRegistry(Base):
    """工具注册表：保存原始与规范化 schema，风险等级须由管理员显式确认。"""

    __tablename__ = "mcp_tool_registry"
    __table_args__ = (
        UniqueConstraint("namespaced_tool_name", name="uq_mcp_tool_namespaced"),
        Index("ix_mcp_tool_server", "server_id"),
    )

    id: Mapped[str] = _id()
    server_id: Mapped[str] = mapped_column(String(64), nullable=False)
    original_tool_name: Mapped[str] = mapped_column(String(256), nullable=False)
    namespaced_tool_name: Mapped[str] = mapped_column(String(320), nullable=False)  # 带别名的工具名，避免跨服务端冲突
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    original_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    normalized_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    schema_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # 用于发现工具 schema 变化
    risk_level: Mapped[str] = mapped_column(String(32), default="READ", nullable=False)
    risk_explicit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # 为 false 时权限判定一律拒绝
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    unavailable_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_discovered_at: Mapped[DateTime] = _now()
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class MCPOAuthToken(Base):
    """OAuth 凭据：访问令牌与刷新令牌均加密存储，按服务端与主体唯一。"""

    __tablename__ = "mcp_oauth_token"
    __table_args__ = (UniqueConstraint("server_id", "principal_id", name="uq_oauth_principal"),)

    id: Mapped[str] = _id()
    server_id: Mapped[str] = mapped_column(String(64), nullable=False)
    principal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    access_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_type: Mapped[str] = mapped_column(String(32), default="Bearer", nullable=False)
    expires_at: Mapped[DateTime] = _now()
    scope: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    updated_at: Mapped[DateTime] = _now()


class ChatConversation(Base):
    """会话：滚动摘要与摘要水位线配合，实现上下文压缩的增量推进。"""

    __tablename__ = "chat_conversation"
    __table_args__ = (Index("ix_conversation_user_active", "user_id", "last_active_at"),)

    id: Mapped[str] = _id()
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(256), default="新会话", nullable=False)
    rolling_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 压缩后的结构化摘要
    summary_until_msg_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # 已纳入摘要的最后一条消息
    summary_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_active_at: Mapped[DateTime] = _now()
    deleted_at: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)  # 软删除标记
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class ChatMessage(Base):
    """消息：工具调用与结果通过 tool_call_id 配对，未配对的调用会被上下文组装跳过。"""

    __tablename__ = "chat_message"
    __table_args__ = (
        Index("ix_message_conversation_created", "conversation_id", "created_at"),
        Index("ix_message_trace", "trace_id"),
    )

    id: Mapped[str] = _id()
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    message_type: Mapped[str] = mapped_column(String(32), default="TEXT", nullable=False)  # TEXT / TOOL_CALL / TOOL_RESULT 等
    content: Mapped[object] = mapped_column(JSON, nullable=False)
    tool_call_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    tool_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # 工具结果转存后的快照 ID
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    message_status: Mapped[str] = mapped_column(String(32), default="OK", nullable=False)
    message_metadata: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)  # 列名保持 metadata
    created_at: Mapped[DateTime] = _now()


class ToolResultSnapshot(Base):
    """工具结果快照：超限结果落库（或落盘后仅存路径），供内部工具按需读取。"""

    __tablename__ = "tool_result_snapshot"
    __table_args__ = (
        UniqueConstraint("snapshot_id", name="uq_snapshot_id"),
        Index("ix_snapshot_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[str] = _id()
    snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    server_alias: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tool_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    raw_payload: Mapped[object] = mapped_column(JSON, nullable=False)  # 超大载荷改为保存文件相对路径
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    schema_meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    expires_at: Mapped[DateTime] = _now()  # 超过 TTL 的快照由清理任务处理
    created_at: Mapped[DateTime] = _now()


class AgentRun(Base):
    """一次 Agent 执行的汇总记录，状态贯穿 PENDING 直至完成或失败。"""

    __tablename__ = "agent_run"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_run_id"),
        Index("ix_run_conversation_started", "conversation_id", "started_at"),
    )

    id: Mapped[str] = _id()
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    input_message_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    started_at: Mapped[DateTime] = _now()
    finished_at: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tool_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AgentExecutionTrace(Base):
    """执行轨迹：事件序号在同一次运行内递增，metadata 只存脱敏后的数据。"""

    __tablename__ = "agent_execution_trace"
    __table_args__ = (UniqueConstraint("run_id", "event_seq", name="uq_trace_event_seq"),)

    id: Mapped[str] = _id()
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    event_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    step_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_mcp: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tool_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    masked_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 仅保存脱敏数据
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[DateTime] = _now()


class AgentPendingApproval(Base):
    """待审批记录：保存参数哈希与脱敏参数，审批时用于比对实际调用参数。"""

    __tablename__ = "agent_pending_approval"
    __table_args__ = (UniqueConstraint("approval_id", name="uq_approval_id"),)

    id: Mapped[str] = _id()
    approval_id: Mapped[str] = mapped_column(String(64), nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tool_name: Mapped[str] = mapped_column(String(256), nullable=False)
    arguments_hash: Mapped[str] = mapped_column(String(128), nullable=False)  # 规范化参数 JSON 的 SHA-256
    masked_arguments: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # 脱敏后的参数
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    expires_at: Mapped[DateTime] = _now()
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[DateTime] = _now()


class UserMCPPermission(Base):
    """用户-工具权限：server_id 或 tool_id 为空表示该层级的全局规则。"""

    __tablename__ = "user_mcp_permission"
    __table_args__ = (UniqueConstraint("user_id", "server_id", "tool_id", name="uq_user_tool"),)

    id: Mapped[str] = _id()
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    server_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tool_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    permission_level: Mapped[str] = mapped_column(String(32), default="allow", nullable=False)
    created_at: Mapped[DateTime] = _now()
    updated_at: Mapped[DateTime] = _now()


class AgentCheckpoint(Base):
    """执行检查点：按版本号保存，用于断点恢复与审计。"""

    __tablename__ = "agent_checkpoint"
    __table_args__ = (UniqueConstraint("checkpoint_id", name="uq_checkpoint_id"),)

    id: Mapped[str] = _id()
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    checkpoint_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[DateTime] = _now()
