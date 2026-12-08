"""验证上下文压缩水位更新以及构建提示时包含当前问题与历史摘要。"""

from app.config.settings import settings
from app.conversation.service import conversation_service
from app.database.engine import session_scope
from app.database.repositories import create_message
from app.memory.context_manager import context_manager
from app.memory.summary_manager import summary_manager
from tests.base import DatabaseTestCase


class ContextManagerTests(DatabaseTestCase):
    """共享前置条件：DatabaseTestCase 提供隔离数据库，且用例会在结束时还原压缩阈值与摘要器。"""

    async def test_compression_updates_summary_watermark(self):
        """验证压缩后写入滚动摘要并推进消息水位与版本；前置条件为临时降低压缩阈值并用假压缩器替换 summary_manager.compress。"""
        original = settings.context.compression_threshold
        settings.context.compression_threshold = 0.0001
        original_compress = summary_manager.compress

        async def fake_compress(_session, _conversation_id, _messages):
            return {"user_goal": "分析销售", "business_metrics": ["销售额"]}

        summary_manager.compress = fake_compress
        try:
            with session_scope() as session:
                conversation = conversation_service.create(session, "u1")
                for i in range(12):
                    create_message(session, conversation.id, "USER", f"问题{i}")
                    create_message(session, conversation.id, "ASSISTANT", f"回答{i}")
                conversation_id = conversation.id
            with session_scope() as session:
                conversation = session.get(type(conversation), conversation_id)
                await context_manager.maybe_compress(session, conversation)
                self.assertTrue(conversation.rolling_summary["user_goal"])
                self.assertTrue(conversation.summary_until_msg_id)
                self.assertGreaterEqual(conversation.summary_version, 1)
        finally:
            summary_manager.compress = original_compress
            settings.context.compression_threshold = original

    async def test_build_includes_question_and_summary(self):
        """验证构建上下文时包含当前问题与历史摘要；前置条件为会话已设置 rolling_summary。"""
        with session_scope() as session:
            conversation = conversation_service.create(session, "u1")
            conversation.rolling_summary = {"user_goal": "分析销售"}
            conversation_id = conversation.id
        with session_scope() as session:
            conversation = session.get(type(conversation), conversation_id)
            messages = await context_manager.build(
                session, conversation, "本月销售额是多少？", []
            )
        contents = [str(message.content) for message in messages]
        self.assertTrue(any("本月销售额是多少" in text for text in contents))
        self.assertTrue(any("历史摘要" in text for text in contents))
