"""Token 计数与上下文分区预算。"""

from __future__ import annotations

import json
from typing import Any

from app.config.settings import settings

try:  # 可选依赖；缺失时退化为按字符数的保守估计。
    import tiktoken
except ImportError:  # pragma: no cover - 取决于运行环境
    tiktoken = None

# 进程内缓存编码器，避免重复加载。
_encoder = None


def _get_encoder():
    """惰性加载 tiktoken 编码器；离线无模型缓存时同样降级。"""
    global _encoder
    if tiktoken is None:
        return None
    if _encoder is None:
        try:
            _encoder = tiktoken.get_encoding("cl100k_base")
        except Exception:  # pragma: no cover - 离线环境无模型缓存
            _encoder = None
    return _encoder


def count_tokens(text: Any) -> int:
    """统计 Token 数；非字符串按 JSON 序列化，无编码器时按约 3 字符/Token 粗估。"""
    if text is None:
        return 0
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False, default=str)
    encoder = _get_encoder()
    if encoder:
        return len(encoder.encode(text))
    return max(1, len(text) // 3)


class TokenBudget:
    def __init__(self, context_window: int | None = None):
        """按模型上下文窗口设定压缩水位线与输出预留空间。

        输入上限取 agent 配置与窗口一半的较小值，避免输入占满导致模型无法输出。
        """
        self.context_window = context_window or settings.llm.context_window
        self.max_input = min(settings.agent.max_input_context_tokens, self.context_window // 2)
        self.output_reserve = min(4096, self.context_window // 4)
        self.input_budget = max(1024, self.context_window - self.output_reserve)

    def allocate(self, tool_schema_tokens: int, summary_tokens: int, question_tokens: int) -> dict[str, int]:
        """为系统提示、工具定义、摘要、最近消息与问题分配预算，并预留输出 Token。"""
        fixed = tool_schema_tokens + min(summary_tokens, settings.context.summary_max_tokens) + question_tokens
        recent = max(512, self.max_input - fixed)
        return {
            "system": 800,
            "tools": tool_schema_tokens,
            "summary": min(summary_tokens, settings.context.summary_max_tokens),
            "recent": recent,
            "question": question_tokens,
            "output_reserve": self.output_reserve,
        }

    def should_compress(self, used_tokens: int) -> bool:
        """历史消息 Token 达到输入预算的压缩阈值时触发摘要压缩。"""
        return used_tokens >= self.input_budget * settings.context.compression_threshold
