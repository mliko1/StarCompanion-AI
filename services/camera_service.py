# -*- coding: utf-8 -*-
"""统一摄像头服务（全局单例，整个系统只开一次摄像头）。

解决问题：原 vision/*.py 每个脚本各自 cv2.VideoCapture，导致
多模块重复开摄像头、占用冲突、线程阻塞。本服务集中管理。

设计：
- 后台线程循环读帧 + MediaPipe 姿态识别，接口只读取最新帧/关键点，不阻塞。
- 打开失败回退 MSMF；stop 时正确释放摄像头与模型。
"""

import logging
import os
import sys
import threading
import time
from collections import OrderedDict
from functools import partial

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VISION_DIR = os.path.join(ROOT, "vision")
if VISION_DIR not in sys.path:
    sys.path.insert(0, VISION_DIR)

from pose_utils import (  # noqa: E402
    AdaptiveLandmarkSmoother, POSE_CONNECTIONS_DISPLAY, associate_hands,
    draw_pos, point_reliable, select_primary_pose,
)

logger = logging.getLogger(__name__)

# 注意：MediaPipe 底层无法打开含中文的绝对路径，必须用相对路径
# （配合 start() 里的 os.chdir(ROOT) 保证相对路径正确解析）。
MODEL_PATH = os.path.join("vision", "models", "pose_landmarker_full.task")
HAND_MODEL_PATH = os.path.join("vision", "models", "hand_landmarker.task")

SMOOTH_ALPHA = 0.35
# 更高输入分辨率让远处/小个头儿童的关键点更清晰；CPU 上 960x720 是精度与帧率的平衡点
CAPTURE_WIDTH = 960
CAPTURE_HEIGHT = 720
MAX_ALIGN_FRAMES = 8  # 姿态/手部按帧号对齐时最多保留几帧历史
MAX_HAND_ALIGN_MS = 200  # 手部与姿态回调最大时间差，超出不关联


