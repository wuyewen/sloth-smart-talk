"""理解节点：注册可用工具定义，并构建受窗口与摘要约束的模型上下文。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.database.models import ChatConversation
from app.memory.context_manager import context_manager
from app.mcp.registry import tool_registry

# 内部能力而非 MCP Server 工具：让模型能分页读取被守卫截断保存的大结果快照。
SNAPSHOT_TOOL = {
    "name": "read_snapshot",
    "description": "内部能力：读取已保存的大型工具结果快照，支持分页、字段筛选、条件过滤和聚合。不是 MCP Server 工具。",
    "parameters": {
        "type": "object",
        "properties": {
            "snapshot_id": {"type": "string", "description": "快照 ID"},
            "offset": {"type": "integer", "description": "分页偏移，默认 0"},
            "limit": {"type": "integer", "description": "每页记录数，默认 50"},
            "fields": {"type": "array", "items": {"type": "string"}},
            "condition": {"type": "object"},
            "aggregate": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "operation": {"type": "string", "enum": ["sum", "avg", "min", "max", "count"]},
                },
            },
        },
        "required": ["snapshot_id"],
    },
    "risk_level": "READ",
}


def make_understand_node(session: Session, conversation: ChatConversation, emit):
    """构造理解节点。"""
    async def understand(state):
        """汇总可用工具定义并构建上下文；若期间发生历史压缩，则广播压缩事件。"""
        await emit("status", {"status": "正在理解问题并构建上下文"})
        definitions = tool_registry.agent_tools(session) + [SNAPSHOT_TOOL]
        # 记录构建前的摘要版本，用于识别本次是否触发了上下文压缩。
        version_before = conversation.summary_version
        messages = await context_manager.build(
            session,
            conversation,
            state["question"],
            definitions,
            input_message_id=state.get("input_message_id", ""),
        )
        if conversation.summary_version != version_before:
            session.commit()
            await emit(
                "context_compressed",
                {
                    "summary_version": conversation.summary_version,
                    "fields": sorted((conversation.rolling_summary or {}).keys()),
                },
            )
        return {
            "messages": messages,
            "tool_definitions": definitions,
            "iteration": state.get("iteration", 0) + 1,
            "status": "RUNNING",
        }

    return understand
