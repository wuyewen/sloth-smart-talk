"""管理 API 使用的 MCP Server CRUD 与工具治理逻辑。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.config.settings import settings
from app.database.engine import utcnow
from app.database.models import AuthMethod, MCPServerConfig, MCPToolRegistry
from app.database.repositories import list_servers, list_tools, new_id, save_server
from app.mcp.auth.method_service import AUTH_TYPES
from app.mcp.discovery import validate_alias
from app.mcp.errors import McpError
from app.mcp.registry import tool_registry
from app.security.encryption import encrypt_json, split_sensitive
from app.security.permission import VALID_RISKS
from app.security.sanitizer import mask_secrets
from app.security.ssrf import resolve_and_validate, validate_stdio_command

TRANSPORTS = {"streamable_http", "sse", "stdio"}
PERMISSION_MODES = {"read_only", "confirm_write"}


def _validate_payload(session: Session, payload: dict, creating: bool = True) -> None:
    """统一校验别名、传输、认证方式、权限模式以及目标地址/命令白名单。"""

    if creating:
        validate_alias(payload.get("server_alias", ""))
    transport = payload.get("transport_type", "streamable_http")
    if transport not in TRANSPORTS:
        raise ValueError(f"不支持的传输协议: {transport}")
    method_id = payload.get("auth_method_id")
    if not method_id:
        raise ValueError("请选择认证方式")
    method = session.get(AuthMethod, method_id)
    if method is None or not method.enabled:
        raise ValueError("认证方式不存在或已停用")
    if method.auth_type not in AUTH_TYPES:
        raise ValueError("不支持的认证类型")
    if payload.get("permission_mode", "confirm_write") not in PERMISSION_MODES:
        raise ValueError("不支持的权限模式")
    if transport == "stdio":
        validate_stdio_command(payload.get("command", ""), payload.get("args") or [])
    else:
        resolve_and_validate(payload.get("endpoint_url", ""))


def _apply(server: MCPServerConfig, payload: dict) -> None:
    """写回允许变更的字段；敏感 env/headers 单独加密，并把状态重置为 DISCONNECTED。"""

    fields = (
        "name", "server_alias", "domain_description", "transport_type", "endpoint_url",
        "command", "args", "working_dir", "timeout_ms", "failure_threshold",
        "permission_mode", "auth_method_id", "enabled",
    )
    for field in fields:
        if field in payload:
            setattr(server, field, payload[field])
    # 敏感值不回显给前端；未重新提供敏感键时保留原密文，避免编辑其它字段导致凭据丢失。
    if "env" in payload:
        plain, sensitive = split_sensitive(payload["env"])
        server.env = plain
        if sensitive:
            server.env_encrypted = encrypt_json(sensitive)
    if "headers" in payload:
        plain, sensitive = split_sensitive(payload["headers"])
        server.headers = plain
        if sensitive:
            server.headers_encrypted = encrypt_json(sensitive)
    server.status = "DISCONNECTED"


def public_server(server: MCPServerConfig, session: Session | None = None) -> dict:
    """输出管理端可见的服务器配置；环境变量经脱敏处理。"""

    method = None
    if session is not None and server.auth_method_id:
        method = session.get(AuthMethod, server.auth_method_id)
    return {
        "id": server.id,
        "name": server.name,
        "server_alias": server.server_alias,
        "domain_description": server.domain_description,
        "transport_type": server.transport_type,
        "endpoint_url": server.endpoint_url,
        "command": server.command,
        "args": server.args,
        "env": mask_secrets(server.env),
        "timeout_ms": server.timeout_ms,
        "failure_threshold": server.failure_threshold,
        "permission_mode": server.permission_mode,
        "auth_method_id": server.auth_method_id or "",
        "auth_method_name": method.name if method else "",
        "auth_type": method.auth_type if method else "",
        "enabled": server.enabled,
        "status": server.status,
        "last_error": server.last_error,
        "created_at": server.created_at.isoformat(),
        "updated_at": server.updated_at.isoformat(),
    }


def create_server(session: Session, payload: dict) -> MCPServerConfig:
    """新建 MCP Server 并校验别名唯一性，随后让工具缓存失效。"""

    _validate_payload(session, payload, creating=True)
    if any(row.server_alias == payload["server_alias"] for row in list_servers(session)):
        raise ValueError("server_alias 已存在")
    env_plain, env_sensitive = split_sensitive(payload.get("env") or {})
    headers_plain, headers_sensitive = split_sensitive(payload.get("headers") or {})
    server = MCPServerConfig(
        id="",
        name=payload.get("name") or payload["server_alias"],
        server_alias=payload["server_alias"],
        domain_description=payload.get("domain_description", ""),
        transport_type=payload.get("transport_type", "streamable_http"),
        endpoint_url=payload.get("endpoint_url", ""),
        command=payload.get("command", ""),
        args=payload.get("args") or [],
        env=env_plain,
        env_encrypted=encrypt_json(env_sensitive) if env_sensitive else "",
        working_dir=payload.get("working_dir", ""),
        timeout_ms=int(payload.get("timeout_ms") or settings.mcp.default_timeout_ms),
        failure_threshold=int(payload.get("failure_threshold") or settings.mcp.failure_threshold),
        permission_mode=payload.get("permission_mode", "confirm_write"),
        auth_method_id=payload["auth_method_id"],
        headers=headers_plain,
        headers_encrypted=encrypt_json(headers_sensitive) if headers_sensitive else "",
        enabled=bool(payload.get("enabled", True)),
        status="DISCONNECTED",
        last_error="",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    server.id = new_id("mcp")
    save_server(session, server)
    tool_registry.invalidate()
    return server


def update_server(session: Session, server: MCPServerConfig, payload: dict) -> MCPServerConfig:
    """更新配置；别名创建后不可变，避免命名空间与已注册工具失配。"""

    merged = public_server(server, session)
    merged.update(payload)
    if payload.get("server_alias") and payload["server_alias"] != server.server_alias:
        raise ValueError("server_alias 创建后不允许直接修改，请新建 Server 并迁移工具")
    _validate_payload(session, merged, creating=False)
    _apply(server, merged)
    save_server(session, server)
    tool_registry.invalidate(server.id)
    return server


def delete_server(session: Session, server: MCPServerConfig) -> None:
    """删除服务器及其工具记录，并同步失效进程内缓存。"""

    for tool in list_tools(session, server.id):
        session.delete(tool)
    session.delete(server)
    tool_registry.invalidate(server.id)


def set_enabled(session: Session, server: MCPServerConfig, enabled: bool) -> MCPServerConfig:
    """启用/停用服务器；停用时立即置为 DISCONNECTED，避免路由使用旧状态。"""

    server.enabled = enabled
    server.status = "DISCONNECTED" if not enabled else server.status
    save_server(session, server)
    tool_registry.invalidate(server.id)
    return server


def set_tool_policy(
    session: Session, tool: MCPToolRegistry, payload: dict
) -> MCPToolRegistry:
    """设置工具风险等级/启用状态；显式风险等级会在重新发现时保留。"""

    if "risk_level" in payload:
        risk = str(payload["risk_level"]).upper()
        if risk not in VALID_RISKS:
            raise ValueError("风险等级必须为 READ / WRITE / DANGEROUS")
        tool.risk_level = risk
        tool.risk_explicit = True
    if "enabled" in payload:
        tool.enabled = bool(payload["enabled"])
    tool.updated_at = utcnow()
    session.flush()
    tool_registry.invalidate(tool.server_id)
    return tool


def public_tool(tool: MCPToolRegistry) -> dict:
    """输出管理端可见的工具元数据与规范化 Schema。"""

    return {
        "id": tool.id,
        "server_id": tool.server_id,
        "original_tool_name": tool.original_tool_name,
        "namespaced_tool_name": tool.namespaced_tool_name,
        "description": tool.description,
        "original_schema": tool.original_schema,
        "normalized_schema": tool.normalized_schema,
        "schema_hash": tool.schema_hash,
        "risk_level": tool.risk_level,
        "risk_explicit": tool.risk_explicit,
        "enabled": tool.enabled,
        "available": tool.available,
        "unavailable_reason": tool.unavailable_reason,
        "last_discovered_at": tool.last_discovered_at.isoformat(),
    }


async def refresh_tools(session: Session, server: MCPServerConfig) -> dict:
    """重新发现工具；仅保留用户显式配置过的风险覆盖值。"""

    if not server.enabled:
        raise McpError("MCP_SERVER_UNAVAILABLE", "MCP Server 已停用", retryable=False)
    overrides = {
        tool.original_tool_name: tool.risk_level
        for tool in list_tools(session, server.id)
        if tool.risk_explicit
    }
    return await tool_registry.refresh_server(session, server, overrides)


def retention_cutoffs() -> dict:
    """按上下文保留策略计算快照、轨迹、审批与会话的清理截止时间。"""

    now = utcnow()
    context = settings.context
    return {
        "snapshot": now - timedelta(hours=context.snapshot_ttl_hours),
        "trace": now - timedelta(days=context.trace_ttl_days),
        "approval": now - timedelta(days=context.approval_ttl_days),
        "conversation": now - timedelta(days=context.conversation_ttl_days),
    }
