# -*- coding: utf-8 -*-
"""数据库引擎与会话（SQLAlchemy 2.x，SQLite）。

说明：
- 数据库文件固定为 data/xingban.db（规范 14 表，含账号表）。
- check_same_thread=False：FastAPI 与后台线程共享连接所需。
- 原 server/db.py（原生 sqlite3）已备份为 server/db.py.bak，不再使用。
"""

import datetime
import os
import sqlite3

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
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
            _add_column(conn, "ALTER TABLE child_profile "
                              "ADD COLUMN owner_username VARCHAR(64)")
        sess_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(training_session)"))}
        if "video_path" not in sess_cols:
            _add_column(conn, "ALTER TABLE training_session "
                              "ADD COLUMN video_path VARCHAR(255)")
        for ddl in INDEX_DDL:
            conn.execute(text(ddl))


def _add_column(conn, ddl):
    """并发启动时另一个进程可能已经加过该列，忽略重复列错误。"""
    try:
        conn.execute(text(ddl))
    except OperationalError as e:
        if "duplicate column name" not in str(e).lower():
            raise


def _ensure_child_nickname_per_owner():
    """旧库的 child_profile.nickname 是「全库唯一」，多账号会互相冲突。

    SQLite 的行内 UNIQUE 约束会生成无法删除的自动索引，只能重建表：
    先把数据复制到新表，再用 (owner_username, nickname) 唯一索引替换，
    这样两个家庭可以各自拥有同名昵称的儿童档案。
    """
    with engine.connect() as conn:
        global_unique = False
        for row in conn.exec_driver_sql("PRAGMA index_list(child_profile)"):
            name, unique = row[1], row[2]
            if not unique:
                continue
            cols = [r[2] for r in conn.exec_driver_sql(
                f"PRAGMA index_info('{name}')")]
            if cols == ["nickname"]:
                global_unique = True
                break
    if not global_unique:
        return

    raw = sqlite3.connect(DB_PATH)
    try:
        raw.execute("PRAGMA busy_timeout=5000")
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute("PRAGMA legacy_alter_table=ON")
        raw.executescript(
            "BEGIN IMMEDIATE;"
            "CREATE TABLE child_profile_new ("
            "  id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,"
            "  owner_username VARCHAR(64),"
            "  nickname VARCHAR(64) NOT NULL,"
            "  birth_year INTEGER,"
            "  gender VARCHAR(8),"
            "  notes TEXT,"
            "  created_at DATETIME"
            ");"
            "INSERT INTO child_profile_new "
            "  (id, owner_username, nickname, birth_year, gender, notes, created_at) "
            "  SELECT id, owner_username, nickname, birth_year, gender, notes, created_at "
            "  FROM child_profile;"
            "DROP TABLE child_profile;"
            "ALTER TABLE child_profile_new RENAME TO child_profile;"
            "CREATE INDEX IF NOT EXISTS ix_child_owner "
            "  ON child_profile(owner_username);"
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_child_owner_nickname "
            "  ON child_profile(owner_username, nickname);"
            "COMMIT;"
        )
        print("[migrate] child_profile.nickname 唯一范围已改为按账号")
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def _claim_legacy_children():
    """把历史未归属儿童（owner_username=NULL）绑定到具体账号。

    旧库在没有账号体系时创建的儿童档案 owner_username 为 NULL，而可见性
    规则是「NULL 对所有登录账号可见」，导致不同账号登录后看到同一批训练
    记录与报告。启动时做一次性迁移：
    1. 优先绑定到与昵称同名的账号（如儿童 lulu -> 账号 lulu）；
    2. 找不到同名账号时绑定到最早注册的账号；
    3. 还没有任何账号时保持 NULL，可重复执行，已归属档案不受影响。
    """
    from sqlalchemy.exc import IntegrityError

    from database import models
    db = SessionLocal()
    try:
        orphans = (db.query(models.ChildInfo)
                   .filter(models.ChildInfo.owner_username.is_(None))
                   .all())
        if not orphans:
            return 0
        users = (db.query(models.AppUser)
                 .order_by(models.AppUser.created_at, models.AppUser.id)
                 .all())
        if not users:
            return 0
        by_name = {u.username.lower(): u.username for u in users}
        fallback = users[0].username
        claimed = 0
        for child in orphans:
            owner = by_name.get((child.nickname or "").lower(), fallback)
            try:
                child.owner_username = owner
                db.commit()
                claimed += 1
            except IntegrityError:
                # 目标账号已有同名儿童：保持未归属，避免破坏唯一约束
                db.rollback()
                print(f"[migrate] 儿童 {child.nickname!r} 无法归属到 {owner}"
                      "（该账号已有同名档案）")
        if claimed:
            print(f"[migrate] 已将 {claimed} 个历史儿童档案归属到对应账号")
        return claimed
    finally:
        db.close()


def get_db():
    """FastAPI 依赖：每次请求一个独立会话，请求结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """建表（只创建不存在的表），迁移旧库，清理僵尸会话，随后写入种子数据。"""
    from database import models  # noqa: F401  确保所有模型已注册到 Base
    from database import seed     # noqa: F401

    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    try:
        Base.metadata.create_all(bind=engine)
    except OperationalError as e:
        # 两个进程同时首次启动时，另一个进程可能刚好建完同名的表
        if "already exists" not in str(e).lower():
            raise
    _ensure_indexes()
    _ensure_child_nickname_per_owner()
    _claim_legacy_children()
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
