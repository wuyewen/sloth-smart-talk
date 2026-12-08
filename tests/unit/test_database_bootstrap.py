"""首次启动建表策略的测试。

覆盖：空库建表并写入版本、无版本标记拒绝启动、版本一致不改动、版本不一致拒绝启动。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sqlalchemy import inspect, text

from app.config.settings import settings
from app.database.engine import SCHEMA_VERSION, get_engine, init_db, reset_engine_for_tests
from app.database.models import Base


class DatabaseBootstrapTests(unittest.TestCase):
    """验证首次启动建表策略；前置条件为 setUp 提供的临时 SQLite 库与重置后的全局引擎。"""

    def setUp(self):
        # 用临时 SQLite 文件隔离每个测试，避免影响真实数据库。
        self._original_driver = settings.database.driver
        self._original_path = settings.database.path
        self.temp_dir = tempfile.TemporaryDirectory()
        settings.database.driver = "sqlite"
        settings.database.path = str(Path(self.temp_dir.name) / "bootstrap.db")
        # 重置全局引擎，确保按新的数据库路径重新创建连接。
        reset_engine_for_tests()

    def tearDown(self):
        # 还原全局配置并清理临时文件，避免测试间相互污染。
        settings.database.driver = self._original_driver
        settings.database.path = self._original_path
        reset_engine_for_tests()
        self.temp_dir.cleanup()

    def test_empty_database_is_created_and_versioned(self):
        """空库：建表并写入当前 schema 版本。"""
        init_db()

        engine = get_engine()
        table_names = set(inspect(engine).get_table_names())
        self.assertTrue(set(Base.metadata.tables).issubset(table_names))
        self.assertIn("schema_version", table_names)
        with engine.connect() as connection:
            versions = connection.execute(
                text("SELECT version FROM schema_version")
            ).scalars().all()
        self.assertEqual(versions, [SCHEMA_VERSION])

    def test_existing_unversioned_database_is_rejected(self):
        """已有库但没有版本标记：必须失败，不能靠猜测结构自动升级。"""
        engine = get_engine()
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE legacy (id INTEGER PRIMARY KEY)"))

        with self.assertRaisesRegex(RuntimeError, "schema_version"):
            init_db()

    def test_matching_existing_database_is_not_altered(self):
        """版本一致：原样通过，不补表、不改列。"""
        engine = get_engine()
        with engine.begin() as connection:
            # 只手工建立版本表，用来验证 init_db 不会顺带执行 create_all。
            connection.execute(
                text("CREATE TABLE schema_version (version VARCHAR(32) PRIMARY KEY)")
            )
            connection.execute(
                text("INSERT INTO schema_version (version) VALUES (:version)"),
                {"version": SCHEMA_VERSION},
            )

        init_db()

        self.assertEqual(inspect(engine).get_table_names(), ["schema_version"])

    def test_version_mismatch_is_rejected(self):
        """版本不一致：必须失败，提示人工按文档处理。"""
        init_db()
        engine = get_engine()
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE schema_version SET version = 'outdated_version'")
            )

        with self.assertRaisesRegex(RuntimeError, "outdated_version"):
            init_db()
