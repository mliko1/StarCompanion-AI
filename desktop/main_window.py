# -*- coding: utf-8 -*-
"""儿童 Windows 桌面训练端（个性化方案 + 连续训练 + 语音鼓励）。

功能：
- 打开自动从后端拉取「今日推荐训练计划」（免手动选任务）；
- 一键「开始训练」按计划顺序连续练多个动作，练完一个自动进下一个；
- 每 250ms 显示摄像头画面，每 1s 刷新方案进度；
- 结束弹出本次完成情况（完成动作数、用时、累计 PDI、独立完成率）；
- 儿童化大按钮界面，训练全程有语音播报（后端 TTS）。

所有 HTTP 请求都在 QThread 工作线程里执行，GUI 线程只处理信号与界面更新。

依赖：PySide6>=6.6,<7。后端需先启动（python -m server.run）。
运行：python desktop/main_window.py
"""

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from PySide6.QtCore import QCoreApplication, QStandardPaths, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QMainWindow,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

BACKEND = "http://127.0.0.1:8000"
DESKTOP_CLIENT_HEADER = {"X-Desktop-Client": "1"}
KIND_CN = {"strengthen": "需加强", "consolidate": "巩固",
           "new": "新动作", "review": "复习"}
SENSITIVITY_KEYS = {"宽松": "relaxed", "标准": "standard", "严格": "strict"}
_TOKEN_LOCK = threading.RLock()


def _token_path():
    """优先使用 Qt 的应用数据目录，仍保留 APPDATA 作为兼容回退。"""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not base:
        base = os.path.join(os.environ.get("APPDATA", "."), "星伴AI")
    return os.path.join(base, "desktop_token.txt")


def _clear_token():
    with _TOKEN_LOCK:
        try:
            os.remove(_token_path())
        except OSError:
            pass


