# -*- coding: utf-8 -*-
"""报告统计服务：聚合训练数据，计算 PDI/独立完成率/趋势/建议。

统计口径统一在 SQL 层 GROUP BY 完成，不再把整张 training_session
加载进 Python 再逐行聚合；场景名用 LEFT JOIN 一次取出，避免 N+1。
"""

from sqlalchemy import case, func, select

from core import decision as dec
from core.plan import build_plan
from database import crud, models
from database.db import SessionLocal


def _vision_uncertainty_subquery():
    """按会话聚合视觉不确定记录，作为 training_session.uncertainty_count 的兜底。"""
    return (
        select(models.VisionRecord.session_id,
               func.count(models.VisionRecord.id).label("unc_n"))
        .where(models.VisionRecord.uncertainty.is_(True))
        .group_by(models.VisionRecord.session_id)
        .subquery()
    )


def dashboard_stats(child_id=None, allowed_child_ids=None):
    """首页仪表盘 + 报告页统计：SQL 聚合 + LEFT JOIN，可按儿童/可见集合过滤。

    allowed_child_ids 为 None 时保持旧调用（内部脚本）的全库口径；
    API 层必须传入当前账号可见儿童集合，child_id=None 才不会看到他人数据。
    """
    db = SessionLocal()
    try:
        S = models.TrainingSession
        unc_sub = _vision_uncertainty_subquery()
        q = db.query(S).outerjoin(unc_sub, S.id == unc_sub.c.session_id)
        if child_id is not None:
            q = q.filter(S.child_id == child_id)
        elif allowed_child_ids is not None:
            q = q.filter(S.child_id.in_(allowed_child_ids))

        # 已写入 uncertainty_count 的会话保留原值；旧数据用视觉记录兜底。
        stored_unc = func.coalesce(S.uncertainty_count, 0)
        vision_unc = func.coalesce(unc_sub.c.unc_n, 0)
        unc_count = case((stored_unc >= vision_unc, stored_unc), else_=vision_unc)

        # 1) 总体：一次 GROUP BY 汇总，不再把整表读入 Python
        agg = q.with_entities(
            func.count(S.id).label("total"),
            func.sum(case((S.completed.is_(True), 1), else_=0)).label("completed"),
            func.sum(case((S.valid.is_(True), 1), else_=0)).label("n_valid"),
            func.sum(case((S.valid.is_(True) & (unc_count > 0), 1),
                          else_=0)).label("unc"),
            func.sum(case((S.valid.is_(True) & S.completed.is_(True) &
                           (S.prompt_level == 0), 1), else_=0)).label("indep"),
        ).one()
        total = int(agg.total or 0)
        completed = int(agg.completed or 0)
        n_valid = int(agg.n_valid or 0)
        completion_rate = round(completed / total, 3) if total else 0.0
        unc_ratio = round((agg.unc or 0) / n_valid, 3) if n_valid else 0.0

        # 2) 提示等级分布（有效会话）
        dist = [0] * 5
        for level, n in (q.filter(S.valid.is_(True))
                           .with_entities(S.prompt_level, func.count(S.id))
                           .group_by(S.prompt_level).all()):
            if level is not None and 0 <= level < 5:
                dist[level] = n
        pdi_sum = sum(level * n for level, n in enumerate(dist))
        pdi = round(pdi_sum / (4 * n_valid), 3) if n_valid else 0.0
        indep_rate = round((agg.indep or 0) / n_valid, 3) if n_valid else 0.0

        # 3) 场景 / 按日分布：LEFT JOIN 一次取场景名，避免逐行懒加载 N+1
        done_expr = case((S.completed.is_(True), 1), else_=0)
        scene_rows = (
            db.query(func.coalesce(models.SceneInfo.name, "未标注"),
                     func.count(S.id), func.sum(done_expr))
            .select_from(S)
            .outerjoin(models.SceneInfo, S.scene_id == models.SceneInfo.id)
            .group_by(models.SceneInfo.name))
        if child_id is not None:
            scene_rows = scene_rows.filter(S.child_id == child_id)
        elif allowed_child_ids is not None:
            scene_rows = scene_rows.filter(S.child_id.in_(allowed_child_ids))
        scene_map = {name: {"count": int(n), "done": int(d or 0)}
                     for name, n, d in scene_rows.all()}

        day_expr = func.strftime("%Y-%m-%d", S.created_at)
        day_rows = (q.with_entities(day_expr, func.count(S.id),
                                    func.sum(done_expr)).group_by(day_expr))
        by_day = {day or "未知": {"count": int(n), "done": int(d or 0)}
                  for day, n, d in day_rows.all()}

        # 4) 趋势与建议：只取完成标记/提示等级两列，决策函数仍是纯逻辑
        history = [1 if c else 0 for (c,) in
                   q.order_by(S.start_time).with_entities(S.completed).all()]
        trend = dec.trend_of(history)
        suggestions = dec.suggest_with_stats(
            n_valid, pdi, indep_rate, completion_rate,
            uncertainty_ratio=unc_ratio, trend=trend)

        return {
            "total": total,
            "completed": completed,
            "completion_rate": completion_rate,
            "pdi": pdi,
            "independent_rate": indep_rate,
            "uncertainty_ratio": unc_ratio,
            "n_valid": n_valid,
            "prompt_distribution": dist,
            "prompt_labels": ["独立", "视觉", "语音", "示范", "家长协助"],
            "scene_breakdown": [
                {"scene": k, "count": v["count"], "done": v["done"]}
                for k, v in scene_map.items()],
            "trend": [
                {"day": k, "count": v["count"], "done": v["done"]}
                for k, v in sorted(by_day.items())],
            "suggestions": suggestions,
            "interpretation": _interpret(total, completion_rate, pdi,
                                          indep_rate, unc_ratio),
            "plan": build_plan(
                child_id, allowed_child_ids=allowed_child_ids)["plan"],
        }
    finally:
        db.close()


