# -*- coding: utf-8 -*-
"""数据库引擎与会话（SQLAlchemy 2.x，SQLite）。

说明：
- 数据库文件固定为 data/xingban.db（规范 11 表）。
- check_same_thread=False：FastAPI 与后台线程共享连接所需。
- 原 server/db.py（原生 sqlite3）已备份为 server/db.py.bak，不再使用。
"""

import datetime
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "xingban.db")

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False},
    echo=False,
)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()


def get_db():
    """FastAPI 依赖：每次请求一个独立会话，请求结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """建表（只创建不存在的表），清理僵尸会话，随后写入种子数据。"""
    from database import models  # noqa: F401  确保所有模型已注册到 Base
    from database import seed     # noqa: F401

    Base.metadata.create_all(bind=engine)
    _migrate_schema()
    _cleanup_stale_sessions()
    seed.seed_all()


def _migrate_schema():
    """轻量迁移：为旧数据库补上 owner 字段（按账号隔离数据）。

    SQLite 的 create_all 不会给已存在的表加列，因此这里用 ALTER TABLE
    补齐；旧数据统一归属 demo 账号，保持原有演示数据可见。"""
    with engine.connect() as conn:
        for table in ("child_profile", "training_session"):
            cols = [row[1] for row in
                    conn.exec_driver_sql(f"PRAGMA table_info({table})")]
            if "owner" not in cols:
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN owner VARCHAR(64) "
                    f"DEFAULT 'demo'")
        conn.exec_driver_sql(
            "UPDATE child_profile SET owner='demo' WHERE owner IS NULL")
        conn.exec_driver_sql(
            "UPDATE training_session SET owner='demo' WHERE owner IS NULL")
        conn.commit()


def _cleanup_stale_sessions():
    """后端重启时，把遗留的 running/paused 会话标记为 aborted。

    这些"僵尸"会话是上次进程被直接关闭、或异常退出时留下的，
    若不清理，会导致报告页一直显示"训练中"、且统计口径混乱。"""
    db = SessionLocal()
    try:
        from database import models
        n = (db.query(models.TrainingSession)
             .filter(models.TrainingSession.status.in_(["running", "paused"]))
             .update({"status": "aborted",
                      "end_time": datetime.datetime.now()},
                     synchronize_session=False))
        db.commit()
        if n:
            print(f"[init] 已清理遗留会话 {n} 条（running/paused -> aborted）")
    finally:
        db.close()
