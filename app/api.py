"""FastAPI application: Chat, MCP management, approvals, snapshots and SSE."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.run_manager import run_manager
from app.agent.runtime import launch_run
from app.approval.manager import approval_manager
from app.config.settings import PROJECT_VERSION, settings
from app.conversation.service import conversation_service
from app.database.engine import init_db, session_scope
from app.database.models import (
    AgentPendingApproval,
    AgentRun,
    AuthMethod,
    ChatConversation,
    MCPServerConfig,
    MCPToolRegistry,
)
from app.database.repositories import (
    conversation_messages,
    create_run,
    get,
    get_approval,
    list_approvals,
    list_tools,
    new_id,
    run_events,
)
from app.mcp import diagnostics
from app.mcp.auth.manager import AuthManager
from app.mcp.auth.method_service import (
    create_method,
    delete_method,
    public_method,
    set_enabled as set_method_enabled,
    update_method,
)
from app.mcp.auth.oauth2 import OAuth2Auth
from app.mcp.errors import McpError
from app.mcp.router import tool_router
from app.mcp.service import (
    create_server,
    delete_server,
    public_server,
    public_tool,
    refresh_tools,
    set_enabled,
    set_tool_policy,
    update_server,
)
from app.memory.result_guard import get_owned_snapshot, read_snapshot
from app.security.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "web" / "dist"
ALLOWED_CLIENT_IPS = set(settings.server.allowed_ips)

_OAUTH_STATES: dict[str, tuple[str, float]] = {}

SESSION_COOKIE = "sloth_session"
SESSION_MAX_AGE = 86400


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_startup()
    init_db()
    yield


app = FastAPI(
    title="Sloth Smart Talk API",
    description="基于 MCP 的智能问数 Agent",
    version=PROJECT_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def _is_local(client_ip: str) -> bool:
    return client_ip in ALLOWED_CLIENT_IPS or client_ip.startswith("127.")


def _is_same_origin(request: Request) -> bool:
    if request.headers.get("sec-fetch-site") == "same-origin":
        return True
    host = request.url.netloc
    for header in ("origin", "referer"):
        value = request.headers.get(header)
        if value and urlparse(value).netloc == host:
            return True
    return False


@app.middleware("http")
async def guard_api(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        client_ip = request.client.host if request.client else ""
        if not (_is_local(client_ip) or _is_same_origin(request)):
            return JSONResponse(status_code=403, content={"detail": "接口禁止外部调用"})
    return await call_next(request)


class UserContext(BaseModel):
    user_id: str
    username: str
    role: str


def current_user(request: Request) -> UserContext:
    tokens = settings.security.token_index()
    if not tokens:
        if settings.security.allow_anonymous:
            return UserContext(user_id="local-user", username="local", role="admin")
        raise HTTPException(401, "未配置用户令牌")
    token = ""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
    # 页面使用 HttpOnly Cookie；EventSource 同源请求会自动携带，无需自定义 Header。
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        raise HTTPException(401, "需要 Bearer Token 或登录会话")
    digest = hashlib.sha256(token.encode()).hexdigest()
    descriptor = tokens.get(digest)
    if not descriptor:
        raise HTTPException(401, "令牌无效")
    return UserContext(
        user_id=str(descriptor.get("user_id", "unknown")),
        username=str(descriptor.get("username", descriptor.get("user_id", "unknown"))),
        role=str(descriptor.get("role", "user")),
    )


def require_admin(user: UserContext = Depends(current_user)) -> UserContext:
    if user.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


class LoginRequest(BaseModel):
    token: str


@app.post("/api/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response) -> dict:
    """校验配置中的 API Token 并写入 HttpOnly 会话 Cookie；不改变原有 Bearer 用法。"""
    tokens = settings.security.token_index()
    if not tokens:
        if settings.security.allow_anonymous:
            return {"status": "anonymous"}
        raise HTTPException(401, "未配置用户令牌")
    token = payload.token.strip()
    if hashlib.sha256(token.encode()).hexdigest() not in tokens:
        raise HTTPException(401, "令牌无效")
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return {"status": "ok"}


@app.post("/api/auth/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "ok"}


@app.get("/api/auth/me")
async def me(user: UserContext = Depends(current_user)) -> UserContext:
    return user


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str
    stream: bool = True


class ConversationPatch(BaseModel):
    title: str


class AuthMethodIn(BaseModel):
    name: str | None = None
    auth_type: str | None = None
    description: str | None = None
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class MCPServerIn(BaseModel):
    name: str | None = None
    server_alias: str | None = None
    domain_description: str | None = None
    transport_type: str | None = None
    endpoint_url: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    working_dir: str | None = None
    timeout_ms: int | None = None
    failure_threshold: int | None = None
    permission_mode: str | None = None
    auth_method_id: str | None = None
    headers: dict[str, str] | None = None
    enabled: bool | None = None


class ToolPolicyIn(BaseModel):
    risk_level: str | None = None
    enabled: bool | None = None


class ToolInvokeIn(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None


class OAuthCallbackIn(BaseModel):
    code: str
    state: str


def _owned_run(session: Session, run_id: str, user: UserContext) -> AgentRun:
    run = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
    if run is None or (user.role != "admin" and run.user_id != user.user_id):
        raise HTTPException(404, "运行记录不存在或无权访问")
    return run


def _owned_server(session: Session, server_id: str) -> MCPServerConfig:
    server = get(session, MCPServerConfig, server_id)
    if server is None:
        raise HTTPException(404, "MCP Server 不存在")
    return server


def _owned_tool(session: Session, server_id: str, tool_id: str) -> MCPToolRegistry:
    tool = get(session, MCPToolRegistry, tool_id)
    if tool is None or tool.server_id != server_id:
        raise HTTPException(404, "工具不存在")
    return tool


def _event_dict(row) -> dict[str, Any]:
    return {
        "type": row.event_type,
        "run_id": row.run_id,
        "event_seq": row.event_seq,
        "step_index": row.step_index,
        "tool_name": row.tool_name,
        "status": row.status,
        "latency_ms": row.latency_ms,
        "error_message": row.error_message,
        **row.masked_metadata,
    }


def _sse_frame(event: dict[str, Any]) -> str:
    seq = event.get("event_seq", "")
    return f"id: {seq}\nevent: {event.get('type', 'message')}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "sloth-smart-talk", "version": "2.0.0"}


# ── Chat / runs ─────────────────────────────────────────────────────
@app.post("/api/chat")
async def chat(request: ChatRequest, user: UserContext = Depends(current_user)):
    message = request.message.strip()
    if not message:
        raise HTTPException(400, "message 不能为空")
    with session_scope() as session:
        if request.conversation_id:
            conversation = conversation_service.owned(session, request.conversation_id, user.user_id)
        else:
            conversation = conversation_service.create(session, user.user_id)
        from app.database.repositories import create_message

        user_message = create_message(
            session, conversation.id, "USER", message, message_type="TEXT"
        )
        trace_id = new_id("trace")
        run = create_run(session, conversation.id, user.user_id, trace_id, user_message.id)
        run.status = "RUNNING"
        conversation_service.touch(session, conversation)
        payload = {
            "run_id": run.run_id,
            "trace_id": trace_id,
            "conversation_id": conversation.id,
            "status": run.status,
            "stream_url": f"/api/runs/{run.run_id}/events",
        }
    try:
        launch_run(payload["run_id"], trace_id, conversation.id, user.user_id, message)
    except RuntimeError as exc:
        with session_scope() as session:
            run = session.scalar(select(AgentRun).where(AgentRun.run_id == payload["run_id"]))
            if run:
                run.status = "FAILED"
                run.error_message = str(exc)
        raise HTTPException(429, str(exc)) from exc
    return payload


@app.get("/api/runs/{run_id}/events")
async def run_event_stream(
    run_id: str,
    request: Request,
    user: UserContext = Depends(current_user),
):
    with session_scope() as session:
        _owned_run(session, run_id, user)
    last_seen = 0
    header_value = request.headers.get("last-event-id") or request.query_params.get("event_seq")
    if header_value and str(header_value).isdigit():
        last_seen = int(header_value)
    queue = run_manager.subscribe(run_id)

    async def stream():
        nonlocal last_seen
        try:
            with session_scope() as session:
                replayed = run_events(session, run_id, last_seen)
                for row in replayed:
                    event = _event_dict(row)
                    last_seen = row.event_seq
                    yield _sse_frame(event)
                    if event["type"] in {"run_completed", "run_failed", "run_cancelled"}:
                        return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    with session_scope() as session:
                        run = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
                        if run and run.status in {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT"}:
                            break
                    continue
                seq = int(event.get("event_seq") or 0)
                if seq <= last_seen:
                    continue
                last_seen = seq
                yield _sse_frame(event)
                if event["type"] in {"run_completed", "run_failed", "run_cancelled"}:
                    break
        finally:
            run_manager.unsubscribe(run_id, queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        run = _owned_run(session, run_id, user)
        if run.status in {"COMPLETED", "FAILED", "CANCELLED"}:
            return {"run_id": run_id, "status": run.status}
        run.status = "CANCELLED"
    run_manager.cancel(run_id)
    return {"run_id": run_id, "status": "CANCELLED"}


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        run = _owned_run(session, run_id, user)
        return {
            "run_id": run.run_id,
            "trace_id": run.trace_id,
            "conversation_id": run.conversation_id,
            "status": run.status,
            "total_tokens": run.total_tokens,
            "total_tool_calls": run.total_tool_calls,
            "error_message": run.error_message,
            "started_at": run.started_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        }


@app.get("/api/runs/{run_id}/traces")
async def get_traces(run_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        _owned_run(session, run_id, user)
        return [_event_dict(row) for row in run_events(session, run_id)]


@app.get("/api/runs/{run_id}/events")
async def get_events_json(run_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        _owned_run(session, run_id, user)
        return [_event_dict(row) for row in run_events(session, run_id)]


# ── Conversations ───────────────────────────────────────────────────
@app.get("/api/conversations")
async def list_conversations(user: UserContext = Depends(current_user)):
    with session_scope() as session:
        return [
            conversation_service.to_dict(item)
            for item in conversation_service.list(session, user.user_id)
        ]


@app.post("/api/conversations")
async def create_conversation(user: UserContext = Depends(current_user)):
    with session_scope() as session:
        return conversation_service.to_dict(conversation_service.create(session, user.user_id))


@app.get("/api/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        return conversation_service.to_dict(
            conversation_service.owned(session, conversation_id, user.user_id)
        )


@app.patch("/api/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str,
    payload: ConversationPatch,
    user: UserContext = Depends(current_user),
):
    with session_scope() as session:
        conversation = conversation_service.owned(session, conversation_id, user.user_id)
        conversation_service.touch(session, conversation, payload.title)
        return conversation_service.to_dict(conversation)


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        conversation = conversation_service.owned(session, conversation_id, user.user_id)
        conversation_service.delete(session, conversation)
    return {"deleted": True}


@app.get("/api/conversations/{conversation_id}/messages")
async def get_messages(conversation_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        conversation_service.owned(session, conversation_id, user.user_id)
        return conversation_service.messages_to_dict(
            conversation_messages(session, conversation_id)
        )


# ── Managed auth methods ────────────────────────────────────────────
def _owned_method(session: Session, method_id: str) -> AuthMethod:
    method = get(session, AuthMethod, method_id)
    if method is None:
        raise HTTPException(404, "认证方式不存在")
    return method


@app.get("/api/auth-methods")
async def list_auth_methods(_admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return [public_method(item) for item in session.scalars(select(AuthMethod))]


@app.post("/api/auth-methods", status_code=201)
async def add_auth_method(
    payload: AuthMethodIn, _admin: UserContext = Depends(require_admin)
):
    try:
        with session_scope() as session:
            return public_method(create_method(session, payload.model_dump(exclude_unset=True)))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/auth-methods/{method_id}")
async def get_auth_method(method_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_method(_owned_method(session, method_id))


@app.put("/api/auth-methods/{method_id}")
async def edit_auth_method(
    method_id: str, payload: AuthMethodIn, _admin: UserContext = Depends(require_admin)
):
    try:
        with session_scope() as session:
            return public_method(
                update_method(session, _owned_method(session, method_id), payload.model_dump(exclude_unset=True))
            )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/auth-methods/{method_id}")
async def remove_auth_method(method_id: str, _admin: UserContext = Depends(require_admin)):
    try:
        with session_scope() as session:
            delete_method(session, _owned_method(session, method_id))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"deleted": True}


@app.post("/api/auth-methods/{method_id}/enable")
async def enable_auth_method(method_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_method(set_method_enabled(session, _owned_method(session, method_id), True))


@app.post("/api/auth-methods/{method_id}/disable")
async def disable_auth_method(method_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_method(set_method_enabled(session, _owned_method(session, method_id), False))


# ── MCP servers / tools ─────────────────────────────────────────────
@app.get("/api/mcp/servers")
async def list_mcp_servers(_admin: UserContext = Depends(require_admin)):
    from app.database.repositories import list_servers

    with session_scope() as session:
        return [public_server(item, session) for item in list_servers(session)]


@app.post("/api/mcp/servers", status_code=201)
async def add_mcp_server(
    payload: MCPServerIn, admin: UserContext = Depends(require_admin)
):
    try:
        with session_scope() as session:
            created = create_server(session, payload.model_dump(exclude_unset=True))
            return public_server(created, session)
    except (ValueError, McpError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/mcp/servers/{server_id}")
async def get_mcp_server(server_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_server(_owned_server(session, server_id), session)


@app.put("/api/mcp/servers/{server_id}")
async def edit_mcp_server(
    server_id: str, payload: MCPServerIn, _admin: UserContext = Depends(require_admin)
):
    try:
        with session_scope() as session:
            updated = update_server(
                session, _owned_server(session, server_id), payload.model_dump(exclude_unset=True)
            )
            return public_server(updated, session)
    except (ValueError, McpError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/mcp/servers/{server_id}")
async def remove_mcp_server(server_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        delete_server(session, _owned_server(session, server_id))
    return {"deleted": True}


@app.post("/api/mcp/servers/{server_id}/enable")
async def enable_mcp_server(server_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_server(set_enabled(session, _owned_server(session, server_id), True), session)


@app.post("/api/mcp/servers/{server_id}/disable")
async def disable_mcp_server(server_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_server(set_enabled(session, _owned_server(session, server_id), False), session)


@app.post("/api/mcp/servers/{server_id}/test")
async def test_mcp_server(
    server_id: str, user: UserContext = Depends(require_admin)
):
    with session_scope() as session:
        server = _owned_server(session, server_id)
        snapshot = public_server(server, session)
        result = await diagnostics.test_server(server, user.user_id, session)
    result["server"] = snapshot
    return result


@app.post("/api/mcp/servers/{server_id}/refresh-tools")
async def refresh_mcp_tools(server_id: str, _admin: UserContext = Depends(require_admin)):
    try:
        with session_scope() as session:
            return await refresh_tools(session, _owned_server(session, server_id))
    except McpError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/mcp/servers/{server_id}/tools")
async def list_mcp_tools(server_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        _owned_server(session, server_id)
        return [public_tool(tool) for tool in list_tools(session, server_id)]


@app.get("/api/mcp/servers/{server_id}/tools/{tool_id}")
async def get_mcp_tool(server_id: str, tool_id: str, _admin: UserContext = Depends(require_admin)):
    with session_scope() as session:
        return public_tool(_owned_tool(session, server_id, tool_id))


@app.patch("/api/mcp/servers/{server_id}/tools/{tool_id}")
async def update_mcp_tool(
    server_id: str,
    tool_id: str,
    payload: ToolPolicyIn,
    _admin: UserContext = Depends(require_admin),
):
    try:
        with session_scope() as session:
            tool = set_tool_policy(
                session, _owned_tool(session, server_id, tool_id), payload.model_dump(exclude_unset=True)
            )
            return public_tool(tool)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/tools/{tool_id}/invoke")
async def invoke_mcp_tool(
    server_id: str,
    tool_id: str,
    payload: ToolInvokeIn,
    user: UserContext = Depends(require_admin),
):
    from app.memory.result_guard import ToolResultGuard

    with session_scope() as session:
        server = _owned_server(session, server_id)
        tool = _owned_tool(session, server_id, tool_id)
        try:
            routed = tool_router.resolve(
                tool.namespaced_tool_name, payload.arguments, user.user_id, session
            )
        except McpError as exc:
            raise HTTPException(400, str(exc)) from exc

        if routed.decision == "APPROVE":
            approval = None
            if payload.approval_id:
                approval = get_approval(session, payload.approval_id)
                if (
                    approval is None
                    or approval.status != "APPROVED"
                    or approval.tool_name != tool.namespaced_tool_name
                    or not approval_manager.verify_arguments(approval, payload.arguments)
                ):
                    raise HTTPException(403, "审批无效或参数已变化")
            else:
                approval = approval_manager.request(
                    session,
                    run_id="manual-invoke",
                    conversation_id="",
                    user_id=user.user_id,
                    tool_name=tool.namespaced_tool_name,
                    arguments=payload.arguments,
                )
                return JSONResponse(
                    status_code=202,
                    content={"approval_required": True, "approval_id": approval.approval_id},
                )

        try:
            result = await tool_router.invoke(routed, user.user_id, session)
        except McpError as exc:
            raise HTTPException(400, str(exc)) from exc
        guarded = ToolResultGuard(session).process(
            result,
            conversation_id="",
            trace_id="manual-invoke",
            server_alias=routed.server_alias,
            tool_name=tool.namespaced_tool_name,
        )
        return guarded


@app.post("/api/mcp/servers/{server_id}/oauth/authorize")
async def oauth_authorize_url(
    server_id: str, user: UserContext = Depends(require_admin)
):
    with session_scope() as session:
        server = _owned_server(session, server_id)
        provider = AuthManager.for_server(server, session)
    if not isinstance(provider, OAuth2Auth):
        raise HTTPException(400, "该 Server 未使用 OAuth2 认证方式")
    state = secrets.token_urlsafe(24)
    _OAUTH_STATES[state] = (user.user_id, time.time() + 300)
    return {"state": state, "authorization_url": provider.authorization_url(user.user_id, state)}


@app.post("/api/mcp/servers/{server_id}/oauth/callback")
async def oauth_callback(
    server_id: str,
    payload: OAuthCallbackIn,
    user: UserContext = Depends(require_admin),
):
    record = _OAUTH_STATES.pop(payload.state, None)
    if not record or record[0] != user.user_id or record[1] < time.time():
        raise HTTPException(400, "OAuth2 state 无效或已过期")
    with session_scope() as session:
        server = _owned_server(session, server_id)
        provider = AuthManager.for_server(server, session)
    try:
        await provider.exchange_code(user.user_id, payload.code, payload.state, payload.state)
    except McpError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"authorized": True}


# ── Approvals ───────────────────────────────────────────────────────
def _approval_dict(row: AgentPendingApproval) -> dict:
    return {
        "approval_id": row.approval_id,
        "run_id": row.run_id,
        "conversation_id": row.conversation_id,
        "user_id": row.user_id,
        "tool_name": row.tool_name,
        "arguments": row.masked_arguments,
        "status": row.status,
        "expires_at": row.expires_at.isoformat(),
        "approved_by": row.approved_by,
        "approved_at": row.approved_at.isoformat() if row.approved_at else None,
    }


@app.get("/api/approvals")
async def list_approvals_api(user: UserContext = Depends(current_user)):
    with session_scope() as session:
        rows = list_approvals(
            session, None if user.role == "admin" else user.user_id
        )
        return [_approval_dict(row) for row in rows]


@app.get("/api/approvals/{approval_id}")
async def get_approval_api(approval_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        row = get_approval(session, approval_id)
        if row is None or (user.role != "admin" and row.user_id != user.user_id):
            raise HTTPException(404, "审批记录不存在或无权访问")
        return _approval_dict(row)


@app.post("/api/approvals/{approval_id}/approve")
async def approve(approval_id: str, user: UserContext = Depends(current_user)):
    return await _decide_approval(approval_id, True, user)


@app.post("/api/approvals/{approval_id}/reject")
async def reject(approval_id: str, user: UserContext = Depends(current_user)):
    return await _decide_approval(approval_id, False, user)


async def _decide_approval(approval_id: str, approved: bool, user: UserContext) -> dict:
    with session_scope() as session:
        row = get_approval(session, approval_id)
        if row is None or (user.role != "admin" and row.user_id != user.user_id):
            raise HTTPException(404, "审批记录不存在或无权访问")
        try:
            approval_manager.resolve(session, row, approved, user.user_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        result = _approval_dict(row)
        run_id = row.run_id
    await run_manager.resolve_approval(run_id, approval_id, approved)
    return result


# ── Snapshots ───────────────────────────────────────────────────────
@app.get("/api/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        try:
            row = get_owned_snapshot(session, snapshot_id, user_id=user.user_id, role=user.role)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        return {
            "snapshot_id": row.snapshot_id,
            "conversation_id": row.conversation_id,
            "server_alias": row.server_alias,
            "tool_name": row.tool_name,
            "row_count": row.row_count,
            "schema_meta": row.schema_meta,
            "expires_at": row.expires_at.isoformat(),
            "created_at": row.created_at.isoformat(),
        }


@app.get("/api/snapshots/{snapshot_id}/rows")
async def get_snapshot_rows(
    snapshot_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    user: UserContext = Depends(current_user),
):
    with session_scope() as session:
        try:
            return read_snapshot(
                session, snapshot_id, offset=offset, limit=limit,
                user_id=user.user_id, role=user.role,
            )
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc


@app.get("/api/snapshots/{snapshot_id}/export")
async def export_snapshot(snapshot_id: str, user: UserContext = Depends(current_user)):
    with session_scope() as session:
        try:
            data = read_snapshot(
                session, snapshot_id, offset=0, limit=500,
                user_id=user.user_id, role=user.role,
            )
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
    rows = mask_secrets(data.get("rows") or [])
    buffer = io.StringIO()
    fields = sorted({key for row in rows if isinstance(row, dict) for key in row})
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        if isinstance(row, dict):
            writer.writerow({key: row.get(key) for key in fields})
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{snapshot_id}.csv"'},
    )


# ── Static frontend ─────────────────────────────────────────────────
if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    if full_path.strip("/") in {"docs", "redoc", "openapi.json"}:
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        return JSONResponse(
            {"status": "ok", "message": "前端尚未构建，请先执行 npm run build"}, status_code=200
        )
    candidate = (STATIC_DIR / full_path).resolve()
    static_root = STATIC_DIR.resolve()
    if candidate.is_file() and (candidate == static_root or static_root in candidate.parents):
        return FileResponse(candidate)
    return FileResponse(index)
