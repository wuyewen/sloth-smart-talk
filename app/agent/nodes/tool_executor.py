"""工具执行节点：完成审批路由、并发调用、结果守卫校验与消息持久化。"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.run_manager import RunCancelled, run_manager
from app.approval.manager import approval_manager
from app.config.settings import settings
from app.database.engine import utcnow
from app.database.models import AgentRun, ChatConversation
from app.database.repositories import create_message, new_id
from app.mcp.errors import McpError, compact_error
from app.mcp.router import tool_router
from app.memory.result_guard import ToolResultGuard, read_snapshot
from app.security.sanitizer import mask_secrets


def _safe_content(value: Any) -> str:
    """序列化工具结果并按配置上限截断，避免大体积内容进入后续模型上下文。"""
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text[: settings.context.tool_result_max_tokens * 4]


def make_tool_executor_node(session: Session, conversation: ChatConversation, user_id: str, emit):
    """构造工具执行节点，用信号量限制单次运行中的工具并发度。"""
    semaphore = asyncio.Semaphore(settings.agent.max_parallel_tools)

    async def execute(state):
        """执行本轮全部工具调用：先准备路由与审批，再并发调用，最后守卫结果并落库。"""
        guard = ToolResultGuard(session)
        prepared: list[dict] = []
        # 本轮全部调用属于同一批：历史恢复时据此合并为一条 AIMessage。
        batch_id = new_id("batch")

        # 准备阶段：检查取消状态、记录调用消息、解析 MCP 路由并处理审批。
        for call in state["tool_calls"]:
            if run_manager.is_cancelled(state["run_id"]):
                raise RunCancelled(state["run_id"])
            name, args, call_id = call["name"], call["args"], call["id"]
            await emit(
                "tool_call_started",
                {
                    "tool_name": name,
                    "tool_call_id": call_id,
                    "arguments": mask_secrets(args),
                },
                tool_name=name,
                status="RUNNING",
            )
            item: dict[str, Any] = {
                "name": name,
                "args": args,
                "call_id": call_id,
                "started": time.monotonic(),
                "approval_id": "",
            }
            item["call_message"] = create_message(
                session,
                conversation.id,
                "ASSISTANT",
                {"arguments": args},
                message_type="TOOL_CALL",
                trace_id=state["trace_id"],
                tool_call_id=call_id,
                tool_name=name,
                metadata={"server_alias": "internal", "tool_call_batch": batch_id},
            )
            # 内部快照读取不走 MCP 路由，也不需要审批。
            if name == "read_snapshot":
                item["kind"] = "internal"
            else:
                # 其余调用由 MCP 路由校验工具可用性、权限及是否需要审批；
                # 路由失败直接生成错误结果，不再进入执行阶段。
                try:
                    routed = tool_router.resolve(name, args, user_id, session)
                except McpError as exc:
                    item["error"] = compact_error(exc)
                    prepared.append(item)
                    continue
                item["kind"] = "mcp"
                item["routed"] = routed
                item["call_message"].message_metadata = {
                    "server_alias": routed.server_alias,
                    "tool_call_batch": batch_id,
                }
                # 需要人工审批：运行转入 WAITING_APPROVAL 并挂起等待，结束后恢复 RUNNING。
                if routed.decision == "APPROVE":
                    approval = approval_manager.request(
                        session,
                        run_id=state["run_id"],
                        conversation_id=conversation.id,
                        user_id=user_id,
                        tool_name=name,
                        arguments=args,
                    )
                    run_row = session.scalar(
                        select(AgentRun).where(AgentRun.run_id == state["run_id"])
                    )
                    if run_row:
                        run_row.status = "WAITING_APPROVAL"
                    session.commit()  # 立即提交，使审批记录对审批 API 可见
                    item["approval_id"] = approval.approval_id
                    await emit(
                        "approval_required",
                        {
                            "approval_id": approval.approval_id,
                            "tool_name": name,
                            "arguments": approval.masked_arguments,
                            "expires_at": approval.expires_at.isoformat(),
                        },
                        tool_name=name,
                        status="WAITING_APPROVAL",
                    )
                    approved = await run_manager.wait_for_approval(
                        approval.approval_id, state["run_id"], timeout=300
                    )
                    run_row = session.scalar(
                        select(AgentRun).where(AgentRun.run_id == state["run_id"])
                    )
                    if run_row:
                        run_row.status = "RUNNING"
                    # 拒绝或超时都按鉴权失败处理，记为不可重试错误。
                    if not approved:
                        item["error"] = {
                            "error_type": "MCP_AUTH_ERROR",
                            "message": "审批被拒绝或超时",
                            "retryable": False,
                        }
                        prepared.append(item)
                        continue
                    # 审批后参数被改写则原审批失效，避免“批 A 调 B”。
                    if not approval_manager.verify_arguments(approval, args):
                        item["error"] = {
                            "error_type": "MCP_AUTH_ERROR",
                            "message": "调用参数已变化，原审批失效",
                            "retryable": False,
                        }
                        prepared.append(item)
                        continue
            prepared.append(item)

        async def run_one(item: dict) -> dict:
            """在并发度约束下执行单条调用；已带错误的条目直接返回，异常统一转成结构化错误。"""
            if "error" in item:
                return item
            async with semaphore:
                if run_manager.is_cancelled(state["run_id"]):
                    raise RunCancelled(state["run_id"])
                try:
                    if item["kind"] == "internal":
                        result = read_snapshot(
                            session,
                            str(item["args"].get("snapshot_id", "")),
                            offset=int(item["args"].get("offset") or 0),
                            limit=int(item["args"].get("limit") or 50),
                            fields=item["args"].get("fields"),
                            condition=item["args"].get("condition"),
                            aggregate=item["args"].get("aggregate"),
                            # 快照归属以当前会话为准，模型只能提供快照 ID，不能越权指定会话。
                            user_id=user_id,
                            conversation_id=conversation.id,
                        )
                    else:
                        result = await tool_router.invoke(
                            item["routed"], user_id, session
                        )
                    item["result"] = result
                # MCP 错误保留原始错误类型；其他异常兜底为执行错误，避免单个工具拖垮整轮。
                except McpError as exc:
                    item["error"] = compact_error(exc)
                except Exception as exc:  # noqa: BLE001
                    item["error"] = {
                        "error_type": "MCP_TOOL_EXECUTION_ERROR",
                        "message": str(exc)[:500],
                        "retryable": False,
                    }
                return item

        # 并发执行所有已准备条目；取消异常会向上传递到运行层。
        executed = await asyncio.gather(*(run_one(item) for item in prepared))
        # 汇总阶段：计算耗时、记录事件与消息，并裁剪送入上下文的结果。
        tool_results: list[dict] = []
        for item in executed:
            latency = int((time.monotonic() - item["started"]) * 1000)
            name, call_id = item["name"], item["call_id"]
            routed = item.get("routed")
            server_alias = routed.server_alias if routed else "internal"
            # 成功与失败分别广播完成/失败事件，但都持久化工具结果消息。
            if "error" in item:
                error = item["error"]
                content: dict = {"error": True, **error}
                await emit(
                    "tool_call_failed",
                    {
                        "tool_name": name,
                        "tool_call_id": call_id,
                        "error": error,
                        "latency_ms": latency,
                    },
                    tool_name=name,
                    target_mcp=server_alias,
                    status="FAILED",
                    latency_ms=latency,
                    error_message=str(error.get("message", "")),
                )
            else:
                # 成功结果经守卫检查体积，必要时生成摘要与快照。
                content = guard.process(
                    item["result"],
                    conversation_id=conversation.id,
                    trace_id=state["trace_id"],
                    server_alias=server_alias,
                    tool_name=name,
                )
                await emit(
                    "tool_call_completed",
                    {
                        "tool_name": name,
                        "tool_call_id": call_id,
                        "latency_ms": latency,
                        "truncated": bool(content.get("truncated")),
                        "snapshot_id": (content.get("summary") or {}).get("snapshot_id", ""),
                    },
                    tool_name=name,
                    target_mcp=server_alias,
                    status="COMPLETED",
                    latency_ms=latency,
                )
            create_message(
                session,
                conversation.id,
                "TOOL",
                content,
                message_type="TOOL_RESULT",
                trace_id=state["trace_id"],
                tool_call_id=call_id,
                tool_name=name,
                snapshot_id=(content.get("summary") or {}).get("snapshot_id", ""),
                metadata={"latency_ms": latency, "server_alias": server_alias},
                message_status="ERROR" if content.get("error") else "OK",
            )
            tool_results.append(
                {
                    "tool_call_id": call_id,
                    "name": name,
                    "content": _safe_content(content),
                    "is_error": bool(content.get("error")),
                }
            )
        session.commit()
        return {
            "tool_results": tool_results,
            "executed_calls": [
                {"id": item["call_id"], "name": item["name"], "args": item["args"]}
                for item in executed
            ],
            "tool_calls_count": state.get("tool_calls_count", 0) + len(tool_results),
            "tool_calls": [],
            "status": "RUNNING",
        }

    return execute