def _load_token():
    """本机桌面端令牌：后端重启后自动重新获取，儿童无需登录。"""
    path = _token_path()
    with _TOKEN_LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                token = f.read().strip()
                if token:
                    return token
        except OSError:
            pass
        try:
            req = urllib.request.Request(
                BACKEND + "/api/auth/desktop-token", data=b"{}",
                headers=dict(DESKTOP_CLIENT_HEADER, **{"Content-Type": "application/json"}),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as r:
                token = json.loads(r.read().decode("utf-8"))["token"]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(token)
            return token
        except Exception:
            return None


def _auth_headers(extra=None):
    headers = dict(extra or {})
    headers.update(DESKTOP_CLIENT_HEADER)
    token = _load_token()
    if token:
        headers["Cookie"] = "xb_token=" + token
    return headers


def _open(request, timeout):
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _clear_token()
            request.add_header("Cookie", "xb_token=" + (_load_token() or ""))
            request.add_header("X-Desktop-Client", "1")
            return urllib.request.urlopen(request, timeout=timeout)
        raise


def http_get(path, timeout=2):
    req = urllib.request.Request(BACKEND + path, headers=_auth_headers())
    with _open(req, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def http_get_bytes(path, timeout=2):
    """摄像头快照返回二进制图片，不能走 JSON 解析。"""
    req = urllib.request.Request(BACKEND + path, headers=_auth_headers())
    with _open(req, timeout) as r:
        return r.read()


def http_post(path, payload, timeout=30):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        BACKEND + path, data=data,
        headers=_auth_headers({"Content-Type": "application/json"}), method="POST")
    with _open(req, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class HttpWorker(QThread):
    """把一次阻塞式 HTTP 调用搬到工作线程，结果/错误通过信号回传。"""

    result = Signal(object)
    failed = Signal(str)

    def __init__(self, func, *args, parent=None, **kwargs):
        super().__init__(parent)
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def run(self):
        try:
            self.result.emit(self._func(*self._args, **self._kwargs))
        except Exception as e:
            self.failed.emit(str(e))


class MainWindow(QMainWindow):
    _camera_msg = Signal(str)

    def __init__(self):
        super().__init__()
        self._camera_msg.connect(self._set_camera_msg)
        self.setWindowTitle("星伴AI · 训练")
        self.resize(640, 860)
        self.setMinimumSize(560, 720)
        self._plan = []                 # 推荐方案 [{task_id,name,kind,reason,rate}]
        self._last_status = None
        self._plan_start_time = None
        self.voice_enabled = False   # 语音播报默认关，家长可在界面勾选
        self._starting = False       # 启动请求进行中，避免重复点击
        self._stopping = False
        self._video_busy = False
        self._poll_busy = False
        self._result_shown = False
        self._workers = []

        self._apply_theme()

        central = QWidget()
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.setSpacing(14)
        root.setContentsMargins(22, 20, 22, 22)

        # ---------- 顶部品牌条 ----------
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(76)
        head_row = QHBoxLayout(header)
        head_row.setContentsMargins(22, 8, 20, 8)
        logo = QLabel("星")
        logo.setObjectName("logo")
        logo.setFixedSize(48, 48)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("星伴AI · 儿童训练")
        title.setObjectName("title")
        subtitle = QLabel("跟着小星一起，每天进步一点点")
        subtitle.setObjectName("subtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        head_row.addWidget(logo)
        head_row.addSpacing(12)
        head_row.addLayout(title_box, 1)

        # ---------- AI 识别监控卡片 ----------
        monitor_card = QFrame()
        monitor_card.setObjectName("card")
        card_row = QVBoxLayout(monitor_card)
        card_row.setContentsMargins(16, 14, 16, 16)
        card_row.setSpacing(10)

        monitor_head = QLabel("AI 识别监控")
        monitor_head.setObjectName("section")
        monitor_hint = QLabel("骨架 / 动作 / 进度")
        monitor_hint.setObjectName("hint")
        head_line = QHBoxLayout()
        head_line.addWidget(monitor_head)
        head_line.addStretch(1)
        head_line.addWidget(monitor_hint)

        self.video_label = QLabel("摄像头启动中…")
        self.video_label.setObjectName("video")
        self.video_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_label.setFixedHeight(300)
        self.video_timer = QTimer(self)
        self.video_timer.setInterval(250)
        self.video_timer.timeout.connect(self._update_video)
        self.video_timer.start()

        self.monitor_label = QLabel("当前识别：—　状态：待机")
        self.monitor_label.setObjectName("monitor")
        self.monitor_label.setWordWrap(True)
        self.progress_label = QLabel("任务进度：0/0 轮")
        self.progress_label.setObjectName("progress")

        card_row.addLayout(head_line)
        card_row.addWidget(self.video_label)
        card_row.addWidget(self.monitor_label)
        card_row.addWidget(self.progress_label)

        # ---------- 今日训练计划卡片 ----------
        plan_card = QFrame()
        plan_card.setObjectName("card")
        plan_box = QVBoxLayout(plan_card)
        plan_box.setContentsMargins(16, 14, 16, 16)
        plan_box.setSpacing(8)
        plan_title = QLabel("今日训练计划（自动推荐）")
        plan_title.setObjectName("section")
        self.plan_list = QListWidget()
        self.plan_list.setObjectName("planList")
        self.plan_list.itemClicked.connect(self.on_plan_clicked)
        self.plan_list.itemDoubleClicked.connect(self.start_one)
        plan_box.addWidget(plan_title)
        plan_box.addWidget(self.plan_list, 1)

        # ---------- 状态 ----------
        self.status_label = QLabel("正在加载训练计划…")
        self.status_label.setObjectName("status")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)

        # ---------- 按钮 ----------
        self.start_btn = QPushButton("开始训练")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.clicked.connect(self.start_plan)
        self.stop_btn = QPushButton("结束")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.clicked.connect(self.stop_training)
        self.stop_btn.setEnabled(False)
        self.voice_check = QCheckBox("语音播报")
        self.voice_check.setObjectName("voiceCheck")
        self.voice_check.setChecked(False)
        self.voice_check.toggled.connect(self._on_voice_toggled)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(14)
        btn_row.addWidget(self.start_btn, 1)
        btn_row.addWidget(self.stop_btn, 1)
        self.sensitivity_combo = QComboBox()
        self.sensitivity_combo.addItems(list(SENSITIVITY_KEYS.keys()))
        self.sensitivity_combo.setCurrentText("标准")
        self.sensitivity_combo.setToolTip(
            "宽松：动作幅度小也更容易识别；标准：默认，兼顾精度与召回；严格：减少误判")
        voice_row = QHBoxLayout()
        voice_row.addWidget(self.voice_check)
        voice_row.addWidget(QLabel("识别灵敏度"))
        voice_row.addWidget(self.sensitivity_combo)
        voice_row.addStretch(1)

        root.addWidget(header)
        root.addWidget(monitor_card)
        root.addWidget(plan_card, 1)
        root.addWidget(self.status_label)
        root.addLayout(btn_row)
        root.addLayout(voice_row)
        self.setCentralWidget(central)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(1000)
        self.poll_timer.timeout.connect(self.poll_status)

        self.load_plan()
        self._sync_backend_state()
        # 打开大屏/儿童端即自动启用摄像头，不必先在训练端点「开始训练」
        self._run_http(
            http_post, "/api/camera/start", {}, timeout=20,
            on_ok=self._camera_start_done, on_err=self._camera_start_failed)

    # ---------- 线程调度 ----------
    def _run_http(self, func, *args, on_ok=None, on_err=None, **kwargs):
        worker = HttpWorker(func, *args, parent=self, **kwargs)

        def cleanup():
            if worker in self._workers:
                self._workers.remove(worker)
            worker.deleteLater()

        worker.finished.connect(cleanup)
        worker.result.connect(on_ok or (lambda _result: None))
        worker.failed.connect(on_err or (lambda _error: None))
        self._workers.append(worker)
        worker.start()
        return worker

    def _set_camera_msg(self, text):
        self.status_label.setText(text)

    def _camera_start_done(self, resp):
        if resp and resp.get("ok") is False:
            self._camera_msg.emit(
                f"摄像头启动失败：{resp.get('msg', '请检查设备连接')}")

    def _camera_start_failed(self, _error):
        self._camera_msg.emit("摄像头启动失败，请确认后端已启动并检查设备连接")

    # ---------- 主题 ----------
    def _apply_theme(self):
        self.setStyleSheet("""
            QWidget { font-family: "Microsoft YaHei", "微软雅黑", "PingFang SC", sans-serif; }
            #central {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #eaf1ff, stop:0.5 #f3f0ff, stop:1 #eefaf6);
            }
            #header {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #4c6ef5, stop:0.55 #6b5ce7, stop:1 #9b5de5);
                border-radius: 20px;
            }
            #logo {
                background: rgba(255,255,255,55); border-radius: 14px;
                color: #fff; font-size: 24px; font-weight: 800;
            }
            #title { font-size: 24px; font-weight: 800; color: #fff; }
            #subtitle { font-size: 12px; color: #e9e6ff; }
            #card {
                background: #fff; border-radius: 20px;
                border: 1px solid #e8ecf7;
            }
            #section { font-size: 16px; font-weight: 800; color: #303a57; }
            #hint { font-size: 12px; color: #9aa3ba; }
            #video {
                background: #111827; color: #8b95ad; font-size: 14px;
                border-radius: 14px; padding: 6px;
            }
            #monitor {
                font-size: 14px; color: #1f5fbf; font-weight: 700;
                background: #eef5ff; border-radius: 10px; padding: 9px 12px;
            }
            #progress {
                font-size: 14px; color: #6c4bc4; font-weight: 700;
                background: #f3eeff; border-radius: 10px; padding: 9px 12px;
            }
            #planList {
                font-size: 16px; border: none; background: transparent;
                padding: 0 2px;
            }
            #planList::item {
                background: #f6f8fd; color: #3c4460;
                border-radius: 12px; padding: 11px 14px; margin: 3px 0;
            }
            #planList::item:selected { background: #e8efff; color: #2457bd; }
            #status { font-size: 14px; color: #6b7391; }
            #voiceCheck { font-size: 13px; color: #6b7391; }
            #startBtn {
                font-size: 21px; font-weight: 800; padding: 16px; border-radius: 16px;
                color: #fff; border: none;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #4c6ef5, stop:1 #7c5cfa);
            }
            #startBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #5c7cff, stop:1 #8b6bff);
            }
            #startBtn:disabled { background: #c6ccdb; color: #f4f6fb; }
            #stopBtn {
                font-size: 21px; font-weight: 800; padding: 16px; border-radius: 16px;
                color: #fff; border: none;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #ff8a8a, stop:1 #ee6c9a);
            }
            #stopBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #ff9b9b, stop:1 #f47eaa);
            }
            #stopBtn:disabled { background: #c6ccdb; color: #f4f6fb; }
        """)

    # ---------- 推荐方案 ----------
    def load_plan(self):
        self.status_label.setText("正在加载训练计划…")
        self._run_http(
            http_get, "/api/plan",
            on_ok=self._apply_plan, on_err=self._plan_failed)

    def _apply_plan(self, data):
        self._plan = data.get("plan") or []
        self.plan_list.clear()
        for i, p in enumerate(self._plan):
            kind = KIND_CN.get(p.get("kind"), "")
            tag = f"（{kind}）" if kind else ""
            self.plan_list.addItem(f"{i + 1}. {p['name']}{tag}")
        if self._plan:
            self.status_label.setText(
                f"今日计划 {len(self._plan)} 个动作，点「开始训练」就开始啦")
        else:
            self.plan_list.addItem("暂无训练计划，先开始一次训练吧")
            self.status_label.setText("暂无训练计划")

    def _plan_failed(self, _error):
        self.plan_list.clear()
        self.plan_list.addItem("连不上后端，请先在电脑端点「星伴AI」启动器打开训练系统")
        self.status_label.setText("后端未启动")

    def _sync_backend_state(self):
        """打开时同步后端训练状态，以 /api/training/status 为准。"""
        self._run_http(
            http_get, "/api/training/status",
            on_ok=self._apply_initial_status, on_err=lambda _error: None)

    def _apply_initial_status(self, st):
        state = st.get("state")
        if state == "running":
            self._last_status = st
            self._result_shown = False
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.poll_timer.start()
            self.status_label.setText("检测到上次训练未结束，点「结束」即可终止")
        elif state in ("done", "aborted"):
            # 启动时只接管显示，不再补弹上次结果
            self._last_status = st
            self._result_shown = True
            self._update_plan_list(st)

    # ---------- 推荐项交互 ----------
    def _on_voice_toggled(self, checked):
        self.voice_enabled = bool(checked)
        self.status_label.setText(
            "语音播报已开启（可在「档案与设置」里选音色或录家长语音）" if checked
            else "语音播报已关闭，屏幕提示照常显示")

    def on_plan_clicked(self, item):
        """单击推荐项：明确告诉家长已选中，避免"点了没反应"。"""
        row = self.plan_list.row(item)
        if row < 0 or row >= len(self._plan):
            return
        p = self._plan[row]
        self.status_label.setText(
            f"已选择「{p.get('name')}」，双击这一项可单独训练，或点「开始训练」练全部")

    def start_one(self, item):
        """双击推荐项：只练这一个动作（按推荐轮次）。"""
        row = self.plan_list.row(item)
        if row < 0 or row >= len(self._plan):
            return
        p = self._plan[row]
        self._begin_start([p["task_id"]], [p.get("reps", 1)], p.get("name"))

    # ---------- 开始 / 结束 ----------
    def _begin_start(self, task_ids, reps, label=None):
        """先给可见反馈，再把耗时的摄像头/模型加载放到后台线程。"""
        if self._starting or self._stopping:
            return
        self._starting = True
        self._result_shown = False
        self.start_btn.setEnabled(False)
        self.start_btn.setText("启动中…")
        self.status_label.setText("正在启动训练，准备摄像头与识别模型，请稍候…")
        sensitivity = SENSITIVITY_KEYS.get(
            self.sensitivity_combo.currentText(), "standard")
        self._run_http(
            self._start_request, task_ids, reps, label, sensitivity,
            on_ok=self._finish_start)

    def _start_request(self, task_ids, reps, label, sensitivity):
        """工作线程：先以训练状态为准，再启动摄像头与训练计划。"""
        try:
            st = http_get("/api/training/status", timeout=2)
        except Exception as e:
            return None, str(e), None, label
        if st.get("state") in ("running", "paused"):
            return None, "已有训练正在进行，请先点「结束」手动结束当前训练", None, label

        payload = {
            "task_ids": task_ids, "reps": reps,
            "voice_enabled": self.voice_enabled,
            "sensitivity": sensitivity,
        }
        camera_error = None
        try:
            http_post("/api/camera/start", {}, timeout=20)
        except Exception as e:
            camera_error = str(e)
        resp = None
        error = None
        try:
            resp = http_post("/api/training/start_plan", payload, timeout=60)
        except Exception as e:
            # 首次开摄像头+加载模型较慢时，超时后确认后端实际状态
            try:
                st = http_get("/api/training/status")
            except Exception:
                st = {}
            if st.get("state") == "running":
                resp = {"ok": True, "msg": st.get("message") or "训练中"}
            else:
                error = str(e)
        # 后端若仍返回「已有训练」，只提示家长手动结束，不再静默 stop/start
        if resp is not None and not resp.get("ok") and "已有训练" in (resp.get("msg") or ""):
            error = "已有训练正在进行，请先点「结束」手动结束当前训练"
            resp = None
        return resp, error, camera_error, label

    def _finish_start(self, payload):
        resp, error, camera_error, label = payload
        self._starting = False
        self.start_btn.setText("开始训练")
        self.start_btn.setEnabled(True)
        if not resp or not resp.get("ok"):
            detail = error or (resp or {}).get("msg") or "未知错误"
            if camera_error:
                detail += f"（摄像头：{camera_error}）"
            self.status_label.setText("启动失败：" + detail)
            QMessageBox.warning(self, "启动失败", detail)
            self._request_status()
            return
        self._plan_start_time = time.time()
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.poll_timer.start()
        prefix = f"已开始：{label}　" if label else ""
        self.status_label.setText(prefix + resp.get("msg", "训练中"))

    def start_plan(self):
        if not self._plan:
            QMessageBox.warning(self, "提示", "暂无训练计划，无法开始")
            return
        task_ids = [p["task_id"] for p in self._plan]
        reps = [p.get("reps", 1) for p in self._plan]
        self._begin_start(task_ids, reps)

    def stop_training(self):
        if self._stopping:
            return
        self._stopping = True
        self.stop_btn.setText("停止中…")
        self.stop_btn.setEnabled(False)
        self.start_btn.setEnabled(False)
        self.status_label.setText("正在结束训练，请稍候…")
        self._run_http(
            http_post, "/api/training/stop", {}, timeout=15,
            on_ok=self._stop_done, on_err=self._stop_failed)

    def _stop_done(self, resp):
        self._stopping = False
        self.stop_btn.setText("结束")
        self.poll_timer.stop()
        msg = resp.get("msg") if isinstance(resp, dict) else None
        self.status_label.setText(msg or "训练已结束，报告已生成")
        self._set_idle_buttons()
        self._show_result()

    def _stop_failed(self, error):
        self._stopping = False
        self.stop_btn.setText("结束")
        # 失败时不能复位成「已结束」，也不能弹结果；重新拉状态决定按钮状态
        self.status_label.setText(f"结束训练失败：{error}，正在重新检查状态…")
        self.stop_btn.setEnabled(True)
        self.start_btn.setEnabled(False)
        self._request_status()

    def _set_idle_buttons(self):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("结束")

    # ---------- 轮询 ----------
    def poll_status(self):
        self._request_status()

    def _request_status(self):
        if self._poll_busy:
            return
        self._poll_busy = True
        self._run_http(
            http_get, "/api/training/status",
            on_ok=self._apply_status, on_err=self._status_failed)

    def _status_failed(self, _error):
        self._poll_busy = False
        self.status_label.setText("连接中断，请检查后端是否仍在运行")

    def _apply_status(self, st):
        self._poll_busy = False
        self._last_status = st
        self._update_plan_list(st)
        cur_action = st.get("current_action") or "—"
        detected = "已命中 ✓" if st.get("detected_now") else "识别中…"
        state_cn = {
            "idle": "待机", "running": "训练中", "paused": "已暂停",
            "done": "已完成", "aborted": "已结束", "uncertain": "待确认",
        }.get(st.get("state"), st.get("state") or "—")
        self.monitor_label.setText(
            f"目标：{st.get('task_name') or '—'}　当前识别：{cur_action}　{detected}　状态：{state_cn}")

        # 终态：停轮询、复位按钮、只弹一次结果
        if st.get("state") in ("done", "aborted"):
            self.poll_timer.stop()
            self._set_idle_buttons()
            self._show_result()
            return

        if st.get("plan_mode"):
            idx = st.get("plan_index", 0) + 1
            total = st.get("plan_total", len(self._plan))
            done_rounds = len(st.get("plan_results") or [])
            self.progress_label.setText(f"任务进度：{done_rounds}/{total} 轮　第 {idx} 个动作")
            name = self._plan[idx - 1]["name"] if 0 < idx <= len(self._plan) else ""
            hint = "√ 做对了，保持住！" if st.get("detected_now") else (
                "请跟着语音做动作" if self.voice_enabled else "请看着屏幕提示做动作")
            self.status_label.setText(f"第 {idx}/{total} 个动作：{name}　{hint}")

    def _update_plan_list(self, st):
        results = st.get("plan_results") or []
        idx = st.get("plan_index", 0)
        for i in range(self.plan_list.count()):
            item = self.plan_list.item(i)
            name = self._plan[i]["name"] if i < len(self._plan) else str(i + 1)
            if i < len(results):
                done = results[i].get("completed")
                item.setText(f"[{'√' if done else '×'}] {i + 1}. {name}")
                item.setForeground(QColor(Qt.GlobalColor.darkGreen if done else Qt.GlobalColor.red))
            elif i == idx:
                item.setText(f"[>] {i + 1}. {name}")
                item.setForeground(QColor(Qt.GlobalColor.blue))
            else:
                item.setText(f"[ ] {i + 1}. {name}")
                item.setForeground(QColor(Qt.GlobalColor.gray))

    # ---------- 摄像头画面 ----------
    def _update_video(self):
        if self._video_busy:
            return
        self._video_busy = True
        self._run_http(
            http_get_bytes, "/api/camera/snapshot_pose", timeout=1,
            on_ok=self._set_video_frame, on_err=self._video_failed)

    def _set_video_frame(self, data):
        self._video_busy = False
        pix = QPixmap()
        if not pix.loadFromData(data):
            return
        # 缩放目标用固定高度，宽度取布局分配值（不低于 320），
        # 保证 pixmap 尺寸恒定 ≤ 框体，不会形成"放大循环"
        w = max(self.video_label.width() - 12, 320)
        self.video_label.setPixmap(pix.scaled(
            w, 288, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def _video_failed(self, _error):
        self._video_busy = False

    # ---------- 结果弹窗 ----------
    def _show_result(self):
        if self._result_shown:
            return
        self._result_shown = True
        st = self._last_status or {}
        results = st.get("plan_results") or []
        done = sum(1 for r in results if r.get("completed"))
        total = len(results) or len(self._plan)

        elapsed = ""
        if self._plan_start_time:
            sec = int(time.time() - self._plan_start_time)
            elapsed = f"\n用时：{sec // 60} 分 {sec % 60} 秒"
        text = f"本次完成 {done}/{total} 个动作{elapsed}"
        # 累计统计与专业报告也放到工作线程读取，避免卡住 GUI
        self._run_http(
            self._load_report_details, st, text,
            on_ok=self._show_result_dialog,
            on_err=lambda _error, base=text: self._show_result_dialog(base))

    def _load_report_details(self, st, text):
        try:
            dash = http_get("/api/reports/dashboard", timeout=2)
            pdi = dash.get("pdi")
            ind = dash.get("independent_rate")
            if pdi is not None and ind is not None:
                text += (f"\n累计提示依赖指数 PDI：{pdi:.2f}"
                         f"\n累计独立完成率：{ind * 100:.0f}%")
        except Exception:
            pass
        try:
            sid = (st.get("session_id") or
                   (st.get("plan_results") or [{}])[-1].get("session_id"))
            if sid:
                rep = http_get(f"/api/reports/professional/{sid}", timeout=5)
                highlights = rep.get("highlights") or []
                if highlights:
                    text += "\n\n【本次报告要点】\n" + "\n".join(
                        "· " + h for h in highlights[:4])
                plan = rep.get("next_plan") or []
                if plan:
                    text += "\n【后续建议】\n" + "\n".join(
                        "· " + p.get("name", "") + "：" + p.get("prompt_suggestion", "")
                        for p in plan[:3])
        except Exception:
            pass
        return text

    def _show_result_dialog(self, text):
        text += "\n\n（识别结果仅供参考，请家长确认；详细报告见网页端「报告」栏目）"
        QMessageBox.information(self, "训练结果", text)


def main():
    QCoreApplication.setOrganizationName("星伴AI")
    QCoreApplication.setApplicationName("星伴AI")
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
