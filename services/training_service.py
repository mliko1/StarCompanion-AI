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

import csv
import datetime
import json
import logging
import math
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
from interaction_detector import InteractionDetector  # noqa: E402

from core.personalization import (  # noqa: E402
    PersonalProfile, effective_params, adapt_action_for_hand,
    scale_threshold,
)

from database import crud  # noqa: E402
from services import tts  # noqa: E402
from services.camera_service import camera  # noqa: E402
from services.vision_events import make_event, events  # noqa: E402

logger = logging.getLogger(__name__)

DEFAULT_HOLD_SEC = 1.2
MAX_HOLD_SEC = 30.0        # hold_sec 上限，避免异常大值卡死训练
INSTANT_HOLD_SEC = 0.3     # 瞬时动作完成保持时长（拍手/挥手不应套 2 秒 hold）

# 保持判定的抖动容差：连续 miss 超过该秒数才重置计时，
# 避免关键点轻微抖动导致"做对了却永远完不成"
MISS_TOLERANCE_SEC = 0.8

# 识别灵敏度（训练页提供三档）
# relaxed：放宽幅度/可见性门槛、减少稳定帧，适合动作幅度小或刚开始训练；
# strict：收紧门槛、增加稳定帧，适合误判多时。
# min_score 由内置标注基准扫描校准：超过 0.54 会明显漏检，
# 严格档的保守性由 amplitude / stable / visibility 体现，而非一味抬高置信度门槛。
SENSITIVITY = {
    "relaxed":  {"amplitude": 0.80, "stable": 2, "visibility": 0.30,
                 "miss_tol": 0.8, "min_score": 0.52, "smooth": 0.65},
    "standard": {"amplitude": 1.00, "stable": 3, "visibility": None,
                 "miss_tol": 0.8, "min_score": 0.52, "smooth": 0.70},
    "strict":   {"amplitude": 1.15, "stable": 4, "visibility": 0.50,
                 "miss_tol": 0.6, "min_score": 0.54, "smooth": None},
}

# 未命中诊断日志：帧号/目标动作/未满足条件/关键点可见度，便于量化调阈值
DIAG_LOG_PATH = os.path.join(ROOT, "logs", "recognition_diagnostics.csv")
_diag_lock = threading.Lock()


