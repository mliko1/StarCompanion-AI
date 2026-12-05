# -*- coding: utf-8 -*-
"""训练任务调度服务（开始/暂停/恢复/结束 + 状态管理）。

支持两类任务：
- 动作类（action）：声明式动作引擎，持续保持目标姿态 hold_sec 秒即完成。
- 生活技能类（skill）：YOLO 物品检测 + 人-物交互识别 + 连续行为 FSM，
  实现"寻找→接近→拿起→移动→放入收纳盒"多步骤任务理解（升级建议核心）。

所有视觉事件通过 services.vision_events 统一格式记录，
同时写入内存缓冲（实时查询）与数据库 vision_record（AI 原始结果，不被人工覆盖）。

状态机：idle -> running <-> paused -> done / aborted
"""

import datetime
import os
import sys
import threading
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VISION_DIR = os.path.join(ROOT, "vision")
if VISION_DIR not in sys.path:
    sys.path.insert(0, VISION_DIR)

import action_engine  # noqa: E402
from behavior_sequence import BehaviorFSM  # noqa: E402
from clap_core import ClapCounter, clap_check  # noqa: E402
from interaction_detector import InteractionDetector  # noqa: E402

from database import crud  # noqa: E402
from services import tts  # noqa: E402
from services.camera_service import camera  # noqa: E402
from services.vision_events import make_event, events  # noqa: E402

DEFAULT_HOLD_SEC = 2.0

# 瞬时动作：用「原始关键点」识别（平滑会抹掉拍手这种瞬间合掌的峰值）
# 持续动作（举手等）：仍用「平滑关键点」，配合 hold_sec 防抖更稳
INSTANT_ACTIONS = {"clap", "clap_overhead", "wave_left", "wave_right", "wave_both"}

# 瞬时动作需要完成的次数（拍手/挥动是连续事件，不能要求"保持2秒"）
INSTANT_TARGET_COUNT = 3
# 无进展超过该秒数，自动提升一级提示
PROMPT_INTERVAL = 8.0
PROMPT_LABELS = ["独立完成", "视觉提示", "语音提示", "动作示范", "家长协助"]
PROMPT_TEXTS = {
    0: "独立完成：请孩子自己尝试完成动作",
    1: "视觉提示：看图片/手势提示，跟着做",
    2: "语音提示：听语音指令，跟我一起做",
    3: "动作示范：看老师示范动作，模仿完成",
    4: "家长协助：请家长手把手协助孩子完成",
}

try:
    _ACTIONS = action_engine.load_actions()
except Exception:
    _ACTIONS = None
_ACTION_NAME = {a["id"]: a.get("name", a["id"]) for a in (_ACTIONS or [])}

STEP_NAMES_CN = {
    "find_toy": "寻找玩具",
    "approach_toy": "接近玩具",
    "pick_toy": "拿起玩具",
    "move_toy": "移动玩具",
    "place_toy": "放入收纳盒",
}

# 步骤 -> 下一步（用于语音播报下一步指令）
_NEXT_STEP = {
    "find_toy": "approach_toy",
    "approach_toy": "pick_toy",
    "pick_toy": "move_toy",
    "move_toy": "place_toy",
}


