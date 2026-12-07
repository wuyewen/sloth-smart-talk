"""决策节点：让大模型基于当前上下文决定直接回答，还是发起工具调用。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agent.llm import chat_model
from app.agent.run_manager import RunCancelled, run_manager


def _chunks(text: str, size: int = 48) -> list[str]:
    """按固定长度切分文本以便分片推送；空文本返回单个空字符串分片。"""
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def make_decision_node(session: Session, emit):
    """构造决策节点；节点开始时先检查运行是否已被取消。"""
    async def decide(state):
        """调用绑定工具的大模型：有工具调用则写入待执行列表，否则分片推送答案并标记完成。"""
        if run_manager.is_cancelled(state["run_id"]):
            raise RunCancelled(state["run_id"])
        await emit("status", {"status": "正在决定下一步", "step_index": state.get("iteration", 1)})
        model = chat_model(session).bind_tools(state["tool_definitions"], tool_choice="auto")
        response = await model.ainvoke(state["messages"])
        messages = state["messages"] + [response]
        usage = response.usage_metadata or {}
        tokens = int(usage.get("total_tokens") or 0)
        calls = [
            {
                "id": call.get("id") or f"call_{index}",
                "name": call["name"],
                "args": call.get("args") or {},
            }
            for index, call in enumerate(response.tool_calls or [])
        ]
        # 有工具调用时先广播执行计划，答案留到后续节点生成。
        if calls:
            await emit("plan_summary", {"tool_names": [call["name"] for call in calls]})
            return {
                "messages": messages,
                "tool_calls": calls,
                "iteration": state.get("iteration", 0) + 1,
                "total_tokens": state.get("total_tokens", 0) + tokens,
            }

        # 无工具调用视为最终回答：分片推送后标记运行完成。
        answer = response.content if isinstance(response.content, str) else str(response.content)
        for chunk in _chunks(answer):
            await emit("answer_delta", {"delta": chunk})
        return {
            "messages": messages,
            "tool_calls": [],
            "answer": answer,
            "total_tokens": state.get("total_tokens", 0) + tokens,
            "iteration": state.get("iteration", 0) + 1,
            "status": "COMPLETED",
        }

    return decide
