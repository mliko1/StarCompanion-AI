# -*- coding: utf-8 -*-
"""报告 / 统计 / 人工确认接口。"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from api.auth import token_of
from database import crud
from database.db import SessionLocal as report_session_local
from services import ownership, report_service

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _visible_child_ids(request: Request):
    """当前账号可见的儿童 id；历史未归属档案同样可见。"""
    from services import auth_service
    from database import models
    session = auth_service.verify_token(token_of(request))
    user = session["username"] if session else None
    if not user:
        # 本路由组已由 auth_guard 鉴权；拿不到账号时一律按空集合处理。
        return []
    db = report_session_local()
    try:
        q = (db.query(models.ChildInfo.id)
             .filter((models.ChildInfo.owner_username == user) |
                     (models.ChildInfo.owner_username.is_(None))))
        return [r[0] for r in q.all()]
    finally:
        db.close()


def _check_child(request: Request, child_id):
    if child_id is not None and child_id not in _visible_child_ids(request):
        raise HTTPException(status_code=404, detail="无权访问该儿童档案")


def _check_session(request: Request, session_id):
    """按训练会话归属校验，避免越权读取他人孩子的记录。"""
    from database import models
    db = report_session_local()
    try:
        s = db.get(models.TrainingSession, session_id)
        if not s:
            raise HTTPException(status_code=404, detail="训练记录不存在")
        _check_child(request, s.child_id)
    finally:
        db.close()


@router.get("/video/{session_id}")
def session_video(request: Request, session_id: int):
    """回放训练片段（按会话归属校验，防止越权查看他人孩子）。"""
    import os
    from database import models
    from database.db import ROOT
    _check_session(request, session_id)
    db = report_session_local()
    try:
        s = db.get(models.TrainingSession, session_id)
        path = s.video_path if s else None
    finally:
        db.close()
    if not path:
        raise HTTPException(status_code=404, detail="该训练没有保存视频")
    full = os.path.realpath(path if os.path.isabs(path)
                            else os.path.join(ROOT, path))
    root = os.path.realpath(ROOT)
    try:
        inside = os.path.commonpath([root, full]) == root
    except ValueError:  # 不同盘符
        inside = False
    if not inside or not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="视频文件不存在或路径非法")
    if os.path.getsize(full) < 1024:
        raise HTTPException(status_code=410, detail="视频文件损坏或过小，无法回放")
    return FileResponse(full, media_type="video/mp4",
                        filename=os.path.basename(full),
                        content_disposition_type="inline")


@router.get("/dashboard")
def dashboard(request: Request, child_id: int | None = None):
    _check_child(request, child_id)
    return report_service.dashboard_stats(
        child_id, allowed_child_ids=_visible_child_ids(request))


@router.get("/sessions")
def sessions(request: Request, limit: int = 20):
    return {"sessions": report_service.list_sessions_detailed(
        limit, allowed_child_ids=_visible_child_ids(request))}


@router.get("/session/{session_id}")
def session_report(request: Request, session_id: int):
    _check_session(request, session_id)
    return report_service.session_report(session_id)


@router.get("/professional/{session_id}")
def professional_report(request: Request, session_id: int):
    """训练结束后的个体化专业报告（给家长查看）。"""
    _check_session(request, session_id)
    from services.professional_report import build_professional_report
    return build_professional_report(session_id)


@router.get("/history")
def report_history(request: Request, child_id: int | None = None,
                   date_from: str | None = None, date_to: str | None = None,
                   limit: int = 100):
    """历史训练报告列表（可按儿童与日期范围筛选）。"""
    _check_child(request, child_id)
    from services.professional_report import list_saved
    return {"reports": list_saved(child_id, date_from, date_to, limit,
                                  allowed_child_ids=_visible_child_ids(request))}


@router.get("/saved/{report_id}")
def saved_report(report_id: int, request: Request = None):
    """读取已保存的报告快照（训练当场生成的原文）。"""
    ownership.ensure_report_owned(request, report_id)
    from services.professional_report import get_saved
    r = get_saved(report_id)
    if not r:
        raise HTTPException(status_code=404, detail="报告不存在")
    return r


@router.get("/latest_session")
def latest_session(child_id: int | None = None, request: Request = None):
    """最近一次训练记录 id（用于事后查看专业报告）。"""
    ownership.ensure_child_owned(request, child_id)
    from database.db import SessionLocal
    from database import models
    db = SessionLocal()
    try:
        q = db.query(models.TrainingSession)
        if child_id is not None:
            q = q.filter(models.TrainingSession.child_id == child_id)
        else:
            q = q.filter(models.TrainingSession.child_id.in_(
                _visible_child_ids(request)))
        s = q.order_by(models.TrainingSession.start_time.desc()).first()
        return {"session_id": s.id if s else None}
    finally:
        db.close()


@router.get("/vision")
def vision(request: Request, limit: int = 100, pending_only: bool = False):
    """视觉识别记录（按归属过滤，防止越权查看他人孩子的识别结果与视频）。"""
    allowed = set(_visible_child_ids(request))
    sid_child = ownership.session_child_map()
    records = [r for r in report_service.list_vision_detailed(limit, pending_only)
               if sid_child.get(r.get("session_id")) in allowed]
    return {"records": records}


class ReviewRequest(BaseModel):
    vision_record_id: int
    reviewer: str = "家长"
    is_correct: bool
    corrected_result: dict | None = None
    note: str | None = None


def _apply_review_to_profile(vision_record_id, req, db=None):  # noqa: C901
    """人工复核回流个体化档案：只首次复核生效，避免重复提交反复改阈值。

    传 db 时复用外层事务（不自行关闭）；独立调用时自建会话。
    """
    from database import models
    from core.personalization import (PersonalProfile, PROFILE_PARAMS,
                                      effective_params)

    own = db is None
    db = db or report_session_local()
    try:
        if (db.query(models.ManualReview)
                .filter_by(vision_record_id=vision_record_id).count() != 1):
            return None
        vr = db.get(models.VisionRecord, vision_record_id)
        if not vr or not vr.session_id:
            return None
        s = db.get(models.TrainingSession, vr.session_id)
        if not s or not s.child_id or not s.task_id:
            return None
        child_id, task_id = s.child_id, s.task_id
    finally:
        if own:
            db.close()

    profile = PersonalProfile(child_id, task_id)
    for row in crud.list_personal_profiles(child_id=child_id, task_id=task_id):
        profile.set_slot(row.param_key, row.samples, row.reviews)
    corrected = req.corrected_result or {}
    text = " ".join(str(v) for v in corrected.values() if v is not None)

    # 明确给出惯用手（或纠正文本里写了左/右手）时，作为已审核样本记录
    hand = corrected.get("preferred_hand")
    if hand not in PROFILE_PARAMS["preferred_hand"]["values"]:
        hand = None
        if "左手" in text or "_left" in text:
            hand = "left"
        elif "右手" in text or "_right" in text:
            hand = "right"
    if hand:
        profile.record("preferred_hand", hand, reviewed=True, correct=True)

    # 幅度容差：识别正确记录 1.0；识别有误则适度放宽（下限 0.4），
    # 让"孩子动作幅度小导致漏判"在后续训练中逐步得到适配。
    current = effective_params(profile).get("amplitude_scale", 1.0)
    sample = 1.0 if req.is_correct else round(max(0.4, min(1.0, current * 0.85)), 3)
    profile.record("amplitude_scale", sample,
                   reviewed=True, correct=bool(req.is_correct))
    crud.sync_personal_profile_from_logic(profile, db=db)
    return sample


@router.post("/review")
def review(req: ReviewRequest, request: Request = None):
    """单次事务写入：复核记录 + 个体化回流 + 不确定会话确认。

    原来三段各自开会话提交，中途失败会留下"复核已记、状态没改"的不一致快照；
    现在统一在一个 Session 里，任一步失败整体回滚。
    """
    ownership.ensure_vision_owned(request, req.vision_record_id)
    if not req.is_correct and not req.corrected_result:
        raise HTTPException(status_code=400, detail="标记识别有误时必须填写正确结果")
    from database import models
    from services.professional_report import regenerate_saved

    db = report_session_local()
    try:
        r = crud.add_manual_review(
            req.vision_record_id, req.reviewer, req.is_correct,
            req.corrected_result, req.note, db=db)
        # 回流失败必须随整个事务回滚，不能吞掉异常后照常提交。
        _apply_review_to_profile(req.vision_record_id, req, db=db)

        vr = db.get(models.VisionRecord, req.vision_record_id)
        if vr and vr.session_id:
            s = db.get(models.TrainingSession, vr.session_id)
            if s and s.status == "uncertain":
                raw = dict(vr.raw_result) if isinstance(vr.raw_result, dict) else {}
                # AI 原始结论保持不确定态（未完成）；人工确认不覆盖原始结果。
                raw["completed"] = False
                vr.raw_result = raw
                if req.is_correct:
                    # 确认 AI 结论正确：保持原结论（未完成），不翻转为完成。
                    s.completed = False
                else:
                    # 判定 AI 有误：corrected_result.completed 才是真实结论；
                    # 纠正里没写时按"否定未完成"推断为完成。
                    s.completed = bool((req.corrected_result or {}).get(
                        "completed", True))
                s.status = "confirmed"
                # 同一事务内重生成快照，避免报告仍显示纠正前的旧结论。
                regenerate_saved(vr.session_id, db=db)
        db.commit()
        return {"ok": True, "id": r.id}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
