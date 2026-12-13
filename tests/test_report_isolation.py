# -*- coding: utf-8 -*-
"""报告/统计的跨账号隔离自检（服务层，不依赖摄像头与网络）。

覆盖：
- 未登录 / 无 token 时可见儿童集合为空（不回退全量）；
- child_id 缺省时 dashboard / history / plan 只统计「本人 + 历史 NULL」儿童。

运行：python tests/test_report_isolation.py
"""

import datetime
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP_DIR = tempfile.mkdtemp(prefix="xingban_report_iso_")
os.environ["XINGBAN_DB_PATH"] = os.path.join(_TMP_DIR, "xingban_report_iso.db")
os.environ["XINGBAN_SEED_DEMO"] = "0"

from starlette.requests import Request  # noqa: E402

from core.plan import build_plan  # noqa: E402
from database import models  # noqa: E402
from database.db import SessionLocal, init_db  # noqa: E402
from services import auth_service, ownership  # noqa: E402
from services.professional_report import list_saved  # noqa: E402
from services.report_service import dashboard_stats  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS" if ok else "FAIL"), name, detail)


def _request(token=None):
    headers = []
    if token:
        headers.append((b"cookie", ("xb_token=" + token).encode()))
    return Request({
        "type": "http", "method": "GET", "path": "/", "headers": headers,
        "query_string": b"", "scheme": "http", "root_path": "",
        "server": ("testserver", 80), "client": ("127.0.0.1", 12345),
    })


def _add_session(db, code, child_id, task_id, day_offset):
    s = models.TrainingSession(
        session_code=code, child_id=child_id, task_id=task_id,
        status="done", completed=True, prompt_level=0, valid=True,
        start_time=datetime.datetime.now() + datetime.timedelta(days=day_offset),
    )
    db.add(s)
    db.flush()
    return s


def main():
    init_db()
    auth_service.register("alice", "123456")
    auth_service.register("bob", "123456")

    db = SessionLocal()
    try:
        tasks = (db.query(models.TrainingTask)
                 .filter_by(type="action").order_by(models.TrainingTask.id)
                 .limit(3).all())
        alice_kid = models.ChildInfo(nickname="alice_kid", owner_username="alice")
        bob_kid = models.ChildInfo(nickname="bob_kid", owner_username="bob")
        hist_kid = models.ChildInfo(nickname="hist_kid", owner_username=None)
        db.add_all([alice_kid, bob_kid, hist_kid])
        db.flush()

        sa = _add_session(db, "s_alice", alice_kid.id, tasks[0].id, 0)
        sb = _add_session(db, "s_bob", bob_kid.id, tasks[1].id, 1)
        sh = _add_session(db, "s_hist", hist_kid.id, tasks[2].id, 2)
        for s, t in ((sa, tasks[0]), (sb, tasks[1]), (sh, tasks[2])):
            db.add(models.TrainingReport(
                session_id=s.id, child_id=s.child_id, session_code=s.session_code,
                task_name=t.name, report_date="2026-12-13",
                payload={"summary": {}, "meta": {}}))
        db.commit()
        alice_id, bob_id, hist_id = alice_kid.id, bob_kid.id, hist_kid.id
        alice_task_id = tasks[0].task_id
    finally:
        db.close()

    token_a = auth_service.create_session("alice")
    token_b = auth_service.create_session("bob")
    req_a, req_b, req_anon = _request(token_a), _request(token_b), _request()

    allowed_a = ownership.visible_child_ids(req_a)
    allowed_b = ownership.visible_child_ids(req_b)
    check("账号A可见集合=本人+历史NULL",
          allowed_a == {alice_id, hist_id}, str(allowed_a))
    check("账号B可见集合=本人+历史NULL",
          allowed_b == {bob_id, hist_id}, str(allowed_b))
    check("未登录可见集合为空", ownership.visible_child_ids(req_anon) == set(),
          str(ownership.visible_child_ids(req_anon)))

    db_b = dashboard_stats(None, allowed_child_ids=allowed_b)
    check("B仪表盘只聚合可见儿童（2 条）", db_b["total"] == 2, str(db_b["total"]))
    check("B仪表盘不含A的会话",
          db_b["total"] == 2 and db_b["completed"] == 2,
          f"total={db_b['total']} completed={db_b['completed']}")
    check("B历史报告不含A的报告",
          {r["child_id"] for r in list_saved(None, allowed_child_ids=allowed_b)}
          == {bob_id, hist_id},
          str([r["child_id"] for r in list_saved(None, allowed_child_ids=allowed_b)]))

    check("未登录仪表盘为空",
          dashboard_stats(None, allowed_child_ids=set())["total"] == 0)
    check("未登录历史报告为空", list_saved(None, allowed_child_ids=set()) == [])

    plan_b = build_plan(None, allowed_child_ids=allowed_b)
    leaked = [p for p in plan_b["plan"] if p["task_id"] == alice_task_id
              and p.get("tries", 0) > 0]
    check("B推荐方案未吃到A的练习记录", not leaked, str(leaked))

    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项：", "，".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
