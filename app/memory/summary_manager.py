"""滚动会话摘要：限时生成、限额裁剪，失败时安全降级。"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from app.agent.llm import chat_model
from app.config.settings import settings
from app.memory.token_budget import count_tokens

# 摘要固定字段：覆盖目标、指标口径、时间范围、用户纠正、结论、工具历史与待办。
SUMMARY_KEYS = (
    "user_goal", "business_metrics", "time_range", "filters", "business_definitions",
    "important_corrections", "key_conclusions", "key_numbers", "tool_history", "pending_tasks",
)


class SummaryManager:
    def __init__(self):
        """按会话维护独立锁，避免同一会话并发压缩相互覆盖。"""
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, conversation_id: str) -> asyncio.Lock:
        """获取会话级异步锁，首次访问时惰性创建。"""
        return self._locks.setdefault(conversation_id, asyncio.Lock())

    async def compress(self, session, conversation_id: str, messages: list[dict]) -> dict:
        """在会话锁内生成摘要；超时或任何异常都降级，不阻塞主问答流程。"""
        async with self._lock(conversation_id):
            try:
                return await asyncio.wait_for(
                    self._summarize(session, messages),
                    timeout=settings.context.summary_timeout_ms / 1000,
                )
            except Exception:
                return self._fallback(messages)

    async def _summarize(self, session, messages: list[dict]) -> dict:
        """调用模型把历史对话压缩为结构化 JSON，并限制摘要 Token 上限。

        只取最近 40 条消息、最多 3 万字符作为输入；摘要超限时仅保留目标、指标、
        时间范围与筛选条件四个核心字段。
        """
        prompt = (
            "把以下历史对话压缩为结构化 JSON，保留用户真实目标、指标、时间范围、筛选条件、"
            "统计口径、用户纠正、关键结论、重要数值、已调用工具和未完成任务。"
            "只输出 JSON，不要输出解释。字段：" + ", ".join(SUMMARY_KEYS) + "\n"
            + json.dumps(messages[-40:], ensure_ascii=False, default=str)[:30000]
        )
        response = await chat_model(session).ainvoke(prompt)
        text = response.content if isinstance(response.content, str) else str(response.content)
        match = re.search(r"\{.*\}", text, re.DOTALL)
        parsed = json.loads(match.group(0)) if match else {}
        if not isinstance(parsed, dict):
            raise ValueError("摘要结果不是对象")
        summary = {key: parsed.get(key) for key in SUMMARY_KEYS if key in parsed}
        if count_tokens(json.dumps(summary, ensure_ascii=False)) > settings.context.summary_max_tokens:
            summary = {key: summary[key] for key in ("user_goal", "business_metrics", "time_range", "filters")}
        return summary

    @staticmethod
    def _fallback(messages: list[dict]) -> dict:
        """超时或失败时返回最小摘要，绝不让压缩拖垮主问答流程。"""
        goals = [str(m.get("content", "")) for m in messages if m.get("role") == "USER"]
        return {
            "user_goal": goals[-1][:500] if goals else "",
            "business_metrics": [],
            "time_range": "",
            "filters": {},
            "business_definitions": [],
            "important_corrections": [],
            "key_conclusions": [],
            "key_numbers": [],
            "tool_history": [],
            "pending_tasks": [],
        }


summary_manager = SummaryManager()
