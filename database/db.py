# -*- coding: utf-8 -*-
"""数据库引擎与会话（SQLAlchemy 2.x，SQLite）。

说明：
- 数据库文件固定为 data/xingban.db（规范 14 表，含账号表）。
- check_same_thread=False：FastAPI 与后台线程共享连接所需。
- 原 server/db.py（原生 sqlite3）已备份为 server/db.py.bak，不再使用。
"""

import datetime
import os

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve_db_path():
    """测试可设 XINGBAN_DB_PATH 指向临时库；正式运行固定 data/xingban.db。

    这样演示流程/单元测试不会把假数据写进家长的正式库。
    """
    custom = os.environ.get("XINGBAN_DB_PATH")
    if custom:
        return os.path.abspath(custom)
    return os.path.join(ROOT, "data", "xingban.db")


DB_PATH = _resolve_db_path()

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False},
    echo=False,
)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    """每条连接都启用外键；WAL 提升并发读写，busy_timeout 避免瞬时锁冲突。

    SQLAlchemy 默认不打开 SQLite 外键，模型里的 ForeignKey 只是元数据，
    必须在此显式开启；否则删除父表会留下孤儿记录。
    """
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


# 已有数据库不会因 create_all 自动补索引；启动时用 IF NOT EXISTS 迁移补齐。
# 这里同时覆盖唯一约束对应的唯一索引，保证旧库也具备防重复能力。
INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS ix_session_child_start "
    "ON training_session(child_id, start_time)",
    "CREATE INDEX IF NOT EXISTS ix_session_task ON training_session(task_id)",
    "CREATE INDEX IF NOT EXISTS ix_session_start ON training_session(start_time)",
    "CREATE INDEX IF NOT EXISTS ix_session_status ON training_session(status)",
    "CREATE INDEX IF NOT EXISTS ix_step_event_session ON step_event(session_id)",
    "CREATE INDEX IF NOT EXISTS ix_prompt_record_session ON prompt_record(session_id)",
    "CREATE INDEX IF NOT EXISTS ix_vision_session ON vision_result(session_id)",
    "CREATE INDEX IF NOT EXISTS ix_vision_uncertain ON vision_result(uncertainty)",
    "CREATE INDEX IF NOT EXISTS ix_review_vision ON manual_review(vision_record_id)",
    "CREATE INDEX IF NOT EXISTS ix_analysis_session ON analysis_result(session_id)",
    "CREATE INDEX IF NOT EXISTS ix_task_step_task ON task_step(task_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_task_step_order "
    "ON task_step(task_id, step_order)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_model_version_name_version "
    "ON model_version(name, version)",
    "CREATE INDEX IF NOT EXISTS ix_profile_child_task "
    "ON personal_profile(child_id, task_id)",
    "CREATE INDEX IF NOT EXISTS ix_report_child_date "
    "ON training_report(child_id, report_date)",
    "CREATE INDEX IF NOT EXISTS ix_report_date ON training_report(report_date)",
    "CREATE INDEX IF NOT EXISTS ix_child_owner ON child_profile(owner_username)",
)


def _ensure_indexes():
    """幂等迁移：为旧库补列/索引/唯一索引，新库同样安全。"""
    with engine.begin() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(child_profile)"))}
        if "owner_username" not in cols:
            conn.execute(text("ALTER TABLE child_profile "
                              "ADD COLUMN owner_username VARCHAR(64)"))
        sess_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(training_session)"))}
        if "video_path" not in sess_cols:
            conn.execute(text("ALTER TABLE training_session "
                              "ADD COLUMN video_path VARCHAR(255)"))
        for ddl in INDEX_DDL:
            conn.execute(text(ddl))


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
    _ensure_indexes()
    # 演示库/显式开启时才写演示儿童与 demo 账号；正式库默认不写演示儿童。
    include_demo = os.environ.get("XINGBAN_SEED_DEMO") == "1" or \
        os.path.basename(DB_PATH) in ("xingban_demo.db", "xingban_test.db")
    seed.seed_all(include_demo=include_demo)
    if not include_demo:
        # README 与登录页承诺 demo/123456：正式库仅在账号表为空时补种，
        # seed_users 内部有空表检查，不会覆盖用户已注册的账号。
        seed.seed_users()
    _cleanup_stale_sessions()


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
