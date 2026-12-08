"""测试辅助：隔离的 SQLite 数据库与确定性加密密钥。"""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path

from app.config.settings import settings
from app.database.engine import init_db, reset_engine_for_tests

TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode()


class DatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    """为需要数据库的异步测试提供独立的临时 SQLite 库。"""

    def setUp(self):
        # 固定加密密钥，保证加密结果可重复断言。
        os.environ["SMART_TALK_ENCRYPTION_KEY"] = TEST_KEY
        # 每个测试使用独立临时库和独立引擎，避免相互污染。
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"
        self._original_driver = settings.database.driver
        self._original_path = settings.database.path
        settings.database.driver = "sqlite"
        settings.database.path = str(self.db_path)
        reset_engine_for_tests()
        # 首次启动逻辑会建表并写入 schema 版本。
        init_db()

    def tearDown(self):
        # 还原全局配置、重置引擎并清理临时库。
        settings.database.driver = self._original_driver
        settings.database.path = self._original_path
        reset_engine_for_tests()
        self.temp_dir.cleanup()
