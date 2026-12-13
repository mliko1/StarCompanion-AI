# -*- coding: utf-8 -*-
"""星伴AI 后端 FastAPI 应用（v2）：整合训练控制 / 摄像头 / 报告 / 前端。

相对旧版（server/main.py.bak）的变化：
- 新增训练控制（start/pause/resume/stop/status）、摄像头状态与画面流；
- 数据库从原生 sqlite3 3 张表，升级为 SQLAlchemy 11 张规范表；
- 监听 0.0.0.0 + CORS，支持手机/平板通过局域网访问。
"""

import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from api import auth as auth_api
from api.auth import token_of
from api import calibration as calibration_api
from api import device as device_api
from api import voice as voice_api
from api import camera as camera_api
from api import personalization as personalization_api
from api import reports as reports_api
from api import training as training_api
from database import crud
from database.db import init_db
from services import ownership

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIST = os.path.join(ROOT, "frontend", "dist")

app = FastAPI(title="星伴AI 训练管理后端", version="2.0.0")

# 允许本机与局域网内设备（手机/平板）访问；不能与 allow_credentials=True
# 同时使用 allow_origins=["*"]（浏览器会拒绝该组合，且等于对任意站点开放）。
# 本机脚本/自动化请求不带 Origin，CORSMiddleware 会直接放行，无需列入白名单。
ALLOWED_ORIGIN_REGEX = (
    r"^https?://(?:localhost|127\.0\.0\.1|\[::1\]"
    r"|(?:10|192\.168)\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|169\.254\.\d{1,3}\.\d{1,3})(?::\d{1,5})?/?$"
)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 登录前可访问的接口；其余 /api/* 一律要求有效令牌
PUBLIC_PATHS = {
    "/api/auth/login", "/api/auth/register", "/api/auth/me",
    "/api/health",
    "/docs", "/redoc", "/openapi.json",
}


@app.middleware("http")
async def no_cache_html(request: Request, call_next):
    """前端入口不缓存，避免升级后家长浏览器仍跑旧版页面。"""
    response = await call_next(request)
    if (request.url.path in ("/", "/index.html") or
            response.headers.get("content-type", "").startswith("text/html")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_PATHS:
        from services import auth_service
        if not auth_service.verify_token(token_of(request)):
            return JSONResponse(status_code=401, content={"detail": "请先登录"})
    return await call_next(request)


@app.on_event("startup")
def _startup():
    init_db()


# ---------- 基础接口 ----------
@app.get("/api/health")
def health():
    """启动器探活专用：只报告进程存活，不泄露任何训练/儿童信息。"""
    return {"ok": True}


@app.get("/api/status")
def system_status(request: Request):
    from services.training_service import training
    # 训练状态里含儿童档案、识别结果等敏感字段；越权统一 404 脱敏。
    try:
        ownership.ensure_session_owned(request, training.session_id)
    except HTTPException:
        # 训练引擎是全局单例：他人会话对当前账号不可见，只回报状态机状态，
        # 否则其他账号打开首页会整页加载失败（与 /api/training/status 一致）。
        return {"service": "星伴AI", "training": {"state": training.state}}
    return {"service": "星伴AI", "training": training.status()}


@app.get("/api/tasks")
def list_tasks():
    return {"tasks": [_task_to_dict(t) for t in crud.list_tasks()]}


@app.get("/api/scenes")
def list_scenes():
    return {"scenes": [_scene_to_dict(s) for s in crud.list_scenes()]}


def current_user(request: Request):
    """当前登录用户名；令牌由 auth_guard 校验过，这里只取归属。"""
    from services import auth_service
    session = auth_service.verify_token(token_of(request))
    return session["username"] if session else None


def visible_children(request: Request):
    """只看自己的档案；历史未归属数据（owner_username=NULL）对已登录账号可见，
    保证老库升级后原有记录不丢失；未登录返回空列表，绝不回退全量。"""
    from database import models
    from database.db import SessionLocal
    allowed = ownership.visible_child_ids(request)
    if not allowed:
        return []
    db = SessionLocal()
    try:
        q = (db.query(models.ChildInfo)
             .filter(models.ChildInfo.id.in_(allowed))
             .order_by(models.ChildInfo.id))
        return [_child_to_dict(c) for c in q.all()]
    finally:
        db.close()


@app.get("/api/children")
def list_children(request: Request):
    return {"children": visible_children(request)}


@app.get("/api/plan")
def get_plan(child_id: int | None = None, request: Request = None):
    """个性化训练方案推荐（基于该儿童历史完成情况）。

    child_id 缺省时只在当前账号可见儿童范围内统计，防止看到他人数据。
    """
    ownership.ensure_child_owned(request, child_id)
    from core.plan import build_plan
    if child_id is not None:
        return build_plan(child_id)
    return build_plan(
        None, allowed_child_ids=ownership.visible_child_ids(request))


# ---------- 注册子路由 ----------
app.include_router(auth_api.router)
app.include_router(training_api.router)
app.include_router(camera_api.router)
app.include_router(reports_api.router)
app.include_router(personalization_api.router)
app.include_router(calibration_api.router)
app.include_router(device_api.router)
app.include_router(voice_api.router)


# ---------- 序列化 ----------
def _task_to_dict(t):
    return {
        "id": t.id, "task_id": t.task_id, "name": t.name, "type": t.type,
        "params": t.params, "difficulty": t.difficulty, "category": t.category,
        "steps": t.steps,
    }


def _scene_to_dict(s):
    return {"id": s.id, "name": s.name, "description": s.description}


def _child_to_dict(c):
    return {"id": c.id, "nickname": c.nickname,
            "birth_year": c.birth_year, "gender": c.gender, "notes": c.notes}


class ChildRequest(BaseModel):
    nickname: str
    birth_year: int | None = None
    gender: str | None = None
    notes: str | None = None


def _clean_child_payload(req: ChildRequest):
    """统一校验儿童档案入参，返回 (规范化字段, 错误提示)。"""
    nickname = (req.nickname or "").strip()
    if not nickname:
        return None, "昵称不能为空"
    if len(nickname) > 64:
        return None, "昵称不能超过 64 个字符"
    if req.birth_year is not None and not (2000 <= req.birth_year <= 2030):
        return None, "出生年份需在 2000 到 2030 之间"
    return {"nickname": nickname, "birth_year": req.birth_year,
            "gender": (req.gender or "").strip() or None,
            "notes": req.notes}, None


@app.post("/api/children")
def create_child(req: ChildRequest, request: Request):
    from database import models
    from database.db import SessionLocal
    from sqlalchemy.exc import IntegrityError
    values, error = _clean_child_payload(req)
    if error:
        return {"ok": False, "msg": error}
    user = current_user(request)
    db = SessionLocal()
    try:
        c = models.ChildInfo(**values, owner_username=user)
        db.add(c)
        db.commit()
        db.refresh(c)
        return {"ok": True, "child": _child_to_dict(c)}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="该昵称已存在，请换一个昵称")
    finally:
        db.close()


@app.put("/api/children/{child_id}")
def update_child(child_id: int, req: ChildRequest, request: Request = None):
    from sqlalchemy.exc import IntegrityError
    ownership.ensure_child_owned(request, child_id)
    values, error = _clean_child_payload(req)
    if error:
        return {"ok": False, "msg": error}
    try:
        c = crud.update_child(child_id, values["nickname"], values["birth_year"],
                              values["gender"], values["notes"])
    except IntegrityError:
        raise HTTPException(status_code=400, detail="该昵称已存在，请换一个昵称")
    if not c:
        return {"ok": False, "msg": "档案不存在"}
    return {"ok": True, "child": _child_to_dict(c)}


@app.delete("/api/children/{child_id}")
def delete_child(child_id: int, request: Request = None):
    ownership.ensure_child_owned(request, child_id)
    ok = crud.delete_child(child_id)
    return {"ok": ok, "msg": "已删除" if ok else "删除失败：档案不存在或已有训练记录"}


# ---------- 前端挂载 ----------
# 前端构建产物（frontend/dist）随仓库提供，直接挂载
if os.path.isdir(FRONTEND_DIST):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
else:
    @app.get("/")
    def index():
        return ("<h2>前端未构建</h2><p>请进入 frontend 目录执行 "
                "<code>npm install &amp;&amp; npm run build</code></p>")