class TrainingService:
    _instance = None
    _class_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._class_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._init()
        return cls._instance

    def _init(self):
        self.state = "idle"          # idle/running/paused/done/aborted
        self.session_id = None
        self.session_code = None
        self.task = None
        self.task_params = None
        self.hold_sec = DEFAULT_HOLD_SEC
        self.thread = None
        self._stop_flag = threading.Event()
        self._pause_flag = threading.Event()
        self.message = ""
        self.owner = "demo"          # 当前训练所属账号（数据隔离）
        # action 任务状态
        self.hold_start = None
        self.detected_now = False
        self.current_action = None
        self.instant_count = 0       # 瞬时动作已完成次数（拍手等）
        self.instant_required = INSTANT_TARGET_COUNT
        self._clap = None            # 拍手计数器（ClapCounter）
        self._last_instant_hit = 0.0
        self._instant_active = False
        # 提示功能状态
        self.prompt_level = 0
        self.prompt_message = ""
        self.prompt_count = 0
        self.last_progress_time = 0.0
        self.last_prompt_time = 0.0
        # 视觉结果入库节流
        self.model_version_id = None
        self._last_vision_time = 0.0
        self._last_vision_key = None
        # skill 任务状态
        self.skill = None
        self.current_step = None
        self.current_interaction = "uncertain"
        self.completed_steps = []
        # 方案模式（连续训练多个动作）
        self.plan_mode = False
        self.plan_tasks = []
        self.plan_index = 0
        self.plan_total = 0
        self.plan_results = []
        self.plan_child_id = None
        self.plan_scene_id = None
        self.plan_prompt_level = 0
        self.plan_hold_sec = DEFAULT_HOLD_SEC

    # ---------- 对外接口 ----------
    def start(self, task_id, child_id=None, scene_id=None, prompt_level=0,
              hold_sec=DEFAULT_HOLD_SEC, owner="demo"):
        if self.state == "running":
            return {"ok": False, "msg": "已有训练在进行中，请先结束"}

        self.plan_mode = False
        self.owner = owner or "demo"

        task = crud.get_task_by_task_id(task_id)
        if task is None:
            return {"ok": False, "msg": f"任务 {task_id} 不存在"}

        cam_ok = camera.start()
        if not cam_ok["ok"]:
            return {"ok": False, "msg": cam_ok["msg"]}

        children = crud.list_children(self.owner)
        if child_id is None and children:
            child_id = children[0].id
        if child_id is None:
            child_id = crud.get_or_create_child(owner=self.owner).id
        if scene_id is None:
            scenes = crud.list_scenes()
            if scenes:
                scene_id = scenes[0].id

        session_code = uuid.uuid4().hex[:16]
        session = crud.create_session(session_code, child_id, task.id,
                                      scene_id, prompt_level,
                                      owner=self.owner)
        self.session_id = session.id
        self.session_code = session_code
        self.task = task
        self.task_params = task.params or {}
        self.hold_sec = hold_sec
        self.state = "running"
        self.message = f"开始训练：{task.name}"
        self.detected_now = False
        self.hold_start = None
        self.skill = None
        self.current_step = None
        self.completed_steps = []
        self._stop_flag.clear()
        self._pause_flag.clear()
        self._reset_task_state(prompt_level)
        self.model_version_id = crud.get_model_version_id("pose_landmarker")

        # skill 任务：加载 YOLO 模型并初始化 FSM
        if task.type == "skill":
            target = self.task_params.get("target", "bottle")
            containers = self.task_params.get(
                "containers", ["book", "cup", "remote", "bowl"])
            self.skill = {
                "fsm": BehaviorFSM(),
                "inter": None,
                "target": target,
                "containers": containers,
                "started": False,
                "prev_completed": set(),
                "prev_uncertain": 0,
            }

        target = self._run_skill if task.type == "skill" else self._run_action
        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()

        # 语音播报指令（异步，不阻塞）
        if task.type == "skill":
            tts.speak("训练开始，请找到目标玩具")
        else:
            tts.speak(f"训练开始，请做动作：{task.name}")

        return {"ok": True, "msg": self.message, "session_id": self.session_id,
                "session_code": session_code}

    def start_plan(self, task_ids, child_id=None, scene_id=None, prompt_level=0,
                   hold_sec=DEFAULT_HOLD_SEC, owner="demo"):
        """方案模式：依次连续训练多个动作，练完一个自动进入下一个。"""
        if self.state == "running":
            return {"ok": False, "msg": "已有训练在进行中，请先结束"}

        self.owner = owner or "demo"

        tasks = []
        for tid in task_ids:
            t = crud.get_task_by_task_id(tid)
            if t is None:
                return {"ok": False, "msg": f"任务 {tid} 不存在"}
            tasks.append(t)
        if not tasks:
            return {"ok": False, "msg": "训练方案为空"}

        cam_ok = camera.start()
        if not cam_ok["ok"]:
            return {"ok": False, "msg": cam_ok["msg"]}

        children = crud.list_children(self.owner)
        if child_id is None and children:
            child_id = children[0].id
        if child_id is None:
            child_id = crud.get_or_create_child(owner=self.owner).id
        if scene_id is None:
            scenes = crud.list_scenes()
            if scenes:
                scene_id = scenes[0].id

        self.plan_mode = True
        self.plan_tasks = [t.task_id for t in tasks]
        self.plan_total = len(tasks)
        self.plan_index = 0
        self.plan_results = []
        self.plan_child_id = child_id
        self.plan_scene_id = scene_id
        self.plan_prompt_level = prompt_level
        self.plan_hold_sec = hold_sec
        self.state = "running"
        self.message = f"开始训练方案（共 {len(tasks)} 个动作）"
        self._stop_flag.clear()
        self._pause_flag.clear()
        self.task = None
        self.task_params = None
        self._reset_task_state(prompt_level)
        self.model_version_id = crud.get_model_version_id("pose_landmarker")

        self.thread = threading.Thread(target=self._run_plan, daemon=True)
        self.thread.start()

        tts.speak(f"今天共 {len(tasks)} 个训练动作，我们开始吧")
        return {"ok": True, "msg": self.message, "plan_total": len(tasks)}

    def _run_plan(self):
        for i, tid in enumerate(self.plan_tasks):
            if self._stop_flag.is_set():
                break
            self.plan_index = i
            task = crud.get_task_by_task_id(tid)
            if task is None:
                self.plan_results.append({"task_id": tid, "completed": False})
                continue
            self._setup_single(task, self.plan_child_id, self.plan_scene_id,
                               self.plan_prompt_level, self.plan_hold_sec)
            tts.speak(f"第 {i + 1} 个动作，{task.name}")
            # 单个动作：练到完成（或中途被停止）
            ok = self._run_action()
            self.plan_results.append({"task_id": tid, "completed": ok})
        self._finish_plan()

    def _finish_plan(self, completed=True):
        done_count = sum(1 for r in self.plan_results if r["completed"])
        self.state = "done" if completed else "aborted"
        self.message = f"训练方案完成：{done_count}/{len(self.plan_results)} 个动作完成"
        events.add(make_event("plan_finished", self.message, time.time(),
                              details={"results": self.plan_results}))
        tts.speak(f"今天的训练结束啦，完成了 {done_count} 个动作，真棒！")
        self.plan_mode = False

    def _setup_single(self, task, child_id, scene_id, prompt_level, hold_sec):
        """为单个动作创建 session 并初始化状态（单任务模式与方案模式共用）。"""
        session_code = uuid.uuid4().hex[:16]
        session = crud.create_session(session_code, child_id, task.id,
                                      scene_id, prompt_level,
                                      owner=self.owner)
        self.session_id = session.id
        self.session_code = session_code
        self.task = task
        self.task_params = task.params or {}
        self.hold_sec = hold_sec
        self.message = f"开始训练：{task.name}"
        self.detected_now = False
        self.hold_start = None
        self.skill = None
        self.current_step = None
        self.completed_steps = []
        self._reset_task_state(prompt_level)

        if task.type == "skill":
            target = self.task_params.get("target", "bottle")
            containers = self.task_params.get(
                "containers", ["book", "cup", "remote", "bowl"])
            self.skill = {
                "fsm": BehaviorFSM(),
                "inter": None,
                "target": target,
                "containers": containers,
                "started": False,
                "prev_completed": set(),
                "prev_uncertain": 0,
            }

    # ---------- 提示等级 ----------
    def _reset_task_state(self, prompt_level):
        """开始/切换单个任务时，重置瞬时动作计数与提示计时。"""
        self.current_action = None
        self.instant_count = 0
        self.instant_required = INSTANT_TARGET_COUNT
        self._last_instant_hit = 0.0
        self._instant_active = False
        target = self.task_params.get("action_id") if self.task_params else None
        self._clap = ClapCounter() if target == "clap" else None
        self.prompt_level = max(0, min(4, int(prompt_level or 0)))
        self.prompt_count = 0
        self.prompt_message = self._prompt_text(self.prompt_level)
        now = time.time()
        self.last_progress_time = now
        self.last_prompt_time = now
        self._last_vision_time = 0.0
        self._last_vision_key = None

    def _prompt_text(self, level):
        name = self.task.name if self.task else ""
        base = PROMPT_TEXTS.get(level, "")
        if name:
            return f"{base}（目标：{name}）"
        return base

    def _apply_prompt(self, level, reason=None):
        """应用一个提示等级：记录、语音播报（2级以上）并推送事件。"""
        level = max(0, min(4, int(level)))
        self.prompt_level = level
        self.prompt_message = self._prompt_text(level)
        self.last_prompt_time = time.time()
        self.prompt_count += 1
        if self.session_id:
            crud.add_prompt_record(self.session_id, level, reason)
            crud.update_session(self.session_id, prompt_level=level)
        events.add(make_event(
            "prompt_issued", self.prompt_message, time.time(),
            session_id=self.session_id,
            details={"level": level, "label": PROMPT_LABELS[level],
                     "reason": reason}))
        if level >= 2:
            tts.speak(self.prompt_message)
        return {"ok": True, "level": level, "message": self.prompt_message}

    def set_prompt_level(self, level, reason=None):
        """家长在训练中手动调整提示等级（0-4）。"""
        if self.state not in ("running", "paused"):
            return {"ok": False, "msg": "当前没有进行中的训练"}
        if not isinstance(level, int) or not 0 <= level <= 4:
            return {"ok": False, "msg": "提示等级需在 0-4 之间"}
        return self._apply_prompt(level, reason or "家长手动调整提示等级")

    def _maybe_escalate_prompt(self, now):
        """长时间无进展时自动提升一级提示（只增不减，并写入记录）。"""
        if self.state != "running":
            return
        if now - self.last_progress_time < PROMPT_INTERVAL:
            return
        if now - self.last_prompt_time < PROMPT_INTERVAL:
            return
        if self.prompt_level >= 4:
            self.last_prompt_time = now
            return
        self._apply_prompt(
            self.prompt_level + 1,
            f"超过 {int(PROMPT_INTERVAL)} 秒无进展，自动提升提示等级")

    # ---------- 视觉结果入库 ----------
    def _record_vision(self, detected_actions, confidence, uncertain,
                       reason=None, extra=None):
        """把 AI 识别结果写入 vision_result（节流，避免每帧刷库）。

        不确定记录会进入人工确认页；原始结果不会被人工确认覆盖。"""
        if not self.session_id:
            return
        now = time.time()
        key = ("u", reason) if uncertain else ("d", tuple(detected_actions or []))
        min_gap = 1.5 if uncertain else 3.0
        if now - self._last_vision_time < min_gap:
            return
        if not uncertain and key == self._last_vision_key:
            return
        raw = {
            "task": self.task.name if self.task else None,
            "target_action": (self.task_params or {}).get("action_id"),
            "detected_actions": list(detected_actions or []),
            "detected": not uncertain,
        }
        if extra:
            raw.update(extra)
        crud.add_vision_record(
            self.session_id, model_version_id=self.model_version_id,
            raw_result=raw, confidence=confidence, uncertainty=uncertain,
            uncertainty_reason=reason)
        if uncertain:
            crud.increment_uncertainty(self.session_id)
        self._last_vision_time = now
        self._last_vision_key = key

    @staticmethod
    def _action_names(ids):
        return "、".join(_ACTION_NAME.get(i, i) for i in ids)

    def pause(self):
        if self.state != "running":
            return {"ok": False, "msg": "当前没有可暂停的训练"}
        self._pause_flag.set()
        self.state = "paused"
        if self.session_id:
            crud.update_session(self.session_id, status="paused")
        self.message = "训练已暂停"
        return {"ok": True, "msg": self.message}

    def resume(self):
        if self.state != "paused":
            return {"ok": False, "msg": "当前没有处于暂停的训练"}
        self._pause_flag.clear()
        self.state = "running"
        if self.session_id:
            crud.update_session(self.session_id, status="running")
        self.message = "训练已恢复"
        return {"ok": True, "msg": self.message}

    def stop(self):
        if self.state not in ("running", "paused"):
            return {"ok": False, "msg": "当前没有进行中的训练"}
        self._stop_flag.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
            self.thread = None
        if self.plan_mode:
            self._finish_plan(completed=False)
            return {"ok": True, "msg": "训练方案已结束"}
        if self.task and self.task.type == "skill":
            self._finish_skill(completed=False)
        else:
            self._finish(completed=False)
        return {"ok": True, "msg": "训练已结束"}

    def status(self):
        return {
            "state": self.state,
            "session_id": self.session_id,
            "session_code": self.session_code,
            "task_name": self.task.name if self.task else None,
            "task_type": self.task.type if self.task else None,
            "target_action": self.task_params.get("action_id") if self.task_params else None,
            "target_object": self.task_params.get("target") if self.task_params else None,
            "detected_now": self.detected_now,
            "current_action": self.current_action,
            "instant_count": self.instant_count,
            "instant_required": self.instant_required,
            "prompt_level": self.prompt_level,
            "prompt_label": PROMPT_LABELS[self.prompt_level],
            "prompt_message": self.prompt_message,
            "prompt_count": self.prompt_count,
            "current_step": self.current_step,
            "current_interaction": self.current_interaction,
            "completed_steps": self.completed_steps,
            "message": self.message,
            "plan_mode": self.plan_mode,
            "plan_index": self.plan_index,
            "plan_total": self.plan_total,
            "plan_tasks": self.plan_tasks,
            "plan_results": self.plan_results,
            "events": events.recent(20),
            "camera": camera.status(),
        }

    # ---------- 动作类任务 ----------
    def _run_action(self):
        """训练单个动作直到完成或停止，返回是否完成（供方案模式循环调用）。

        完成判定：
        - 持续动作（举手等）：目标姿态保持 hold_sec 秒；
        - 拍手：用 ClapCounter 计数，完成 INSTANT_TARGET_COUNT 次；
        - 其他瞬时动作（挥动等）：按上升沿计数，完成 INSTANT_TARGET_COUNT 次。
        """
        target_action = self.task_params.get("action_id")
        instant = target_action in INSTANT_ACTIONS
        is_clap = target_action == "clap" and self._clap is not None
        while not self._stop_flag.is_set():
            if self._pause_flag.is_set():
                time.sleep(0.1)
                continue
            smoothed, raw = camera.get_landmarks()
            now = time.time()
            lms = raw if instant else smoothed
            if not lms:
                self.detected_now = False
                self.hold_start = None
                self._record_vision([], 0.0, True,
                                    "未检测到人体姿态或关键点不可靠")
                self._maybe_escalate_prompt(now)
                time.sleep(0.05)
                continue

            if is_clap:
                contact, ratio = clap_check(lms, self._clap.contact)
                if contact is None:
                    self.detected_now = False
                    self._record_vision([], 0.0, True,
                                        "手部关键点不可靠，无法判断拍手")
                    self._maybe_escalate_prompt(now)
                    time.sleep(0.05)
                    continue
                if self._clap.update(ratio, contact, now):
                    self.instant_count += 1
                    self.detected_now = True
                    self.last_progress_time = now
                    self._record_vision(
                        ["clap"], round(max(0.6, 1 - ratio), 2), False,
                        extra={"ratio": round(ratio, 3),
                               "count": self.instant_count})
                    events.add(make_event(
                        "action_detected",
                        f"拍手 {self.instant_count}/{self.instant_required}",
                        now, session_id=self.session_id))
                    if self.instant_count >= self.instant_required:
                        self._finish(completed=True)
                        return True
                else:
                    self.detected_now = False
                self.current_action = "clap" if contact else None
                self._maybe_escalate_prompt(now)
                time.sleep(0.03)
                continue

            try:
                hits = action_engine.detect_actions(lms, _ACTIONS)
            except Exception:
                hits = []
            self.current_action = hits[0] if hits else None
            hit = target_action in hits
            if hit:
                self.detected_now = True
                self.last_progress_time = now
                if instant:
                    # 上升沿计数：分开后再做下一次才算，防按住刷次数
                    if not self._instant_active:
                        self._instant_active = True
                        self.instant_count += 1
                        self._record_vision(
                            hits, 0.9, False,
                            extra={"count": self.instant_count})
                        events.add(make_event(
                            "action_detected",
                            f"{self.task.name} {self.instant_count}/"
                            f"{self.instant_required}",
                            now, session_id=self.session_id))
                        if self.instant_count >= self.instant_required:
                            self._finish(completed=True)
                            return True
                else:
                    if self.hold_start is None:
                        self.hold_start = now
                    self._record_vision(hits, 1.0, False)
                    if now - self.hold_start >= self.hold_sec:
                        self._finish(completed=True)
                        return True
            else:
                self.detected_now = False
                self.hold_start = None
                self._instant_active = False
                if hits:
                    self._record_vision(
                        hits, 0.5, True,
                        f"识别到其他动作而非目标动作：{self._action_names(hits[:2])}")
                else:
                    self._record_vision([], 0.3, True, "未识别到有效动作")
            self._maybe_escalate_prompt(now)
            time.sleep(0.05)
        return False

    # ---------- 生活技能类（多步骤）任务 ----------
    def _run_skill(self):
        import object_detector  # 延迟加载 ultralytics（较重），仅 skill 任务触发
        try:
            object_detector.load_model()
        except Exception as e:
            self.message = f"YOLO 模型加载失败: {e}"
            self._finish_skill(completed=False)
            return
        skill = self.skill
        fsm = skill["fsm"]
        while not self._stop_flag.is_set():
            if self._pause_flag.is_set():
                time.sleep(0.1)
                continue

            frame = camera.get_raw_frame()
            now = time.time()
            if frame is None:
                time.sleep(0.05)
                continue
            fh, fw = frame.shape[:2]

            # YOLO 物品检测
            try:
                detections = object_detector.detect_objects(frame, conf=0.35)
            except Exception:
                detections = []

            # 组装 World：玩具 / 收纳盒（归一化坐标）
            toy = cont = None
            for det in detections:
                if det["name"] == skill["target"] and toy is None:
                    toy = self._norm_det(det, fw, fh)
                elif det["name"] in skill["containers"] and cont is None:
                    cont = self._norm_det(det, fw, fh)

            # 人-物交互状态
            interaction = "uncertain"
            _smoothed, raw_lms = camera.get_landmarks()
            if raw_lms is not None:
                if skill["inter"] is None:
                    skill["inter"] = InteractionDetector(skill["target"], fw, fh)
                interaction, _ev, _ch = skill["inter"].update(
                    raw_lms, detections, now)

            if not skill["started"]:
                skill["started"] = True
                fsm.start(now)
                events.add(make_event("task_started", self.task.name, now,
                                      session_id=self.session_id))

            st = fsm.update({"now": now, "interaction": interaction,
                             "toy": toy, "container": cont}, now)
            self.current_step = st["current_step"]
            self.current_interaction = interaction
            self.completed_steps = list(st["completed_steps"])

            if interaction == "uncertain":
                self._record_vision(
                    [], 0.3, True, "人-物交互状态不确定，需人工确认",
                    extra={"interaction": interaction,
                           "step": st["current_step"]})

            self._record_skill_events(st, now)
            self._maybe_escalate_prompt(now)

            if st["status"] == "done":
                self._finish_skill(completed=True)
                return
            time.sleep(0.03)

    def _record_skill_events(self, st, now):
        skill = self.skill
        cur = set(st["completed_steps"])
        for step in cur - skill["prev_completed"]:
            self.last_progress_time = now
            events.add(make_event(
                "step_completed", STEP_NAMES_CN.get(step, step), now,
                task_step=step, confidence=1.0, session_id=self.session_id))
            self._record_vision(
                [], 1.0, False,
                extra={"step": step, "step_name": STEP_NAMES_CN.get(step, step)})
            # 语音播报：完成当前步骤 + 提示下一步
            cn = STEP_NAMES_CN.get(step, step)
            nxt = STEP_NAMES_CN.get(_NEXT_STEP.get(step))
            if nxt:
                tts.speak(f"很好，{cn}完成，接下来{nxt}")
            else:
                tts.speak(f"很好，{cn}完成")
        skill["prev_completed"] = cur

        unc = st.get("uncertain_events") or []
        if len(unc) > skill["prev_uncertain"]:
            for _t, etype, detail in unc[skill["prev_uncertain"]:]:
                events.add(make_event(
                    "uncertainty", str(etype), _t,
                    task_step=st["current_step"], session_id=self.session_id,
                    details={"detail": str(detail)}))
                self._record_vision(
                    [], 0.4, True, f"{etype}",
                    extra={"detail": str(detail),
                           "step": st["current_step"]})
            skill["prev_uncertain"] = len(unc)

    @staticmethod
    def _norm_det(det, w, h):
        x1, y1, x2, y2 = det["bbox"]
        return {"name": det["name"],
                "bbox": (x1 / w, y1 / h, x2 / w, y2 / h),
                "center": (det["center"][0] / w, det["center"][1] / h),
                "confidence": det["confidence"]}

    # ---------- 结束 ----------
    def _finish(self, completed):
        action_state = "done" if completed else "aborted"
        if self.plan_mode:
            self.state = "running"  # 方案模式：单个动作结束，方案仍在进行
        else:
            self.state = action_state
        if self.session_id:
            s = crud.get_session(self.session_id)
            elapsed = 0.0
            if s and s.start_time:
                elapsed = (datetime.datetime.now() - s.start_time).total_seconds()
            crud.update_session(
                self.session_id, status=action_state, completed=completed,
                end_time=datetime.datetime.now(), elapsed_sec=round(elapsed, 1),
                prompt_level=self.prompt_level)
            crud.add_action_record(
                self.session_id, step_name=self.task.name if self.task else None,
                action_id=self.task_params.get("action_id") if self.task_params else None,
                detected=completed, confidence=1.0 if completed else 0.0)
        events.add(make_event("task_finished", self.message, time.time(),
                              session_id=self.session_id,
                              details={"completed": completed}))
        self.message = "训练完成" if completed else "训练已结束"
        if completed:
            tts.speak("太棒了，任务完成！")

    def _finish_skill(self, completed):
        self.state = "done" if completed else "aborted"
        if self.session_id:
            s = crud.get_session(self.session_id)
            elapsed = 0.0
            if s and s.start_time:
                elapsed = (datetime.datetime.now() - s.start_time).total_seconds()
            crud.update_session(
                self.session_id, status=self.state, completed=completed,
                end_time=datetime.datetime.now(), elapsed_sec=round(elapsed, 1),
                prompt_level=self.prompt_level)
            for i, step in enumerate(self.completed_steps):
                crud.add_action_record(
                    self.session_id, step_order=i,
                    step_name=STEP_NAMES_CN.get(step, step),
                    action_id=step, detected=True, confidence=1.0)
        events.add(make_event(
            "task_finished", self.task.name if self.task else "", time.time(),
            session_id=self.session_id,
            details={"completed": completed, "steps": self.completed_steps}))
        self.message = "训练完成" if completed else "训练已结束"
        if completed:
            tts.speak("太棒了，任务完成！")


# 全局单例
training = TrainingService()
