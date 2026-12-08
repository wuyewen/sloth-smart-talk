"""LangGraph Agent 编排：单个 Agent 挂载多个 MCP 工具，按“理解→决策→执行→观察→汇总”流转。"""

from __future__ import annotations

import asyncio
import logging

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.nodes.decision import make_decision_node
from app.agent.nodes.observe import make_observe_node
from app.agent.nodes.synthesize import make_synthesize_node
from app.agent.nodes.tool_executor import make_tool_executor_node
from app.agent.nodes.understand import make_understand_node
from app.agent.run_manager import RunCancelled, run_manager
from app.agent.state import AgentState
from app.config.settings import settings
from app.database.engine import session_scope, utcnow
from app.database.models import AgentRun, ChatConversation
from app.database.repositories import get, save_checkpoint

logger = logging.getLogger(__name__)


def build_graph(session: Session, conversation: ChatConversation, user_id: str, emit) -> object:
    """组装并编译状态图：注册五个业务节点与一个检查点节点，配置分支路由后返回可执行图。

    正常路径为“理解→决策→（有工具调用则执行→观察→检查点→再决策）→汇总→结束”；
    预算耗尽时由检查点分支直接进入汇总。
    """
    builder = StateGraph(AgentState)
    builder.add_node("understand", make_understand_node(session, conversation, emit))
    builder.add_node("decide", make_decision_node(session, emit))
    builder.add_node("execute", make_tool_executor_node(session, conversation, user_id, emit))
    builder.add_node("observe", make_observe_node(emit))
    builder.add_node("synthesize", make_synthesize_node(session, conversation, emit))

    async def checkpoint(state):
        """每轮工具执行后保存检查点，仅记录计数、状态与截断后的答案摘要。"""
        save_checkpoint(
            session,
            state["run_id"],
            {
                "iteration": state.get("iteration", 0),
                "tool_calls_count": state.get("tool_calls_count", 0),
                "message_count": len(state.get("messages") or []),
                "status": state.get("status", ""),
                "answer": (state.get("answer") or "")[:2000],
            },
        )
        session.commit()
        return {}

    builder.add_node("checkpoint", checkpoint)

    builder.set_entry_point("understand")
    builder.add_edge("understand", "decide")
    # 决策结果分流：有工具调用则执行，否则直接生成最终答案。
    builder.add_conditional_edges(
        "decide",
        lambda state: "execute" if state.get("tool_calls") else "synthesize",
        {"execute": "execute", "synthesize": "synthesize"},
    )
    builder.add_edge("execute", "observe")
    builder.add_edge("observe", "checkpoint")

    def route_observe(state: AgentState) -> str:
        """检查点后的分流：迭代数、工具调用数或 token 数任一达到上限即转入汇总。"""
        exhausted = (
            state.get("iteration", 0) >= settings.agent.max_iterations
            or state.get("tool_calls_count", 0) >= settings.agent.max_tool_calls
            or state.get("total_tokens", 0) >= settings.agent.max_tokens_per_run
        )
        return "synthesize" if exhausted else "decide"

    builder.add_conditional_edges(
        "checkpoint", route_observe, {"decide": "decide", "synthesize": "synthesize"}
    )
    builder.add_edge("synthesize", END)
    return builder.compile()


async def run_agent(
    run_id: str,
    trace_id: str,
    conversation_id: str,
    user_id: str,
    question: str,
) -> dict:
    """执行一次完整 Agent 运行：构造初始状态、限时驱动状态图并按结果写入运行记录。

    成功时保存完成检查点；超时、取消和其他异常分别落库为 TIMEOUT/CANCELLED/FAILED，
    并广播对应的结束事件，避免运行停留在中间状态。
    """
    with session_scope() as session:
        conversation = get(session, ChatConversation, conversation_id)
        if conversation is None:
            raise ValueError("会话不存在")
        run_row = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
        input_message_id = run_row.input_message_id if run_row else ""

        async def emit(event_type: str, payload: dict | None = None, **kwargs):
            """绑定本次运行的标识与数据库会话；每条事件落库后立即提交再广播。"""
            return await run_manager.emit(
                run_id, trace_id, event_type, payload, session=session, **kwargs
            )

        await emit("run_started", {"question": question, "trace_id": trace_id})
        graph = build_graph(session, conversation, user_id, emit)
        initial: AgentState = {
            "run_id": run_id,
            "trace_id": trace_id,
            "conversation_id": conversation_id,
            "user_id": user_id,
            "question": question,
            "input_message_id": input_message_id,
            "messages": [],
            "tool_definitions": [],
            "iteration": 0,
            "tool_calls_count": 0,
            "total_tokens": 0,
            "tool_calls": [],
            "tool_results": [],
            "answer": "",
        }
        try:
            final = await asyncio.wait_for(
                graph.ainvoke(
                    initial, config={"recursion_limit": settings.agent.max_iterations * 4}
                ),
                timeout=settings.agent.max_run_duration_ms / 1000,
            )
            save_checkpoint(
                session,
                run_id,
                {
                    "iteration": final.get("iteration", 0),
                    "tool_calls_count": final.get("tool_calls_count", 0),
                    "status": "COMPLETED",
                    "answer": (final.get("answer") or "")[:2000],
                },
            )
            return {
                "status": "COMPLETED",
                "answer": final.get("answer", ""),
                "tool_calls": final.get("tool_calls_count", 0),
            }
        # 超时：更新运行状态并广播失败事件，返回空答案。
        except asyncio.TimeoutError:
            run = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
            if run:
                run.status = "TIMEOUT"
                run.finished_at = utcnow()
                run.error_message = "Agent 运行超过最大时长"
            await emit("run_failed", {"error": "Agent 运行超过最大时长"})
            return {"status": "TIMEOUT", "answer": ""}
        # 用户取消：运行标记为 CANCELLED，不记录错误信息。
        except RunCancelled:
            run = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
            if run:
                run.status = "CANCELLED"
                run.finished_at = utcnow()
            await emit("run_cancelled", {"reason": "用户取消"})
            return {"status": "CANCELLED", "answer": ""}
        # 兜底：其他异常统一标记为 FAILED，并记录截断后的错误信息。
        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent Run 失败: %s", run_id)
            run = session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
            if run:
                run.status = "FAILED"
                run.finished_at = utcnow()
                run.error_message = str(exc)[:1000]
            await emit("run_failed", {"error": str(exc)[:1000]})
            return {"status": "FAILED", "answer": "", "error": str(exc)[:1000]}
