# -*- coding: utf-8 -*-
"""数据隔离的归属校验（水平越权 / IDOR 防护）。

归属根节点是 child_profile.owner_username，其余业务资源沿链回溯：
- 儿童档案（child_profile）        -> 直接 owner_username
- 训练会话（training_session）     -> child_id -> child_profile.owner_username
- 训练报告（training_report）      -> child_id -> child_profile.owner_username
- 视觉记录（vision_result）        -> session_id -> child_id -> owner_username

历史未归属数据（owner_username=NULL）对所有登录用户可见，保证老库升级后
原有记录不丢失；「资源不存在」与「不属于当前账号」统一返回 404，
避免通过 403 差异探测其他账号的资源是否存在。
"""

from fastapi import HTTPException, Request

from database import models
from database.db import SessionLocal


def current_username(request: Request) -> str | None:
    """当前登录用户名；令牌已由全局鉴权中间件校验，此处只取归属。"""
    from api.auth import token_of
    from services import auth_service
    if request is None:
        return None
    session = auth_service.verify_token(token_of(request))
    return session["username"] if session else None


def visible_child_ids(request: Request) -> set[int]:
    """当前账号可见的儿童 id 集合：自己名下 + 历史未归属（owner 为 NULL）。

    未登录 / 无法识别账号时返回空集合，绝不回退为「全部儿童」。
    报告、统计、方案等所有「child_id 缺省」场景都必须用它限定范围。
    """
    if request is None:
        return set()
    user = current_username(request)
    if not user:
        return set()
    db = SessionLocal()
    try:
        rows = (db.query(models.ChildInfo.id)
                .filter((models.ChildInfo.owner_username == user) |
                        (models.ChildInfo.owner_username.is_(None)))
                .all())
        return {r[0] for r in rows}
    finally:
        db.close()


def child_owner(child_id):
    """返回 (档案是否存在, 归属账号)。owner_username 为 None 表示历史未归属数据。"""
    if child_id is None:
        return False, None
    db = SessionLocal()
    try:
        c = db.get(models.ChildInfo, child_id)
        return (True, c.owner_username) if c else (False, None)
    finally:
        db.close()


def ensure_child_owned(request: Request, child_id):
    """校验当前用户对该儿童档案的归属；越权统一 404。"""
    if child_id is None:
        return
    exists, owner = child_owner(child_id)
    if not exists:
        raise HTTPException(status_code=404, detail="儿童档案不存在")
    if owner is not None and owner != current_username(request):
        raise HTTPException(status_code=404, detail="无权访问该儿童档案")


def ensure_session_owned(request: Request, session_id):
    """按训练会话归属校验，防止越权读取他人孩子的记录。"""
    if session_id is None:
        return
    db = SessionLocal()
    try:
        s = db.get(models.TrainingSession, session_id)
        if not s:
            raise HTTPException(status_code=404, detail="训练记录不存在")
        child_id = s.child_id
    finally:
        db.close()
    ensure_child_owned(request, child_id)


def ensure_report_owned(request: Request, report_id):
    """按训练报告归属校验，防止越权读取他人孩子的报告快照。"""
    if report_id is None:
        return
    db = SessionLocal()
    try:
        r = db.get(models.TrainingReport, report_id)
        if not r:
            raise HTTPException(status_code=404, detail="报告不存在")
        child_id = r.child_id
    finally:
        db.close()
    ensure_child_owned(request, child_id)


def ensure_vision_owned(request: Request, vision_record_id):
    """按视觉记录归属校验，防止越权复核/读取他人孩子的识别结果。"""
    if vision_record_id is None:
        return
    db = SessionLocal()
    try:
        v = db.get(models.VisionRecord, vision_record_id)
        if not v:
            raise HTTPException(status_code=404, detail="识别记录不存在")
        session_id = v.session_id
    finally:
        db.close()
    ensure_session_owned(request, session_id)


def session_child_map():
    """训练会话 -> 儿童 id 映射，用于批量过滤视觉记录。"""
    db = SessionLocal()
    try:
        return {s.id: s.child_id for s in db.query(models.TrainingSession).all()}
    finally:
        db.close()
