"""大模型工厂：优先读取数据库中的启用配置，密钥落库加密、使用时解密；无配置时回退全局设置。"""

from __future__ import annotations

from langchain_openai import ChatOpenAI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import settings
from app.database.models import LLMConfig
from app.security.encryption import decrypt


def chat_model(session: Session | None = None, config: LLMConfig | None = None):
    """构造 ChatOpenAI 实例：显式配置优先，其次取数据库中最早启用的配置，最后回退全局设置。

    数据库配置的模型参数可覆盖默认的 temperature/max_tokens，剩余参数透传给客户端；
    已加密的 API Key 在此解密后使用。
    """
    if config is None and session is not None:
        config = session.scalar(
            select(LLMConfig).where(LLMConfig.enabled.is_(True)).order_by(LLMConfig.created_at)
        )
    if config:
        api_key = decrypt(config.api_key_encrypted) if config.api_key_encrypted else settings.llm.api_key
        params = dict(config.model_parameters or {})
        return ChatOpenAI(
            model=config.model_name,
            api_key=api_key,
            base_url=config.api_base or settings.llm.api_base,
            temperature=params.pop("temperature", settings.llm.temperature),
            max_tokens=params.pop("max_tokens", settings.llm.max_tokens),
            **params,
        )
    return ChatOpenAI(
        model=settings.llm.model_name,
        api_key=settings.llm.api_key,
        base_url=settings.llm.api_base,
        temperature=settings.llm.temperature,
        max_tokens=settings.llm.max_tokens,
    )
