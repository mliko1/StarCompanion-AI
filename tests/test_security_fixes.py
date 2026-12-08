# -*- coding: utf-8 -*-
"""安全修复最小回归单测（临时库，不写正式数据）。

运行：python tests/test_security_fixes.py
"""

import asyncio
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="xingban_security_")
os.environ["XINGBAN_DB_PATH"] = os.path.join(_TMP, "xingban_test.db")
os.environ["XINGBAN_SEED_DEMO"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from database import crud  # noqa: E402
from database.db import SessionLocal, init_db  # noqa: E402
from services import auth_service, report_service  # noqa: E402
from services.professional_report import generate_and_save, get_saved  # noqa: E402
from server.main import app  # noqa: E402


class LocalClientScope:
    """TestClient 默认 client host=testclient，这里模拟本机桌面原生请求。"""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope, client=("127.0.0.1", 54321))
        await self.inner(scope, receive, send)


app.add_middleware(LocalClientScope)
init_db()
client = TestClient(app)

results = []


def check(name, ok):
    results.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name)


def login(name):
    auth_service.register(name, "123456")
    c = TestClient(app)
    assert c.post("/api/auth/login",
                  json={"username": name, "password": "123456"}).status_code == 200
    return c


def uncertain_session(child_id, code):
    s = crud.create_session(code, child_id, None, None)
    db = SessionLocal()
    try:
        row = db.get(type(s), s.id)
        row.status = "uncertain"
        row.completed = False
        db.commit()
    finally:
        db.close()
    v = crud.add_vision_record(
        s.id, raw_result={"completed": False, "status": "uncertain"},
        confidence=0.5, uncertainty=True)
    return s, v


def test_cors_and_desktop_token():
    r = client.get("/api/health", headers={"Origin": "http://localhost:8080"})
    check("CORS 本机来源放行且带凭据",
          r.status_code == 200
          and r.headers.get("access-control-allow-origin") == "http://localhost:8080"
          and r.headers.get("access-control-allow-credentials") == "true")
    r = client.get("/api/health", headers={"Origin": "https://evil.example"})
    check("CORS 外站来源拒绝", r.headers.get("access-control-allow-origin") is None)
    check("无 Origin 的桌面原生请求可用", client.get("/api/health").status_code == 200)
    check("health 为公开探活接口", client.get("/api/health").json() == {"ok": True})
    check("status 需登录", client.get("/api/status").status_code == 401)
    check("desktop-token 缺证明头被拒",
          client.post("/api/auth/desktop-token", json={}).status_code == 403)
    check("desktop-token 非本地 Origin 被拒",
          client.post("/api/auth/desktop-token", json={}, headers={
              "X-Desktop-Client": "1", "Origin": "https://evil.example"}).status_code == 403)
    r = client.post("/api/auth/desktop-token", json={}, headers={
        "X-Desktop-Client": "1", "Origin": "http://127.0.0.1:8080"})
    check("desktop-token 桌面证明头通过", r.status_code == 200 and r.json().get("token"))
    check("空库补种 demo 账号", auth_service.authenticate("demo", "123456") is not None)


def test_isolation_review_and_stats():
    a, b = login("sec_a"), login("sec_b")
    child = a.post("/api/children", json={"nickname": "安全用例儿童"}).json()["child"]["id"]
    s1, v1 = uncertain_session(child, "sec_case_1")
    report_id = generate_and_save(s1.id)

    from services.training_service import training
    training.session_id = s1.id
    try:
        check("越权 status 只返回 state",
              set(b.get("/api/training/status").json()) == {"state"})
        check("越权 pause 被拒", b.post("/api/training/pause").status_code == 404)
    finally:
        training.session_id = None

    check("B 仪表盘看不到 A",
          b.get("/api/reports/dashboard").json()["total"] == 0)
    check("B 历史报告为空",
          b.get("/api/reports/history").json()["reports"] == [])
    check("B 最新会话为空",
          b.get("/api/reports/latest_session").json()["session_id"] is None)

    check("不确定态 uncertainty_count 兜底生效",
          a.get("/api/reports/dashboard").json()["uncertainty_ratio"] > 0)

    r = a.post("/api/reports/review", json={
        "vision_record_id": v1.id, "is_correct": True, "reviewer": "家长"})
    db = SessionLocal()
    try:
        s = db.get(type(s1), s1.id)
        v = db.get(type(v1), v1.id)
        check("确认正确保持原结论", r.status_code == 200
              and s.completed is False and s.status == "confirmed"
              and v.raw_result["completed"] is False)
    finally:
        db.close()
    payload = get_saved(report_id)
    check("确认后报告快照刷新", payload["summary"]["completed"] is False)

    s2, v2 = uncertain_session(child, "sec_case_2")
    report_id2 = generate_and_save(s2.id)
    r = a.post("/api/reports/review", json={
        "vision_record_id": v2.id, "is_correct": False,
        "corrected_result": {"completed": True, "action_id": "wave"},
        "reviewer": "家长"})
    db = SessionLocal()
    try:
        s = db.get(type(s2), s2.id)
        v = db.get(type(v2), v2.id)
        check("纠正后按 corrected_result 写真实完成标记", r.status_code == 200
              and s.completed is True and s.status == "confirmed"
              and v.raw_result["completed"] is False)
    finally:
        db.close()
    check("纠正后快照结论同步", get_saved(report_id2)["summary"]["completed"] is True)

    check("视频路径越界被拒",
          a.get(f"/api/reports/video/{s2.id}").status_code in (404, 410))
    check("PDI 解读阈值与专业报告一致",
          "轻度依赖" in report_service._interpret(1, 0.8, 0.4, 0.8, 0)
          and "中等" in report_service._interpret(1, 0.8, 0.6, 0.8, 0))


async def _collect(iterator):
    return [chunk async for chunk in iterator]


def test_mjpeg_stops_when_camera_off():
    from api.camera import stream
    from services.camera_service import camera
    camera.running = False
    chunks = asyncio.run(_collect(stream().body_iterator))
    check("摄像头停止后 MJPEG 生成器退出", chunks == [])


def main():
    test_cors_and_desktop_token()
    test_isolation_review_and_stats()
    test_mjpeg_stops_when_camera_off()
    failed = [n for n, ok in results if not ok]
    print(f"test_security_fixes：{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项：", "，".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
