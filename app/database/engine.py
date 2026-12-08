"""数据库引擎、会话生命周期与首次启动建表。

空库首次启动时按 SQLAlchemy 模型建表并写入 schema 版本；已有库只校验版本，不自动改结构。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import Column, MetaData, String, Table, create_engine, event, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import settings
from app.database.models import Base

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None

# 仅当 app.database.models 的表结构变化时才递增。已有库不会自动迁移，
# 人工处理步骤见 docs/database-schema.md。
SCHEMA_VERSION = "2"
SCHEMA_VERSION_TABLE = "schema_version"


def utcnow() -> datetime:
    """返回不带时区的 UTC 时间；SQLite、MySQL、PostgreSQL 的 DATETIME 列都能直接写入。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _version_table() -> Table:
    """构造 schema_version 表定义，仅用于版本标记的读写。"""
    return Table(
        SCHEMA_VERSION_TABLE,
        MetaData(),
        Column("version", String(32), primary_key=True),
    )


def get_engine() -> Engine:
    """惰性创建全局引擎：开启连接预检，SQLite 允许跨线程使用同一连接。"""
    global _engine
    if _engine is None:
        # pool_pre_ping 避免使用长期闲置后已失效的连接。
        options: dict = {"pool_pre_ping": True, "future": True}
        if settings.database.driver == "sqlite":
            options["connect_args"] = {"check_same_thread": False}
        else:
            options["pool_size"] = settings.database.pool_size
            options["max_overflow"] = settings.database.max_overflow
        _engine = create_engine(settings.database.url, **options)

        if settings.database.driver == "sqlite":

            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(dbapi_connection, _connection_record):
                # SQLite 默认不启用外键约束，这里在每次建立连接时打开。
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """惰性创建会话工厂：关闭自动 flush，提交后保留对象属性以便继续读取。"""
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=get_engine(), autoflush=False, expire_on_commit=False
        )
    return _SessionLocal


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务上下文：正常退出提交，异常回滚，无论结果如何都关闭会话。"""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """空库建表一次；已有库只校验版本，绝不自动改结构。"""
    engine = get_engine()
    tables = set(inspect(engine).get_table_names())

    if not tables:
        # 空库：按模型一次性建表，并写入当前 schema 版本作为后续校验基准。
        Base.metadata.create_all(engine)
        version_table = _version_table()
        version_table.create(engine, checkfirst=True)
        with engine.begin() as connection:
            connection.execute(version_table.insert().values(version=SCHEMA_VERSION))
        return

    if SCHEMA_VERSION_TABLE not in tables:
        # 非空库缺少版本标记时无法判断是否可安全升级，直接失败并要求人工处理。
        raise RuntimeError(
            f"数据库已存在但没有 {SCHEMA_VERSION_TABLE}，无法自动升级；"
            "请按 docs/database-schema.md 人工处理"
        )

    version_table = _version_table()
    with engine.connect() as connection:
        applied = set(connection.execute(select(version_table.c.version)).scalars().all())
    if applied != {SCHEMA_VERSION}:
        # 版本不一致说明库结构与代码不匹配；自动改结构会造成不可控的 schema drift。
        raise RuntimeError(
            f"数据库版本 {sorted(applied)} 与代码版本 {SCHEMA_VERSION} 不一致；"
            "请按 docs/database-schema.md 人工处理"
        )


def reset_engine_for_tests() -> None:
    """仅供测试重置全局引擎与会话工厂，避免用例间共享连接状态。"""
    global _engine, _SessionLocal
    _engine = None
    _SessionLocal = None