class CameraService:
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
        self.cap = None
        self.running = False
        self.thread = None
        self._lifecycle_lock = threading.RLock()  # start/stop 与会话代际
        self.frame_lock = threading.RLock()       # 帧与录制状态
        self.cache_lock = threading.RLock()       # 关键点缓存/帧序号/状态统一锁
        self._record_lock = threading.RLock()     # 录制写入与 writer 释放互斥
        self._session_gen = 0                     # 会话代际，阻止旧异步回调污染新会话
        self.latest_frame = None      # BGR 镜像帧（网页显示用）
        self.raw_frame = None         # BGR 原始帧（识别用，保证左右手正确）
        self.smoothed_lms = None      # 平滑关键点（持续动作用）
        self.raw_lms = None           # 原始关键点（拍手等快动作用）
        self.hand_landmarks = {}      # {'L': [21点], 'R': [21点]}，与 pose 帧号对齐
        # 自适应平滑：慢动作更稳、快动作跟得上；出画/低置信关键点锁定不更新
        self.smoother = AdaptiveLandmarkSmoother(alpha=SMOOTH_ALPHA,
                                                 min_visibility=0.3)
        self._last_raw_lms = None   # 多人锁定用上一帧目标姿态
        self._last_ts_ms = None     # 自适应平滑所需帧间隔
        self._mp_ts_ms = 0          # MediaPipe detect_async 严格单调时间戳
        self.landmarker = None
        self.hand_landmarker = None
        self.frame_seq = 0            # 每读一帧自增，供上层去重（同一帧只消费一次）
        self._frame_ts = {}           # ts_ms -> frame_seq
        self._pose_cache = OrderedDict()
        self._hand_cache = OrderedDict()
        self.fps = 0.0
        self.error = None
        self._t_last = time.monotonic()
        # 训练片段录制（人工确认回放用）
        self._writer = None
        self._record_path = None
        self._record_frames = 0
        self._record_size = None      # (w, h)，按实际帧尺寸创建 writer

    # ---------- MediaPipe 异步回调 ----------
    def _reset_session_state(self):
        """清空一会话的全部时序状态，避免上一场训练残留污染新会话。"""
        with self.cache_lock:
            self.latest_frame = None
            self.raw_frame = None
            self.smoothed_lms = None
            self.raw_lms = None
            self.hand_landmarks = {}
            self._last_raw_lms = None
            self._last_ts_ms = None
            self.frame_seq = 0
            self._frame_ts.clear()
            self._pose_cache.clear()
            self._hand_cache.clear()
            self.fps = 0.0
            self.error = None
            self._t_last = time.monotonic()
            self.smoother.reset()

    def _cache(self, cache, ts_ms, value):
        # 调用方需持有 cache_lock
        cache[ts_ms] = value
        while len(cache) > MAX_ALIGN_FRAMES:
            cache.popitem(last=False)

    def _valid_generation(self, generation):
        return (generation == self._session_gen and self.running)

    def _on_result(self, result, _image, ts_ms, generation=None):
        if not self._valid_generation(generation):
            return  # 旧 landmarker 异步关闭期间的回调直接丢弃
        try:
            with self.cache_lock:
                value = None
                if result.pose_landmarks:
                    # 多人场景锁定同一个目标：最大、最居中、与上一帧连续的人体
                    chosen = select_primary_pose(result.pose_landmarks,
                                                 self._last_raw_lms)
                    if chosen is not None:
                        dt = ((ts_ms - self._last_ts_ms) / 1000.0
                              if self._last_ts_ms else 1.0 / 30.0)
                        dt = min(max(dt, 1.0 / 120.0), 0.2)
                        smoothed = self.smoother.update(chosen, dt=dt)
                        value = (chosen, smoothed)
                        self._last_raw_lms = chosen
                        self._last_ts_ms = ts_ms
                        self.raw_lms, self.smoothed_lms = value
                self._cache(self._pose_cache, ts_ms, value)
        except Exception as e:
            logger.exception("姿态识别回调异常")
            with self.cache_lock:
                self.error = f"姿态识别异常: {e}"

    def _on_hand_result(self, result, _image, ts_ms, generation=None):
        """缓存手部 21 点与标签；左右手会在 get_detection 里按手腕几何关联。"""
        if not self._valid_generation(generation):
            return
        try:
            hands = []
            if result.hand_landmarks:
                for i, lms in enumerate(result.hand_landmarks):
                    label = "unknown"
                    if result.handedness and i < len(result.handedness):
                        cats = result.handedness[i]
                        if cats:
                            label = cats[0].category_name
                    hands.append((lms, label))
            with self.cache_lock:
                self._cache(self._hand_cache, ts_ms, hands)
        except Exception as e:
            logger.exception("手部识别回调异常")
            with self.cache_lock:
                self.error = f"手部识别异常: {e}"

    def start(self):
        with self._lifecycle_lock:
            if self.running:
                return {"ok": True, "msg": "摄像头已在运行"}

            os.chdir(ROOT)  # 切到项目根，保证 MediaPipe 相对模型路径可解析
            self._reset_session_state()
            self._session_gen += 1
            generation = self._session_gen

            for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
                cap = cv2.VideoCapture(0, backend)
                if cap.isOpened():
                    self.cap = cap
                    break
            if self.cap is None or not self.cap.isOpened():
                self.error = "无法打开摄像头（可能被其他程序占用或未授权）"
                return {"ok": False, "msg": self.error}

            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAPTURE_WIDTH)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAPTURE_HEIGHT)
            self.cap.set(cv2.CAP_PROP_FPS, 30)

            try:
                options = vision.PoseLandmarkerOptions(
                    base_options=BaseOptions(
                        model_asset_path=MODEL_PATH,
                        delegate=BaseOptions.Delegate.CPU,
                    ),
                    running_mode=vision.RunningMode.LIVE_STREAM,
                    min_pose_detection_confidence=0.5,
                    min_tracking_confidence=0.5,
                    result_callback=partial(self._on_result,
                                            generation=generation),
                )
                self.landmarker = vision.PoseLandmarker.create_from_options(
                    options)
            except Exception as e:  # 模型文件缺失等
                logger.exception("姿态识别模型初始化失败")
                self.cap.release()
                self.cap = None
                self.error = f"姿态识别模型初始化失败: {e}"
                return {"ok": False, "msg": self.error}

            # 手部模型失败不阻断摄像头：退回 Pose 的 4 点掌心，保证系统可用
            try:
                hand_options = vision.HandLandmarkerOptions(
                    base_options=BaseOptions(
                        model_asset_path=HAND_MODEL_PATH,
                        delegate=BaseOptions.Delegate.CPU,
                    ),
                    running_mode=vision.RunningMode.LIVE_STREAM,
                    num_hands=2,
                    min_hand_detection_confidence=0.5,
                    min_hand_presence_confidence=0.5,
                    min_tracking_confidence=0.5,
                    result_callback=partial(self._on_hand_result,
                                            generation=generation),
                )
                self.hand_landmarker = vision.HandLandmarker.create_from_options(
                    hand_options)
            except Exception as e:
                logger.exception("手部识别模型初始化失败")
                self.hand_landmarker = None
                self.error = f"手部识别模型未启用: {e}"

            self.running = True
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
            return {"ok": True, "msg": "摄像头已启动"}

    def _loop(self):
        while self.running:
            if self.cap is None:
                break
            ok, frame = self.cap.read()
            if not ok:
                with self.cache_lock:
                    self.error = "摄像头画面读取失败"
                time.sleep(0.1)
                continue
            now = time.monotonic()
            ts_ms = int(now * 1000)
            if ts_ms <= self._mp_ts_ms:
                ts_ms = self._mp_ts_ms + 1
            self._mp_ts_ms = ts_ms
            with self.cache_lock:
                self.frame_seq += 1
                self._frame_ts[ts_ms] = self.frame_seq
                if len(self._frame_ts) > MAX_ALIGN_FRAMES * 4:
                    for old in list(self._frame_ts)[:-MAX_ALIGN_FRAMES * 2]:
                        self._frame_ts.pop(old, None)
                self.fps = 0.9 * self.fps + 0.1 * (
                    1.0 / max(now - self._t_last, 1e-6))
                self._t_last = now

            with self.frame_lock:
                self.raw_frame = frame.copy()            # 原始帧：识别用
                self.latest_frame = cv2.flip(frame, 1)  # 镜像帧：显示用
                writer = self._writer
                record_size = self._record_size

            # 录制写盘与 writer 释放必须互斥，否则 stop_recording 提前 release 后
            # 采集线程仍持有本地引用继续 write，OpenCV 会抛 "Unknown C++ exception"。
            if writer is not None:
                h, w = frame.shape[:2]
                record_error = None
                with self._record_lock:
                    if self._writer is not writer:
                        pass  # 本次录制已被停止，丢弃这一帧
                    elif record_size != (w, h):
                        record_error = f"录制帧尺寸变化：{record_size} -> {(w, h)}"
                        writer.release()
                        with self.frame_lock:
                            self._writer = None
                            self._record_size = None
                    else:
                        try:
                            writer.write(frame)
                        except Exception as e:
                            logger.exception("录制帧写入失败")
                            record_error = f"录制帧写入失败: {e}"
                            writer.release()
                            with self.frame_lock:
                                self._writer = None
                                self._record_size = None
                        else:
                            with self.frame_lock:
                                if self._writer is writer:
                                    self._record_frames += 1
                if record_error:
                    with self.cache_lock:
                        self.error = record_error

            # 用原始帧做识别，保证左右手不颠倒；pose 与 hand 用同一帧号对齐。
            # cv2 读出来是 BGR，MediaPipe 的 SRGB 要求 RGB：必须转换，否则
            # 通道错位会让姿态/手部关键点置信度大幅下降（识别忽高忽低）。
            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            except Exception as e:
                logger.exception("识别帧转换失败")
                with self.cache_lock:
                    self.error = f"识别帧转换失败: {e}"
                continue
            if self.landmarker is not None:
                try:
                    self.landmarker.detect_async(mp_image, ts_ms)
                except Exception as e:
                    logger.exception("姿态异步识别失败")
                    with self.cache_lock:
                        self.error = f"姿态识别异常: {e}"
            if self.hand_landmarker is not None:
                try:
                    self.hand_landmarker.detect_async(mp_image, ts_ms)
                except Exception as e:
                    logger.exception("手部异步识别失败")
                    with self.cache_lock:
                        self.error = f"手部识别异常: {e}"

    def get_frame(self):
        with self.frame_lock:
            return None if self.latest_frame is None else self.latest_frame.copy()

    def get_raw_frame(self):
        """返回原始帧（未镜像），供 YOLO 物品检测等识别使用。"""
        with self.frame_lock:
            return None if self.raw_frame is None else self.raw_frame.copy()

    def get_pose_frame(self):
        """返回叠加骨架线条的镜像显示帧（大屏用）。

        骨架点来自平滑后的原始关键点；显示帧是镜像的，
        用 draw_pos() 把 x 翻过来，保证骨架与画面里的人对齐。
        没有人或关键点不可靠时不画，避免出画时骨架乱飞。
        """
        frame = self.get_frame()
        if frame is None:
            return None
        lms, _raw = self.get_landmarks()
        if not lms:
            return frame
        h, w = frame.shape[:2]
        needed = {i for pair in POSE_CONNECTIONS_DISPLAY for i in pair}
        needed.add(0)  # 鼻尖单独画一个点，不用三角线连双肩
        pts = {}
        for i, lm in enumerate(lms):
            if i in needed and point_reliable(lm):
                pts[i] = draw_pos(lm, w, h)
        # 只画精简身体骨架：不画面部三角形/手指，避免大屏上线条过密
        for a, b in POSE_CONNECTIONS_DISPLAY:
            if a in pts and b in pts:
                cv2.line(frame, pts[a], pts[b], (210, 160, 70), 3, cv2.LINE_AA)
        # 脸上不画任何连线（原来的鼻尖→双肩三角形会遮挡五官）；
        # 鼻尖只保留一个小圆点，用于判断孩子朝向。
        for (x, y) in pts.values():
            cv2.circle(frame, (x, y), 5, (60, 130, 230), -1, cv2.LINE_AA)
            cv2.circle(frame, (x, y), 2, (255, 255, 255), -1, cv2.LINE_AA)
        return frame

    def get_landmarks(self):
        """返回 (smoothed_lms, raw_lms)，统一用 cache_lock 保护。"""
        with self.cache_lock:
            return self.smoothed_lms, self.raw_lms

    def get_detection(self):
        """返回同一帧的姿态与手部关键点：dict(frame_id, lms, raw, hands)。

        hands 为 {'L': [21点], 'R': [21点]}；某路回调缺失时对应值为 None。
        frame_id 是采集帧序号，上层据此确保同一帧只被训练循环消费一次，
        避免轮询比摄像头快时重复计数。
        手部回调与姿态回调时间差超过 MAX_HAND_ALIGN_MS 时不关联，
        避免把上一时刻的手错配到当前姿态。
        """
        with self.cache_lock:
            # 跳过回调为空的帧，避免短暂漏检就说"没检测到人"
            ts = None
            for candidate in reversed(self._pose_cache):
                if self._pose_cache[candidate]:
                    ts = candidate
                    break
            if ts is None:
                return {"frame_id": self.frame_seq, "lms": None,
                        "raw": None, "hands": None}
            pose = self._pose_cache[ts]
            hand_candidates = [t for t in self._hand_cache
                               if abs(t - ts) <= MAX_HAND_ALIGN_MS]
            hand_ts = (min(hand_candidates, key=lambda t: abs(t - ts))
                       if hand_candidates else None)
            entries = []
            if hand_ts is not None:
                entries = self._hand_cache.get(hand_ts) or []
            hands = associate_hands(
                [h[0] for h in entries], pose[0],
                handedness=[h[1] for h in entries]) or None
            return {
                "frame_id": self._frame_ts.get(ts, self.frame_seq),
                "lms": pose[1] if pose else None,
                "raw": pose[0] if pose else None,
                "hands": hands,
            }

    def start_recording(self, session_code):
        """开始录制训练片段：writer 尺寸按实际采集帧动态确定。"""
        if not self.running:
            return {"ok": False, "msg": "摄像头未启动，无法录制"}
        if self._writer is not None:
            self.stop_recording()
        # 摄像头刚启动时首帧可能还没到，短暂等待实际帧以确定录制尺寸
        frame = self.get_raw_frame()
        for _ in range(10):
            if frame is not None:
                break
            time.sleep(0.05)
            frame = self.get_raw_frame()
        if frame is None:
            return {"ok": False, "msg": "尚无采集帧，无法确定录制尺寸"}
        h, w = frame.shape[:2]
        video_dir = os.path.join(ROOT, "data", "videos")
        os.makedirs(video_dir, exist_ok=True)
        path = os.path.join(video_dir, f"{session_code}.mp4")
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"),
                                 15.0, (w, h))
        if not writer.isOpened():
            return {"ok": False, "msg": f"视频录制初始化失败（{w}x{h}）"}
        with self._record_lock:
            with self.frame_lock:
                self._writer = writer
                self._record_path = path
                self._record_frames = 0
                self._record_size = (w, h)
        return {"ok": True, "path": path, "size": [w, h]}

    def stop_recording(self):
        """结束录制并返回文件信息（不含帧时返回 None）。"""
        with self._record_lock:
            with self.frame_lock:
                writer, path, frames = (self._writer, self._record_path,
                                        self._record_frames)
                self._writer = None
                self._record_path = None
                self._record_frames = 0
                self._record_size = None
            if writer is None:
                return None
            try:
                writer.release()
            except Exception:
                logger.exception("录制 writer 释放失败")
        if frames == 0 or not path or not os.path.exists(path):
            return None
        return {"path": path, "frames": frames, "size": os.path.getsize(path)}

    def status(self):
        with self.cache_lock:
            return {
                "running": self.running,
                "fps": round(self.fps, 1),
                "person_detected": self.smoothed_lms is not None,
                "error": self.error,
                "session_generation": self._session_gen,
            }

    def stop(self):
        with self._lifecycle_lock:
            self.running = False
            self._session_gen += 1  # 旧 landmarker 的异步回调立即失效
            thread = self.thread
            landmarkers = [m for m in (self.landmarker, self.hand_landmarker)
                           if m is not None]
            self.landmarker = None
            self.hand_landmarker = None
        self.stop_recording()
        if thread is not None:
            thread.join(timeout=1.0)
            self.thread = None
        # 先释放摄像头（快），保证接口不阻塞、设备立刻可用
        with self._lifecycle_lock:
            if self.cap is not None:
                self.cap.release()
                self.cap = None
        self._reset_session_state()

        # MediaPipe LIVE_STREAM 下 landmarker.close() 需等异步回调收尾，可能耗时数秒。
        # 放到守护线程异步释放，避免阻塞 stop 接口导致前端超时；
        # 会话代际已递增，关闭期间的回调会在入口处被丢弃。
        if landmarkers:
            def _close():
                seen = set()
                for m in landmarkers:
                    if id(m) in seen:
                        continue
                    seen.add(id(m))
                    try:
                        m.close()
                    except RuntimeError as e:
                        # 解释器退出/内部 executor 已关闭时 MediaPipe 会抛此错，
                        # 不影响识别结果；清理句柄避免 __del__ 再次关闭。
                        logger.warning("MediaPipe landmarker 关闭跳过: %s", e)
                    except Exception:
                        logger.exception("MediaPipe landmarker 关闭失败")
                    finally:
                        try:
                            m._handle = None
                        except Exception:
                            pass
            closer = threading.Thread(target=_close, daemon=True)
            closer.start()
            closer.join(timeout=0.5)

        return {"ok": True, "msg": "摄像头已释放"}


# 全局单例，供各服务与接口共享
camera = CameraService()