def _log_action_miss(frame_id, action_id, diag, amplitude_scale):
    """把一次未命中原因追加到诊断 CSV（1MB 轮转，写入失败不影响训练）。"""
    if not diag:
        return
    try:
        os.makedirs(os.path.dirname(DIAG_LOG_PATH), exist_ok=True)
        if (os.path.exists(DIAG_LOG_PATH) and
                os.path.getsize(DIAG_LOG_PATH) > 1024 * 1024):
            os.replace(DIAG_LOG_PATH, DIAG_LOG_PATH + ".1")
        new_file = not os.path.exists(DIAG_LOG_PATH)
        with _diag_lock, open(DIAG_LOG_PATH, "a", newline="",
                              encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            if new_file:
                writer.writerow([
                    "time", "frame_id", "action_id", "unmet",
                    "visibility_json", "group_score", "visibility_factor",
                    "amplitude_scale", "min_visibility", "hit_confidence"])
            writer.writerow([
                datetime.datetime.now().isoformat(timespec="milliseconds"),
                frame_id, action_id,
                " | ".join(diag.get("unmet") or []) or "-",
                json.dumps(diag.get("visibility") or {}, ensure_ascii=False),
                diag.get("group_score"), diag.get("visibility_factor"),
                amplitude_scale, diag.get("min_visibility"),
                diag.get("hit_confidence"),
            ])
    except Exception as e:
        print(f"[diag] 诊断日志写入失败: {e}", flush=True)

# 瞬时动作：用「原始关键点」识别（平滑会抹掉拍手这种瞬间合掌的峰值）
# 持续动作（举手等）：仍用「平滑关键点」，配合 hold_sec 防抖更稳
INSTANT_ACTIONS = {"clap", "clap_overhead", "wave_left", "wave_right", "wave_both"}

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


def _custom_model_classes():
    """扫描已训练的家庭自定义模型类名（vision/models/custom_*.pt）。"""
    models_dir = os.path.join(ROOT, "vision", "models")
    if not os.path.isdir(models_dir):
        return []
    return [fn[len("custom_"):-len(".pt")]
            for fn in sorted(os.listdir(models_dir))
            if fn.startswith("custom_") and fn.endswith(".pt")]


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
        self.child_id = None         # 当前会话使用的孩子 id
        self.task = None
        self.task_params = None
        self.hold_sec = DEFAULT_HOLD_SEC
        self._lock = threading.RLock()  # 状态判断/线程创建/结束专用实例锁
        self._finished_sessions = set()  # session 级结束幂等
        self._plan_finished = False
        self.error = None            # 最近一次识别异常（状态接口可见）
        self.thread = None
        self._stop_flag = threading.Event()
        self._pause_flag = threading.Event()
        self.message = ""
        # action 任务状态
        self.hold_start = None
        self.detected_now = False
        self.current_action = None
        self.action_frames = 0      # 检测总帧数（用于置信度统计）
        self.action_hits = 0        # 目标动作命中帧数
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
        # 个体化适应状态
        self.personal_profile = None   # PersonalProfile（纯逻辑对象）
        self.effective = {}            # 有效个体化参数 {param_key: value}
        self.sensitivity = "standard"  # 识别灵敏度档位（默认与 _set_sensitivity 一致）
        self.miss_tolerance = MISS_TOLERANCE_SEC

    # ---------- 对外接口 ----------
    @staticmethod
    def _voice_on(voice_enabled, prompt_level):
        """语音播报开关：未显式指定时，仅「语音提示」及以上等级自动播报。

        提示等级描述的是孩子需要多少辅助，不是语音开关；家长可通过
        voice_enabled 明确覆盖（例如 0 级也想要鼓励语音）。
        """
        if voice_enabled is None:
            return (prompt_level or 0) >= 2
        if isinstance(voice_enabled, str):
            return voice_enabled.lower() in ("1", "true", "yes", "on")
        return bool(voice_enabled)

    def _set_sensitivity(self, sensitivity):
        key = sensitivity if sensitivity in SENSITIVITY else "standard"
        self.sensitivity = key
        self.miss_tolerance = SENSITIVITY[key]["miss_tol"]
        return key

    @staticmethod
    def _sanitize_hold_sec(hold_sec):
        """hold_sec 极端输入兜底：非法/非正数回退默认值，超过上限截断。"""
        try:
            value = float(hold_sec)
        except (TypeError, ValueError):
            return DEFAULT_HOLD_SEC
        if not math.isfinite(value) or value <= 0:
            return DEFAULT_HOLD_SEC
        return min(value, MAX_HOLD_SEC)

    def _note_recognition_error(self, stage, exc):
        """识别异常不静默吞掉：记日志 + 写入状态，供前端展示。"""
        logger.exception("识别异常（%s）", stage)
        self.error = f"{stage}异常: {exc}"
        self.message = self.error

    def _claim_session_finish(self, session_id):
        """session 级结束幂等：同一 session 只允许写一次结束结果。"""
        with self._lock:
            key = session_id if session_id is not None else "__no_session__"
            if key in self._finished_sessions:
                return False
            self._finished_sessions.add(key)
            return True

    def _claim_plan_finish(self):
        with self._lock:
            if self._plan_finished:
                return False
            self._plan_finished = True
            return True

    @staticmethod
    def _thread_alive(thread):
        return thread is not None and thread.is_alive()

    def start(self, task_id, child_id=None, scene_id=None, prompt_level=0,
              hold_sec=DEFAULT_HOLD_SEC, voice_enabled=None, sensitivity=None):
        with self._lock:
            if self.state in ("running", "paused") or self._thread_alive(self.thread):
                return {"ok": False, "msg": "已有训练在进行中，请先结束"}
            tts.set_enabled(self._voice_on(voice_enabled, prompt_level))
            self._set_sensitivity(sensitivity)
            self.error = None
            self._plan_finished = False
            self.plan_mode = False

            task = crud.get_task_by_task_id(task_id)
            if task is None:
                return {"ok": False, "msg": f"任务 {task_id} 不存在"}

            cam_ok = camera.start()
            if not cam_ok["ok"]:
                return {"ok": False, "msg": cam_ok["msg"]}

            children = crud.list_children()
            if child_id is None and children:
                child_id = children[0].id
            if scene_id is None:
                scenes = crud.list_scenes()
                if scenes:
                    scene_id = scenes[0].id
            self.child_id = child_id

            session_code = uuid.uuid4().hex[:16]
            session = crud.create_session(session_code, child_id, task.id,
                                          scene_id, prompt_level)
            try:
                camera.start_recording(session_code)
            except Exception as e:
                logger.exception("启动训练录制失败")
                self.error = f"录制启动失败: {e}"
            self.session_id = session.id
            self.session_code = session_code
            self.task = task
            self.task_params = task.params or {}
            self.hold_sec = self._sanitize_hold_sec(hold_sec)
            self.state = "running"
            self.message = f"开始训练：{task.name}"
            self.detected_now = False
            self.hold_start = None
            self.skill = None
            self.current_step = None
            self.completed_steps = []
            self._load_personalization()
            self._stop_flag.clear()
            self._pause_flag.clear()

            # skill 任务：加载 YOLO 模型并初始化 FSM
            if task.type == "skill":
                target = self.task_params.get("target", "bottle")
                containers = list(self.task_params.get(
                    "containers", ["book", "cup", "remote", "bowl"]))
                # 自动纳入已训练的家庭自定义模型（custom_<name>.pt -> name）
                # 作为放置目标候选，训练完成即可用，无需手动改配置
                for _cls in _custom_model_classes():
                    if _cls not in containers:
                        containers.append(_cls)
                self.skill = {
                    "fsm": BehaviorFSM(
                        timeout_scale=self.effective.get("hold_sec_scale", 1.0)),
                    "inter": None,
                    "target": target,
                    "containers": containers,
                    "started": False,
                    "prev_completed": set(),
                    "prev_uncertain": 0,
                    "uncertainty_count": 0,
                }

            target = (self._run_skill if task.type == "skill"
                      else self._run_action_thread)
            self.thread = threading.Thread(target=target, daemon=True)
            self.thread.start()

            # 语音播报指令（异步，不阻塞）；家长录音存在时优先播录音
            if task.type == "skill":
                tts.speak("我们开始啦，先找到目标玩具哦", key="start")
            else:
                tts.speak(f"我们开始啦，来做{task.name}吧", key="start")

            return {"ok": True, "msg": self.message,
                    "session_id": self.session_id,
                    "session_code": session_code}

    def start_plan(self, task_ids, child_id=None, scene_id=None, prompt_level=0,
                   hold_sec=DEFAULT_HOLD_SEC, reps=None, voice_enabled=None,
                   sensitivity=None):
        """方案模式：依次连续训练多个动作，练完一个自动进入下一个。

        reps：每个动作要练的轮次（与 task_ids 等长；缺省每动作 1 轮）。
        语音按「第几个动作 · 第几轮」逐轮播报，无需家长手动选动作。
        """
        with self._lock:
            if self.state in ("running", "paused") or self._thread_alive(self.thread):
                return {"ok": False, "msg": "已有训练在进行中，请先结束"}
            tts.set_enabled(self._voice_on(voice_enabled, prompt_level))
            self._set_sensitivity(sensitivity)
            self.error = None
            self._plan_finished = False

            tasks = []
            for tid in task_ids:
                t = crud.get_task_by_task_id(tid)
                if t is None:
                    return {"ok": False, "msg": f"任务 {tid} 不存在"}
                tasks.append(t)
            if not tasks:
                return {"ok": False, "msg": "训练方案为空"}

            rep_list = []
            for i in range(len(tasks)):
                n = 1
                if reps and i < len(reps):
                    try:
                        n = max(1, min(10, int(reps[i])))
                    except (TypeError, ValueError):
                        n = 1
                rep_list.append(n)

            cam_ok = camera.start()
            if not cam_ok["ok"]:
                return {"ok": False, "msg": cam_ok["msg"]}

            children = crud.list_children()
            if child_id is None and children:
                child_id = children[0].id
            if scene_id is None:
                scenes = crud.list_scenes()
                if scenes:
                    scene_id = scenes[0].id
            self.child_id = child_id

            self.plan_mode = True
            self.plan_tasks = [t.task_id for t in tasks]
            self.plan_reps = rep_list
            self.plan_total = sum(rep_list)  # 总轮次（用于状态展示）
            self.plan_index = 0
            self.plan_results = []
            self.plan_child_id = child_id
            self.plan_scene_id = scene_id
            self.plan_prompt_level = prompt_level
            self.plan_hold_sec = self._sanitize_hold_sec(hold_sec)
            self.state = "running"
            self.message = f"开始训练方案（共 {len(tasks)} 个动作）"
            self._stop_flag.clear()
            self._pause_flag.clear()

            self.thread = threading.Thread(target=self._run_plan_thread,
                                           daemon=True)
            self.thread.start()

            tts.speak(f"今天有 {len(tasks)} 个小任务，共 {self.plan_total} 轮，我们开始吧", key="start")
            return {"ok": True, "msg": self.message,
                    "plan_total": self.plan_total, "plan_tasks": len(tasks)}

    def _run_plan(self):
        round_no = 0
        for i, tid in enumerate(self.plan_tasks):
            if self._stop_flag.is_set():
                break
            task = crud.get_task_by_task_id(tid)
            if task is None:
                self.plan_results.append({"task_id": tid, "completed": False})
                continue
            reps = self.plan_reps[i] if i < len(self.plan_reps) else 1
            for r in range(reps):
                if self._stop_flag.is_set():
                    break
                self.plan_index = i
                round_no += 1
                if not self._setup_single(task, self.plan_child_id,
                                          self.plan_scene_id,
                                          self.plan_prompt_level,
                                          self.plan_hold_sec):
                    break  # stop() 已置位：旧线程不得继续开新会话
                if reps > 1:
                    tts.speak(f"第 {i + 1} 个动作，{task.name}，第 {r + 1} 轮，共 {reps} 轮，准备好咯", key="next")
                else:
                    tts.speak(f"第 {i + 1} 个，{task.name}，准备好咯", key="next")
                self.message = f"训练方案：第 {i+1}/{len(self.plan_tasks)} 个动作 · 第 {r+1}/{reps} 轮"
                # 单个动作：练到完成（或中途被停止）
                ok = self._run_action()
                self.plan_results.append({"task_id": tid, "completed": ok,
                                          "round": r + 1})
                if ok and r + 1 < reps:
                    tts.speak("做得好，我们再来一次", key="retry")
        if not self._stop_flag.is_set():
            self._finish_plan()

    def _finish_plan(self, completed=True):
        if not self._claim_plan_finish():
            return  # stop() 与工作线程重复调用时只落库一次
        with self._lock:
            done_count = sum(1 for r in self.plan_results if r["completed"])
            self.state = "done" if completed else "aborted"
            self.message = f"训练方案完成：{done_count}/{len(self.plan_results)} 轮完成（共 {len(self.plan_tasks)} 个动作）"
            results = list(self.plan_results)
            events.add(make_event("plan_finished", self.message, time.time(),
                                  details={"results": results}))
            tts.speak(f"今天的训练结束啦，完成了 {done_count} 个动作，真棒！", key="finish")
            self.plan_mode = False
        # 方案模式：每个动作是一个独立 session，已在 _finish 中各自生成报告

    def _setup_single(self, task, child_id, scene_id, prompt_level, hold_sec):
        """为单个动作创建 session 并初始化状态（单任务模式与方案模式共用）。

        返回 False 表示 stop() 已请求中止，调用方应停止继续开新会话。
        """
        with self._lock:
            if self._stop_flag.is_set():
                return False
        session_code = uuid.uuid4().hex[:16]
        session = crud.create_session(session_code, child_id, task.id,
                                      scene_id, prompt_level)
        try:
            camera.start_recording(session_code)
        except Exception as e:
            logger.exception("方案单轮录制启动失败")
            self.error = f"录制启动失败: {e}"
        with self._lock:
            if self._stop_flag.is_set():
                crud.update_session(session.id, status="aborted",
                                    end_time=datetime.datetime.now())
                return False
            self.session_id = session.id
            self.session_code = session_code
            self.child_id = child_id
            self.task = task
            self.task_params = task.params or {}
            self.hold_sec = self._sanitize_hold_sec(hold_sec)
            self.message = f"开始训练：{task.name}"
            self.detected_now = False
            self.hold_start = None
            self.skill = None
            self.current_step = None
            self.completed_steps = []
            self._load_personalization()

            if task.type == "skill":
                target = self.task_params.get("target", "bottle")
                containers = list(self.task_params.get(
                    "containers", ["book", "cup", "remote", "bowl"]))
                # 自动纳入已训练的家庭自定义模型（custom_<name>.pt -> name）
                # 作为放置目标候选，训练完成即可用，无需手动改配置
                for _cls in _custom_model_classes():
                    if _cls not in containers:
                        containers.append(_cls)
                self.skill = {
                    "fsm": BehaviorFSM(
                        timeout_scale=self.effective.get("hold_sec_scale", 1.0)),
                    "inter": None,
                    "target": target,
                    "containers": containers,
                    "started": False,
                    "prev_completed": set(),
                    "prev_uncertain": 0,
                    "uncertainty_count": 0,
                }
        return True

    def _load_personalization(self):
        """从数据库加载当前孩子×任务的个体化档案，计算有效参数。

        数据不足或加载失败时退化为「固定标准」（effective 为空），
        个体化只会在多次训练 + 人工审核积累足够样本后才生效。
        """
        self.personal_profile = None
        self.effective = {}
        if not self.session_id:
            return
        try:
            s = crud.get_session(self.session_id)
            if not s or s.child_id is None or s.task_id is None:
                return
            rows = crud.list_personal_profiles(child_id=s.child_id,
                                               task_id=s.task_id)
            if not rows:
                return
            profile = PersonalProfile(s.child_id, s.task_id)
            for r in rows:
                profile.set_slot(r.param_key, r.samples, r.reviews)
            self.personal_profile = profile
            self.effective = effective_params(profile)
        except Exception as e:  # 个体化失败不阻断训练
            self.personal_profile = None
            self.effective = {}
            print(f"[个体化] 档案加载失败，回退固定标准: {e}")

    def _record_personalization(self, completed, elapsed):
        """训练结束时把本次观察写回个体化档案（逐步建立参考范围）。

        仅在「完成」时记录完成用时，作为 hold_sec_scale 的观察样本：
        observed = 完成总用时 / 基准保持时长（越大=动作越慢）。
        初期样本处于 pending 不生效，多次后才收敛为有效缩放系数。
        """
        if not self.personal_profile or not completed:
            return
        try:
            base = max(self.hold_sec, 0.5)
            observed = elapsed / base
            # 钳制到 hold_sec_scale 的合理区间，避免偶发长时间磨蹭污染参考范围
            observed = min(max(observed, 0.5), 4.0)
            self.personal_profile.record("hold_sec_scale", round(observed, 3))
            crud.sync_personal_profile_from_logic(self.personal_profile)
        except Exception as e:
            print(f"[个体化] 观察写回失败: {e}")

    def pause(self):
        with self._lock:
            if self.state != "running":
                return {"ok": False, "msg": "当前没有可暂停的训练"}
            self._pause_flag.set()
            self.state = "paused"
            if self.session_id:
                crud.update_session(self.session_id, status="paused")
            self.message = "训练已暂停"
            return {"ok": True, "msg": self.message}

    def resume(self):
        with self._lock:
            if self.state != "paused":
                return {"ok": False, "msg": "当前没有处于暂停的训练"}
            self._pause_flag.clear()
            self.state = "running"
            if self.session_id:
                crud.update_session(self.session_id, status="running")
            self.message = "训练已恢复"
            return {"ok": True, "msg": self.message}

    def stop(self):
        with self._lock:
            if self.state not in ("running", "paused"):
                return {"ok": False, "msg": "当前没有进行中的训练"}
            self._stop_flag.set()
            self._pause_flag.clear()  # 暂停中停止时也要让工作线程立即退出
            # 立即对外可见，避免工作线程收敛较慢时前端仍显示训练中
            self.state = "aborted"
            self.message = "训练已结束，正在保存结果"
            thread = self.thread
        # 等待工作线程收敛；超时不清除引用，避免旧线程与新会话共用 self.thread
        if thread is not None:
            thread.join(timeout=1.0)
        with self._lock:
            if thread is None or not thread.is_alive():
                self.thread = None
            if self.plan_mode:
                # 方案停止时先收敛当前轮 session，再结束方案
                self._finish(completed=False)
                self._finish_plan(completed=False)
            elif self.task and self.task.type == "skill":
                self._finish_skill(completed=False)
            else:
                self._finish(completed=False)
            # 训练结束必须释放摄像头，否则一直占用（影响下次启动与别的程序）
            camera_status = camera.stop()
        self._device_feedback(False)  # P2-16：训练状态结束时熄灭 LED
        return {"ok": True, "msg": "训练已结束", "camera": camera_status}

    def status(self):
        cam_status = camera.status()
        with self._lock:
            containers = None
            if self.task and self.task.type == "skill" and self.skill:
                containers = list(self.skill["containers"])
            return {
                "state": self.state,
                "session_id": self.session_id,
                "session_code": self.session_code,
                "child_id": self.child_id,
                "task_name": self.task.name if self.task else None,
                "task_type": self.task.type if self.task else None,
                "target_action": (self.task_params.get("action_id")
                                  if self.task_params else None),
                "target_object": (self.task_params.get("target")
                                  if self.task_params else None),
                "containers": containers,
                "custom_models": _custom_model_classes(),
                "detected_now": self.detected_now,
                "current_action": self.current_action,
                "current_step": self.current_step,
                "current_interaction": self.current_interaction,
                "completed_steps": list(self.completed_steps),
                "message": self.message,
                "error": self.error,
                "voice_enabled": tts.is_enabled(),
                "sensitivity": self.sensitivity,
                "plan_mode": self.plan_mode,
                "plan_index": self.plan_index,
                "plan_total": self.plan_total,
                "plan_tasks": list(self.plan_tasks),
                "plan_results": list(self.plan_results),
                "events": events.recent(20),
                "camera": cam_status,
            }

    def _make_action_tracker(self, target_action):
        """按灵敏度档位 + 个体化参数构造动作检测器（两端共用同一套规则）。"""
        cfg = SENSITIVITY.get(self.sensitivity, SENSITIVITY["standard"])
        actions = action_engine.load_actions()
        if cfg["visibility"] is not None:
            actions = [dict(a, min_visibility=cfg["visibility"]) for a in actions]
        target_set = {target_action} if target_action else None
        return action_engine.ActionTracker(
            actions=actions,
            amplitude_scale=(self.effective.get("amplitude_scale", 1.0)
                             * cfg["amplitude"]),
            speed_scale=self.effective.get("speed_scale", 1.0),
            allowed=target_set,
            protect=target_set,
            stable_frames=cfg["stable"],
            min_score=cfg["min_score"],
            smooth_threshold=cfg["smooth"],
        )

    # ---------- 动作类任务 ----------
    def _run_action_thread(self):
        """动作任务线程入口：异常也收敛状态并释放摄像头。"""
        try:
            self._run_action()
        except Exception as e:
            self._note_recognition_error("动作训练线程", e)
            self._finish(completed=False)
        finally:
            camera.stop()

    def _run_plan_thread(self):
        """方案线程入口：异常收敛当前 session 与方案状态并释放摄像头。"""
        try:
            self._run_plan()
        except Exception as e:
            self._note_recognition_error("方案训练线程", e)
            self._finish(completed=False)
            self._finish_plan(completed=False)
        finally:
            camera.stop()

    def _run_action(self):
        """训练单个动作直到完成或停止，返回是否完成（供方案模式循环调用）。"""
        # ---- 个体化适应：惯用手镜像 + 保持时长/幅度/速度缩放 ----
        orig_action = self.task_params.get("action_id")
        hand = self.effective.get("preferred_hand", "unknown")
        target_action = adapt_action_for_hand(orig_action, hand)
        hold_scale = self.effective.get("hold_sec_scale", 1.0)
        effective_hold = scale_threshold(self.hold_sec, hold_scale)
        if target_action != orig_action:
            self.message = (f"开始训练：{self.task.name}"
                            f"（个体化：{orig_action}→{target_action}）")
        instant = target_action in INSTANT_ACTIONS
        # 拍手/挥手是瞬时动作：不套用长按 hold，否则一次快动作无法完成
        if instant:
            effective_hold = min(effective_hold, INSTANT_HOLD_SEC)
        # allowed 白名单只检测目标动作；clap 的骤降防伪由 ActionTracker 保留。
        tracker = self._make_action_tracker(target_action)
        miss_since = None  # 最近一次 miss 的起始时间（用于抖动容差）
        diag_last = 0.0    # 诊断日志节流：最多每 0.5s 记录一条
        self.action_frames = 0      # 每个动作重新统计命中率（置信度）
        self.action_hits = 0
        self.action_score_sum = 0.0  # 连续置信度累计（规则裕量）
        self.action_score_frames = 0
        last_frame_id = None
        while not self._stop_flag.is_set():
            if self._pause_flag.is_set():
                if self._stop_flag.is_set():
                    break
                time.sleep(0.1)
                continue
            try:
                det = camera.get_detection()
            except Exception as e:
                self._note_recognition_error("读取识别结果", e)
                time.sleep(0.1)
                continue
            # 轮询比摄像头快时，同一帧只消费一次，避免命中率/保持时长被重复累计
            if det["frame_id"] == last_frame_id:
                time.sleep(0.01)
                continue
            last_frame_id = det["frame_id"]
            hands = det["hands"]
            smoothed, raw = det["lms"], det["raw"]
            now = time.time()
            lms = raw if instant else smoothed
            if not lms:
                self.detected_now = False
                self.hold_start = None
                miss_since = now
                time.sleep(0.05)
                continue
            try:
                hits = tracker.detect(lms, now, hands=hands,
                                      frame_id=det["frame_id"])
            except Exception as e:
                self._note_recognition_error("动作识别", e)
                hits = []
            self.current_action = hits[0] if hits else None
            hit = target_action in hits
            self.action_frames += 1
            if hit:
                self.action_hits += 1
                sc = tracker.last_scores.get(target_action)
                if sc is not None:
                    self.action_score_sum += float(sc)
                    self.action_score_frames += 1
            if hit:
                self.detected_now = True
                miss_since = None
                if self.hold_start is None:
                    self.hold_start = now
                    # 命中即正向反馈：画面提示 + 一句鼓励（每次保持只播一次）
                    self.message = f"做对了！保持 {effective_hold:.1f} 秒"
                    tts.speak("做对了，保持住", key="hold")
                if now - self.hold_start >= effective_hold:
                    self._finish(completed=True)
                    return True
            else:
                self.detected_now = False
                # 诊断日志：记录未满足条件与各关键点可见度，便于量化调阈值
                if now - diag_last >= 0.5:
                    diag_last = now
                    act = action_engine.find_action(target_action,
                                                    tracker.actions)
                    diag = action_engine.explain_miss(
                        lms, act, tracker.amplitude_scale, hands)
                    _log_action_miss(det["frame_id"], target_action, diag,
                                     tracker.amplitude_scale)
                # 容差：短暂 miss 不重置计时，只有连续 miss 超过档位容差才重新计时
                if miss_since is None:
                    miss_since = now
                elif now - miss_since > self.miss_tolerance:
                    self.hold_start = None
                    miss_since = now
            time.sleep(0.05)
        return False

    # ---------- 生活技能类（多步骤）任务 ----------
    def _run_skill(self):
        """技能任务线程入口：任何异常都收敛状态并释放摄像头。"""
        try:
            self._run_skill_inner()
        except Exception as e:
            self._note_recognition_error("技能任务", e)
            if self.state in ("running", "paused"):
                self._finish_skill(completed=False)
        finally:
            if not self.plan_mode:
                camera.stop()

    def _run_skill_inner(self):
        import object_detector  # 延迟加载 ultralytics（较重），仅 skill 任务触发
        try:
            object_detector.load_model()
        except Exception as e:
            self._note_recognition_error("YOLO 模型加载", e)
            self._finish_skill(completed=False)
            return
        skill = self.skill
        object_detector.reset_tracking()  # 新训练重新编号，避免沿用上次 ID
        # 家庭个性化：加载目标物/放置目标对应的自定义模型（可多个并存）
        for _cname in list(skill["containers"]) + [skill["target"]]:
            if object_detector.has_custom_model(_cname):
                if object_detector.load_custom_model(_cname):
                    print(f"[skill] 已加载家庭自定义模型: {_cname}")
        fsm = skill["fsm"]
        last_frame_id = None
        while not self._stop_flag.is_set():
            if self._pause_flag.is_set():
                if self._stop_flag.is_set():
                    break
                time.sleep(0.1)
                continue

            try:
                det = camera.get_detection()
            except Exception as e:
                self._note_recognition_error("读取识别结果", e)
                time.sleep(0.1)
                continue
            if det["frame_id"] == last_frame_id:
                time.sleep(0.01)
                continue
            last_frame_id = det["frame_id"]
            frame = camera.get_raw_frame()
            now = time.time()
            if frame is None:
                time.sleep(0.05)
                continue
            fh, fw = frame.shape[:2]

            # YOLO 物品检测
            try:
                detections = object_detector.track_objects(frame, conf=0.35)
            except Exception as e:
                self._note_recognition_error("物品检测", e)
                detections = []

            # 组装 World：玩具 / 收纳盒（归一化坐标）
            # 注意：不要覆盖摄像头检测字典 det，后面还要用 det["raw"]/["hands"]
            toy = cont = None
            for obj_det in detections:
                if obj_det["name"] == skill["target"] and toy is None:
                    toy = self._norm_det(obj_det, fw, fh)
                elif obj_det["name"] in skill["containers"] and cont is None:
                    cont = self._norm_det(obj_det, fw, fh)

            # 人-物交互状态
            interaction = "uncertain"
            raw_lms = det["raw"]
            if raw_lms is not None:
                if skill["inter"] is None:
                    # 个体化：传入孩子惯用手，优先追踪该手
                    skill["inter"] = InteractionDetector(
                        skill["target"], fw, fh,
                        preferred_hand=self.effective.get(
                            "preferred_hand", "unknown"))
                interaction, _ev, _ch = skill["inter"].update(
                    raw_lms, detections, now, hands=det["hands"])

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

            self._record_skill_events(st, now)

            if st["status"] == "done":
                self._finish_skill(completed=True)
                return
            time.sleep(0.03)

    def _record_skill_events(self, st, now):
        skill = self.skill
        cur = set(st["completed_steps"])
        for step in cur - skill["prev_completed"]:
            step_conf = (getattr(skill["inter"], "confidence", 0.0)
                         if skill.get("inter") else 0.0)
            events.add(make_event(
                "step_completed", STEP_NAMES_CN.get(step, step), now,
                task_step=step, confidence=round(step_conf, 3),
                session_id=self.session_id))
            # 语音播报：完成当前步骤 + 提示下一步
            cn = STEP_NAMES_CN.get(step, step)
            nxt = STEP_NAMES_CN.get(_NEXT_STEP.get(step))
            if nxt:
                tts.speak(f"做得好，{cn}完成啦，接下来{nxt}", key="praise")
            else:
                tts.speak(f"做得好，{cn}完成啦", key="praise")
        skill["prev_completed"] = cur

        unc = st.get("uncertain_events") or []
        if len(unc) > skill["prev_uncertain"]:
            for _t, etype, detail in unc[skill["prev_uncertain"]:]:
                events.add(make_event(
                    "uncertainty", str(etype), _t,
                    task_step=st["current_step"], session_id=self.session_id,
                    details={"detail": str(detail)}))
            skill["uncertainty_count"] = (
                skill.get("uncertainty_count", 0) + len(unc) - skill["prev_uncertain"])
            skill["prev_uncertain"] = len(unc)

    @staticmethod
    def _norm_det(det, w, h):
        x1, y1, x2, y2 = det["bbox"]
        return {"name": det["name"],
                "bbox": (x1 / w, y1 / h, x2 / w, y2 / h),
                "center": (det["center"][0] / w, det["center"][1] / h),
                "confidence": det["confidence"],
                "track_id": det.get("track_id")}

    # ---------- 结束 ----------
    def _finish(self, completed):
        if not self._claim_session_finish(self.session_id):
            return  # stop() 与工作线程重复调用时只写一次库
        with self._lock:
            action_state = "done" if completed else "aborted"
            if self.plan_mode:
                # 方案模式：单个动作结束但方案仍在进行；若已请求停止则保持中止态
                self.state = "aborted" if self._stop_flag.is_set() else "running"
            else:
                self.state = action_state
            # 置信度 = 命中率 × 规则裕量（连续分数），而非恒 1.0/0.0。
            # 刚过阈值只给约 0.5，越充分越接近 1；命中率低时仍保持低置信。
            hit_rate = (self.action_hits / self.action_frames
                        if self.action_frames > 0 else (1.0 if completed else 0.0))
            margin = (self.action_score_sum / self.action_score_frames
                      if self.action_score_frames > 0 else 1.0)
            conf = round(max(0.0, min(1.0, hit_rate * margin)), 3)
            uncertain = False
            if self.session_id:
                s = crud.get_session(self.session_id)
                elapsed = 0.0
                if s and s.start_time:
                    elapsed = (datetime.datetime.now()
                               - s.start_time).total_seconds()
                # 不确定态（P0-6）：命中率介于"明确失败"与"明确完成"之间、
                # 或中途被主动停止时，标记 uncertain 交人工复核。
                uncertain = ((not completed and conf >= 0.35) or
                             (not completed and self._stop_flag.is_set()))
                reason = None
                if uncertain:
                    reason = ("识别命中率中等，无法明确判定"
                              if conf >= 0.35 else "训练被主动中止，结果待确认")
                final_status = "uncertain" if uncertain else action_state
                video_path = None
                try:
                    rec = camera.stop_recording()
                    if rec:
                        video_path = os.path.relpath(rec["path"], ROOT).replace(
                            "\\", "/")
                except Exception as e:
                    logger.exception("结束训练录制失败")
                    self.error = f"录制结束失败: {e}"
                crud.update_session(
                    self.session_id, status=final_status, completed=completed,
                    end_time=datetime.datetime.now(),
                    elapsed_sec=round(elapsed, 1), video_path=video_path,
                    uncertainty_count=1 if uncertain else 0)
                crud.add_action_record(
                    self.session_id,
                    step_name=self.task.name if self.task else None,
                    action_id=(self.task_params.get("action_id")
                               if self.task_params else None),
                    detected=completed, confidence=round(conf, 3))
                # 写 AI 原始识别结果（与人工确认 manual_review 分开，不被覆盖）
                crud.add_vision_record(
                    self.session_id,
                    raw_result={"action_id": self.task_params.get("action_id"),
                                "completed": completed, "status": final_status},
                    confidence=round(conf, 3),
                    uncertainty=uncertain,
                    uncertainty_reason=reason)
                # 个体化适应：把本次完成用时写回档案（逐步建立参考范围）
                self._record_personalization(completed, elapsed)
            events.add(make_event("action_detected",
                                  self.task.name if self.task else "动作",
                                  time.time(), session_id=self.session_id,
                                  confidence=round(conf, 3),
                                  details={"action_id": self.task_params.get("action_id"),
                                           "completed": completed}))
            events.add(make_event("task_finished", self.message, time.time(),
                                  session_id=self.session_id,
                                  details={"completed": completed}))
            self.message = "训练完成" if completed else (
                "识别结果不确定，请到确认页复核" if uncertain else "训练已结束")
            if completed:
                tts.speak("太棒啦，任务完成咯！", key="praise")
                self._device_feedback(True)
            elif uncertain:
                tts.speak("这次没看清楚，请家长核对一下哦", key="uncertain")
                self._device_feedback(False)
            else:
                self._device_feedback(False)
            # 每场训练生成一份当日全新报告（落库快照，重复调用不会覆盖）
            if self.session_id:
                self._generate_report()

    def _generate_report(self):
        try:
            from services.professional_report import generate_and_save
            generate_and_save(self.session_id)
        except Exception as e:
            print(f"[report] 自动生成报告失败: {e}")

    def _device_feedback(self, success):
        """P2：把硬件反馈与训练结果关联（未连接时优雅降级，不影响训练）。"""
        try:
            from services import device_service
            if success:
                device_service.set_led(True)
                device_service.buzz(300)
            else:
                device_service.set_led(False)
        except Exception:
            pass

    def _finish_skill(self, completed):
        if not self._claim_session_finish(self.session_id):
            return  # stop() 与技能线程重复调用时只写一次库
        with self._lock:
            self.state = "done" if completed else "aborted"
            if self.session_id:
                s = crud.get_session(self.session_id)
                elapsed = 0.0
                if s and s.start_time:
                    elapsed = (datetime.datetime.now()
                               - s.start_time).total_seconds()
                video_path = None
                try:
                    rec = camera.stop_recording()
                    if rec:
                        video_path = os.path.relpath(
                            rec["path"], ROOT).replace("\\", "/")
                except Exception as e:
                    logger.exception("技能训练录制结束失败")
                    self.error = f"录制结束失败: {e}"
                uncertainty_count = int(
                    (self.skill or {}).get("uncertainty_count", 0))
                crud.update_session(
                    self.session_id, status=self.state, completed=completed,
                    end_time=datetime.datetime.now(),
                    elapsed_sec=round(elapsed, 1), video_path=video_path,
                    uncertainty_count=uncertainty_count)
                step_conf = (getattr(self.skill["inter"], "confidence", 0.0)
                             if self.skill and self.skill.get("inter") else 0.0)
                for i, step in enumerate(self.completed_steps):
                    crud.add_action_record(
                        self.session_id, step_order=i,
                        step_name=STEP_NAMES_CN.get(step, step),
                        action_id=step, detected=True,
                        confidence=round(step_conf, 3))
            events.add(make_event(
                "task_finished", self.task.name if self.task else "",
                time.time(), session_id=self.session_id,
                details={"completed": completed,
                         "steps": list(self.completed_steps)}))
            self.message = "训练完成" if completed else "训练已结束"
            if completed:
                tts.speak("太棒啦，任务完成咯！", key="praise")
                self._device_feedback(True)
            else:
                self._device_feedback(False)
            if self.session_id:
                self._generate_report()


# 全局单例
training = TrainingService()
