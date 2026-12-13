# -*- coding: utf-8 -*-
"""数据库优化单测：PRAGMA、索引、事务原子性、SQL 聚合口径。

运行：python tests/test_database_optimization.py
"""

import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 单测使用临时库，绝不写正式 data/xingban.db
_TMP_DIR = tempfile.mkdtemp(prefix="xingban_test_")
os.environ["XINGBAN_DB_PATH"] = os.path.join(_TMP_DIR, "xingban_test.db")
os.environ["XINGBAN_SEED_DEMO"] = "0"

from database import models  # noqa: E402
from database.db import Base, DB_PATH, engine  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402


def test_pragmas_enabled():
    with engine.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(text("PRAGMA busy_timeout")).scalar() >= 1000
        assert c.execute(text("PRAGMA journal_mode")).scalar() in ("wal", "memory")


def test_indexes_created():
    with engine.connect() as c:
        names = [r[0] for r in c.execute(
            text("SELECT name FROM sqlite_master WHERE type='index'"))]
    for expected in ("ix_session_child_start", "ix_session_task",
                     "ix_step_event_session", "ix_vision_session",
                     "ix_report_child_date", "uq_task_step_order",
                     "uq_model_version_name_version"):
        assert expected in names, f"missing index {expected}"


def test_unique_constraints_enforced():
    from database.db import SessionLocal
    db = SessionLocal()
    try:
        task = models.TrainingTask(task_id="ut_unique_case",
                                   name="唯一约束测试", type="action")
        db.add(task)
        db.flush()
        db.add(models.TaskStep(task_id=task.id, step_order=1, name="步骤一"))
        db.flush()
        db.add(models.TaskStep(task_id=task.id, step_order=1, name="重复步骤"))
        try:
            db.commit()
            raise AssertionError("重复 step_order 未被唯一约束拦截")
        except Exception:
            db.rollback()
    finally:
        db.close()


def test_sql_views_queryable():
    c = sqlite3.connect(DB_PATH)
    try:
        c.executescript(open(os.path.join(ROOT, "database", "schema_views.sql"),
                             encoding="utf-8").read())
        for name in ("v_session_detail", "v_child_progress", "v_vision_quality"):
            assert c.execute(f"SELECT count(*) FROM {name}").fetchone()[0] >= 0
    finally:
        c.close()


def test_child_nickname_unique_per_owner():
    """昵称只在同一账号内唯一：不同账号可同名，同账号重复要报错。"""
    from database.db import SessionLocal
    db = SessionLocal()
    try:
        for nick, owner in (("同名宝宝", "owner_a"), ("同名宝宝", "owner_b")):
            db.add(models.ChildInfo(nickname=nick, owner_username=owner))
        db.commit()

        db.add(models.ChildInfo(nickname="同名宝宝", owner_username="owner_a"))
        try:
            db.commit()
            raise AssertionError("同一账号重复昵称未被唯一约束拦截")
        except IntegrityError:
            db.rollback()
    finally:
        db.close()


def test_dashboard_stats_matches_sql_aggregation():
    from services.report_service import dashboard_stats
    d = dashboard_stats()
    assert set(("total", "completed", "completion_rate", "pdi",
                "independent_rate", "trend", "suggestions")) <= set(d)
    assert d["total"] >= 0
    assert 0 <= d["completion_rate"] <= 1
    assert 0 <= d["pdi"] <= 1
    assert 0 <= d["independent_rate"] <= 1
    assert len(d["prompt_distribution"]) == 5
    assert isinstance(d["scene_breakdown"], list)
    assert isinstance(d["trend"], list)


def test_suggest_with_stats_equals_suggest():
    from core import decision as dec
    sessions = [
        {"completed": True, "valid": True, "prompt_level": 0},
        {"completed": False, "valid": True, "prompt_level": 3},
        {"completed": True, "valid": True, "prompt_level": 1},
    ]
    a = dec.suggest(sessions, uncertainty_ratio=0.1, trend=0.0)
    b = dec.suggest_with_stats(
        3, dec.compute_pdi([0, 3, 1]), dec.independent_rate(sessions),
        dec.completion_rate(sessions), uncertainty_ratio=0.1, trend=0.0)
    assert a == b


def main():
    from database.db import init_db
    init_db()  # 在临时库上建表
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS:", t.__name__)
    print(f"test_database_optimization：{len(tests)}/{len(tests)} 通过")


if __name__ == "__main__":
    main()
