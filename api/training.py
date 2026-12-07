# -*- coding: utf-8 -*-
"""训练控制接口：开始 / 暂停 / 恢复 / 结束 / 状态。"""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from services import ownership
from services.training_service import training

router = APIRouter(prefix="/api/training", tags=["training"])


class StartRequest(BaseModel):
    task_id: str
    child_id: int | None = None
    scene_id: int | None = None
    prompt_level: int = 0
    hold_sec: float = 2.0


class StartPlanRequest(BaseModel):
    task_ids: list[str]
    child_id: int | None = None
    scene_id: int | None = None
    prompt_level: int = 0
    hold_sec: float = 2.0
    reps: list[int] | None = None   # 每个动作训练轮次，与 task_ids 等长


def start_plan_impl(req: StartPlanRequest):
    """按推荐方案启动训练：逐个任务生成会话，训练引擎支持队列式连续执行。"""
    from core.plan import build_plan
    from services.training_service import training

    if training.state == "running":
        return {"ok": False, "msg": "已有训练在进行中，请先结束"}
    tasks = [t for t in req.task_ids if t]
    if not tasks:
        plan = build_plan(req.child_id).get("plan") or []
        tasks = [p["task_id"] for p in plan if p.get("task_id")]
    if not tasks:
        return {"ok": False, "msg": "今日暂无推荐任务，请先添加儿童档案与任务库"}

    r = training.start(
        tasks[0], child_id=req.child_id, scene_id=req.scene_id,
        prompt_level=req.prompt_level, hold_sec=req.hold_sec)
    if not r.get("ok"):
        return r
    # 剩余任务入队，当前任务完成后自动继续
    training.queue = [(t, reps) for t, reps in zip(
        tasks[1:], req.reps[1:] if len(req.reps) > 1 else [1] * len(tasks[1:]))]
    return {"ok": True, "msg": f"已按今日推荐开始训练，共 {len(tasks)} 项",
            "task_count": len(tasks)}


@router.post("/start-plan")
def start_plan_kebab(req: StartPlanRequest, request: Request = None):
    ownership.ensure_child_owned(request, req.child_id)
    return start_plan_impl(req)


@router.post("/start")
def start(req: StartRequest, request: Request = None):
    ownership.ensure_child_owned(request, req.child_id)
    return training.start(req.task_id, req.child_id, req.scene_id,
                          req.prompt_level, req.hold_sec)


@router.post("/start_plan")
def start_plan(req: StartPlanRequest, request: Request = None):
    """方案模式：依次连续训练多个动作（练完一个自动进入下一个）。"""
    ownership.ensure_child_owned(request, req.child_id)
    return training.start_plan(req.task_ids, req.child_id, req.scene_id,
                               req.prompt_level, req.hold_sec, req.reps)


@router.post("/pause")
def pause():
    return training.pause()


@router.post("/resume")
def resume():
    return training.resume()


@router.post("/stop")
def stop():
    return training.stop()


@router.get("/status")
def status():
    return training.status()