def list_sessions_detailed(limit=20, allowed_child_ids=None):
    """最近训练记录（带任务名/场景/儿童昵称）。"""
    db = SessionLocal()
    try:
        S = models.TrainingSession
        unc_sub = _vision_uncertainty_subquery()
        rows = (db.query(S, models.TrainingTask.name,
                         models.SceneInfo.name, models.ChildInfo.nickname,
                         func.coalesce(unc_sub.c.unc_n, 0))
                .outerjoin(unc_sub, S.id == unc_sub.c.session_id)
                .outerjoin(models.TrainingTask, S.task_id == models.TrainingTask.id)
                .outerjoin(models.SceneInfo, S.scene_id == models.SceneInfo.id)
                .outerjoin(models.ChildInfo, S.child_id == models.ChildInfo.id)
                .order_by(S.id.desc()))
        if allowed_child_ids is not None:
            rows = rows.filter(S.child_id.in_(allowed_child_ids))
        rows = rows.limit(limit).all()
        out = []
        for s, task_name, scene_name, child_name, vision_unc in rows:
            out.append({
                "id": s.id, "session_code": s.session_code,
                "task_name": task_name, "scene": scene_name, "child": child_name,
                "prompt_level": s.prompt_level, "status": s.status,
                "start_time": _iso(s.start_time), "end_time": _iso(s.end_time),
                "child_id": s.child_id,
                "video_url": (f"/api/reports/video/{s.id}" if s.video_path else None),
                "elapsed_sec": s.elapsed_sec, "completed": s.completed,
                "valid": s.valid,
                "uncertainty_count": max(int(s.uncertainty_count or 0),
                                         int(vision_unc or 0)),
            })
        return out
    finally:
        db.close()


def list_vision_detailed(limit=100, pending_only=False):
    """视觉识别记录（含模型名；pending_only 只返回待人工确认的不确定记录）。"""
    db = SessionLocal()
    try:
        q = (db.query(models.VisionRecord, models.ModelVersion.name,
                      models.TrainingSession.video_path)
             .outerjoin(models.ModelVersion,
                        models.VisionRecord.model_version_id == models.ModelVersion.id)
             .outerjoin(models.TrainingSession,
                        models.VisionRecord.session_id == models.TrainingSession.id)
             .order_by(models.VisionRecord.id.desc()))
        if pending_only:
            q = q.filter(crud.pending_vision_condition())
        rows = q.limit(limit).all()
        out = []
        for v, mv_name, video_path in rows:
            out.append({
                "id": v.id, "session_id": v.session_id, "model": mv_name,
                "video_url": (f"/api/reports/video/{v.session_id}" if video_path else None),
                "raw_result": v.raw_result, "confidence": v.confidence,
                "uncertainty": v.uncertainty, "uncertainty_reason": v.uncertainty_reason,
                "timestamp": _iso(v.timestamp),
            })
        return out
    finally:
        db.close()


