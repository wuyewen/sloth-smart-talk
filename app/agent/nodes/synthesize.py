"""汇总节点：生成最终回答，落库消息与运行结果，并完成会话收尾。"""

from __future__ import annotations

from langchain_core.messages import HumanMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import chat_model
from app.database.engine import utcnow
from app.database.models import AgentRun, ChatConversation
from app.database.repositories import create_message


def _chunks(text: str, size: int = 48) -> list[str]:
    """按固定长度切分答案以便分片推送；空文本返回单个空字符串分片。"""
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def make_synthesize_node(session: Session, conversation: ChatConversation, emit):
    """构造汇总节点，负责最终回答的生成与运行收尾。"""
    async def synthesize(state):
        """已有答案时直接落库，否则追加提示词调用大模型生成；随后更新运行记录、会话标题并发送完成事件。"""
        answer = state.get("answer") or ""
        # 上游已给出答案时不再调用大模型，避免重复生成。
        if not answer:
            await emit("status", {"status": "正在汇总分析结果"})
            prompt = state["messages"] + [
                HumanMessage(
                    content="请基于以上工具结果给出最终中文回答；说明数据来源，缺失数据必须明确指出。"
                )
            ]
            response = await chat_model(session).ainvoke(prompt)
            answer = response.content if isinstance(response.content, str) else str(response.content)
            for chunk in _chunks(answer):
                await emit("answer_delta", {"delta": chunk})

        # 将最终答案落库为助手消息。
        create_message(
            session,
            conversation.id,
            "ASSISTANT",
            answer,
            message_type="FINAL",
            trace_id=state["trace_id"],
            token_count=state.get("total_tokens", 0),
        )
        # 收尾运行记录：状态、完成时间、token 与工具调用计数。
        run = session.scalar(select(AgentRun).where(AgentRun.run_id == state["run_id"]))
        if run:
            run.status = "COMPLETED"
            run.finished_at = utcnow()
            run.total_tokens = state.get("total_tokens", 0)
            run.total_tool_calls = state.get("tool_calls_count", 0)
        conversation.title = (
            state["question"][:40] if conversation.title == "新会话" else conversation.title
        )
        session.commit()
        await emit("run_completed", {"answer": answer, "status": "COMPLETED"})
        return {"answer": answer, "status": "COMPLETED"}

    return synthesize
