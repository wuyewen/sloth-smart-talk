"""LangGraph Agent 状态：一次运行在各节点之间传递的共享字典结构。"""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.messages import BaseMessage


class AgentState(TypedDict, total=False):
    """一次运行的共享状态，所有字段均为可选，节点只写入自己负责的部分。

    标识与输入：run_id、trace_id、conversation_id、user_id、question、input_message_id。
    模型上下文：messages、tool_definitions。
    预算计数：iteration、tool_calls_count、total_tokens。
    当轮工具数据：tool_calls、tool_results。
    输出与状态：answer、answer_chunks、error、status。
    """
    run_id: str
    trace_id: str
    conversation_id: str
    user_id: str
    question: str
    input_message_id: str
    messages: list[BaseMessage]
    tool_definitions: list[dict]
    iteration: int
    tool_calls_count: int
    total_tokens: int
    tool_calls: list[dict]
    tool_results: list[dict]
    answer: str
    answer_chunks: list[str]
    error: str
    status: str