def _as_decision_rows(sessions):
    return [
        {"completed": s.completed, "prompt_level": s.prompt_level, "valid": s.valid}
        for s in sessions
    ]


def _iso(dt):
    return dt.isoformat() if dt else None


def session_report(session_id):
    """单次训练报告：训练结束后反馈给家长的详细分析。"""
    db = SessionLocal()
    try:
        s = db.get(models.TrainingSession, session_id)
        if not s:
            return None
        task = db.get(models.TrainingTask, s.task_id) if s.task_id else None
        scene = db.get(models.SceneInfo, s.scene_id) if s.scene_id else None
        child = db.get(models.ChildInfo, s.child_id) if s.child_id else None
        steps = (db.query(models.ActionRecord)
                 .filter_by(session_id=session_id)
                 .order_by(models.ActionRecord.step_order).all())

        prompt_labels = ["独立", "视觉", "语音", "示范", "家长协助"]
        prompt_label = (prompt_labels[s.prompt_level]
                        if s.prompt_level is not None and 0 <= s.prompt_level < 5
                        else None)

        return {
            "session_id": s.id,
            "task_name": task.name if task else None,
            "task_type": task.type if task else None,
            "scene": scene.name if scene else None,
            "child": child.nickname if child else None,
            "prompt_level": s.prompt_level,
            "prompt_label": prompt_label,
            "completed": s.completed,
            "elapsed_sec": s.elapsed_sec,
            "steps": [
                {"order": st.step_order, "name": st.step_name,
                 "detected": st.detected, "confidence": st.confidence}
                for st in steps
            ],
            "evaluation": _evaluate_session(s, prompt_label),
            "advice": _next_advice(s, task),
        }
    finally:
        db.close()


def _interpret(total, completion_rate, pdi, indep_rate, unc_ratio):
    if total == 0:
        return "暂无训练记录，完成首次训练后将自动生成专业分析与建议。"
    parts = []
    if completion_rate >= 0.8:
        parts.append(f"总体完成率 {completion_rate*100:.0f}%，整体表现良好；")
    elif completion_rate >= 0.5:
        parts.append(f"总体完成率 {completion_rate*100:.0f}%，处于中等水平，仍有提升空间；")
    else:
        parts.append(f"总体完成率 {completion_rate*100:.0f}%，偏低，建议适当降低任务难度；")

    # PDI 已归一到 0~1：阈值与专业报告保持一致（0.25/0.5/0.75）。
    if pdi <= 0.25:
        parts.append("提示依赖指数（PDI）较低，孩子独立性较好；")
    elif pdi <= 0.5:
        parts.append("提示依赖指数（PDI）为轻度依赖，建议逐步撤除视觉/语言辅助；")
    elif pdi <= 0.75:
        parts.append("提示依赖指数（PDI）中等，提示依赖较明显，建议先稳定完成再减少辅助；")
    else:
        parts.append("提示依赖指数（PDI）偏高，较依赖家长协助，建议从降低难度入手；")

    parts.append(f"独立完成率 {indep_rate*100:.0f}%。")
    if unc_ratio > 0.3:
        parts.append("识别不确定事件偏多，建议改善光线或调整摄像头角度。")
    return "".join(parts)


def _evaluate_session(s, prompt_label):
    if s.completed:
        if s.prompt_level == 0:
            return "本次训练孩子能够完全独立完成，表现出色，能力正在稳步提升。"
        return f"本次训练在「{prompt_label}」提示下完成，建议后续逐步减少辅助，向独立完成努力。"
    return "本次训练未能完成，建议适当降低难度或增加辅助，先帮助孩子建立成功体验与信心。"


def _next_advice(s, task):
    if s.completed:
        return "建议保持当前难度继续巩固，并逐步减少提示辅助，向更高难度进阶。"
    return "建议降低一档难度或提高提示等级，帮助孩子先获得成功体验，再逐步提升。"
