# -*- coding: utf-8 -*-
"""训练控制接口：开始 / 暂停 / 恢复 / 结束 / 状态。"""

from fastapi import APIRouter, HTTPException, Request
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
    voice_enabled: bool | None = None   # None=按提示等级自动决定
    sensitivity: str | None = None      # relaxed / standard / strict


class StartPlanRequest(BaseModel):
    task_ids: list[str]
    child_id: int | None = None
    scene_id: int | None = None
    prompt_level: int = 0
    hold_sec: float = 2.0
    reps: list[int] | None = None   # 每个动作训练轮次，与 task_ids 等长
    voice_enabled: bool | None = None
    sensitivity: str | None = None


def start_plan_impl(req: StartPlanRequest):
    """按推荐方案启动训练：训练引擎内部逐动作、逐轮连续执行。

    旧实现把剩余任务塞进 training.queue，但没有任何地方消费该队列，
    导致推荐计划只跑第一个动作就结束；这里直接调用引擎的方案模式。
    """
    return training.start_plan(
        req.task_ids, req.child_id, req.scene_id, req.prompt_level,
        req.hold_sec, req.reps, req.voice_enabled, req.sensitivity)


@router.post("/start-plan")
def start_plan_kebab(req: StartPlanRequest, request: Request = None):
    ownership.ensure_child_owned(request, req.child_id)
    return start_plan_impl(req)


@router.post("/start")
def start(req: StartRequest, request: Request = None):
    ownership.ensure_child_owned(request, req.child_id)
    return training.start(req.task_id, req.child_id, req.scene_id,
                          req.prompt_level, req.hold_sec, req.voice_enabled,
                          req.sensitivity)


@router.post("/start_plan")
def start_plan(req: StartPlanRequest, request: Request = None):
    """兼容旧路径：方案模式，依次连续训练多个动作。"""
    ownership.ensure_child_owned(request, req.child_id)
    return start_plan_impl(req)


@router.post("/pause")
def pause(request: Request = None):
    ownership.ensure_session_owned(request, training.session_id)
    return training.pause()


@router.post("/resume")
def resume(request: Request = None):
    ownership.ensure_session_owned(request, training.session_id)
    return training.resume()


@router.post("/stop")
def stop(request: Request = None):
    ownership.ensure_session_owned(request, training.session_id)
    return training.stop()


@router.get("/status")
def status(request: Request = None):
    try:
        ownership.ensure_session_owned(request, training.session_id)
    except HTTPException:
        # 训练引擎是单例：越权者只拿到状态机状态，不暴露儿童/识别细节。
        return {"state": training.state}
    return training.status()
