"""观察节点：把已执行调用与结果回填为消息，并根据失败数量设置本轮状态。"""

from __future__ import annotations

from langchain_core.messages import AIMessage, ToolMessage

from app.agent.run_manager import run_manager
from app.config.settings import settings


def make_observe_node(emit):
    """构造观察节点。"""
    async def observe(state):
        """回填本轮工具调用与结果消息，并按是否存在失败结果设置 PARTIAL/RUNNING 状态。"""
        if run_manager.is_cancelled(state["run_id"]):
            from app.agent.run_manager import RunCancelled
            raise RunCancelled(state["run_id"])
        calls = state.get("executed_calls") or []
        messages = list(state["messages"])
        if calls:
            messages.append(
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": call["name"],
                            "args": call["args"],
                            "id": call["id"],
                            "type": "tool_call",
                        }
                        for call in calls
                    ],
                )
            )
        for result in state.get("tool_results") or []:
            messages.append(
                ToolMessage(content=result["content"], tool_call_id=result["tool_call_id"])
            )
        # 任一工具失败则标记 PARTIAL，保留部分结果但不中断循环。
        failures = sum(1 for result in state.get("tool_results") or [] if result["is_error"])
        await emit(
            "status",
            {
                "status": "正在观察工具结果",
                "failed_tools": failures,
                "iteration": state.get("iteration", 0),
            },
            step_index=state.get("iteration", 0),
        )
        return {
            "messages": messages,
            "status": "PARTIAL" if failures else "RUNNING",
        }

    return observe
