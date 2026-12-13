# -*- coding: utf-8 -*-
"""语音播报服务：训练过程中的实时语音指令。

- 是否播报由 set_enabled() 显式控制（默认关闭），不再与「提示等级」混淆；
- 音色 / 语速 / 音量由家长在「档案与设置」里选择，存 data/voice_settings.json；
- 家长录制语音（data/voice/<key>.wav）存在时优先播放录音，否则才用 Windows SAPI 合成；
- 播报串行执行，避免多个指令声音重叠。
"""

import asyncio
import hashlib
import json
import os
import queue
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICE_DIR = os.path.join(ROOT, "data", "voice")
SETTINGS_PATH = os.path.join(ROOT, "data", "voice_settings.json")

# 默认使用微软神经网络语音，明显比 Windows SAPI 机械音自然；
# 未安装 edge-tts 或离线时自动回退到系统已安装的中文 SAPI 音色。
DEFAULTS = {"voice": "zh-CN-XiaoxiaoNeural", "rate": -1, "volume": 100}
LEGACY_VOICES = {
    "Microsoft Huihui Voice",
    "Microsoft Huihui Desktop - Chinese (Simplified)",
}
NEURAL_VOICES = (
    ("zh-CN-XiaoxiaoNeural", "晓晓（自然女声，推荐）"),
    ("zh-CN-YunxiNeural", "云希（自然男声）"),
    ("zh-CN-XiaoyiNeural", "晓伊（自然女声）"),
    ("zh-CN-YunjianNeural", "云健（自然男声）"),
    ("zh-CN-YunyangNeural", "云扬（自然男声）"),
)
NEURAL_IDS = {item[0] for item in NEURAL_VOICES}
RESULT_KEYS = ("start", "next", "praise", "retry", "uncertain", "finish", "hold")

_PLAY_STATES = (3, 6)  # WMP 播放中 / 缓冲中
_TTS_CACHE_DIR = os.path.join(ROOT, "data", "tts_cache")
_SAPI_VOICES = None
_play_lock = threading.Lock()
_enabled = False

# 串行播报：单常驻工作线程 + FIFO 队列，保证「按调用顺序、绝不并发」。
_DEDUP_WINDOW_SEC = 2.0
_queue = queue.Queue()
_pending = {}
_pending_lock = threading.Lock()
_last_text = None
_last_at = 0.0
_worker = None
_worker_lock = threading.Lock()

_current_proc = None
_current_lock = threading.Lock()

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(script, timeout=15):
    """执行一段 PowerShell 并返回 stdout；记录当前进程以便中断时终止。"""
    global _current_proc
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW)
    with _current_lock:
        _current_proc = proc
    try:
        out, _ = proc.communicate(timeout=timeout)
        return out.decode("utf-8", "ignore")
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return ""
    finally:
        with _current_lock:
            if _current_proc is proc:
                _current_proc = None


def stop_current():
    """中断正在播放的语音进程（训练结束/关闭语音时调用）。"""
    with _current_lock:
        proc = _current_proc
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


def settings():
    """读取当前音色设置；文件不存在或损坏时回退默认值。"""
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError, TypeError):
        pass
    # 历史默认音色是机械感很强的 Huihui，升级后自动切到神经网络音色。
    # 家长如果之后明确选了 SAPI 音色，则尊重文件里的选择。
    if cfg["voice"] in LEGACY_VOICES:
        cfg["voice"] = DEFAULTS["voice"]
    return cfg


def save_settings(data):
    """只接受已知字段，写盘后立即生效（下次播报读取新配置）。"""
    cfg = settings()
    for key in DEFAULTS:
        if key in data:
            cfg[key] = data[key]
    try:
        cfg["rate"] = max(-10, min(10, int(cfg["rate"])))
        cfg["volume"] = max(0, min(100, int(cfg["volume"])))
        cfg["voice"] = str(cfg["voice"])[:120]
    except (ValueError, TypeError):
        cfg.update(DEFAULTS)
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def installed_voices():
    """列出系统已安装的 SAPI 音色（进程内缓存，避免每次播报都查询系统）。"""
    global _SAPI_VOICES
    if _SAPI_VOICES is not None:
        return list(_SAPI_VOICES)
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        names = [line.strip() for line in _ps(script).splitlines() if line.strip()]
    except Exception:
        names = []
    _SAPI_VOICES = names or ["Microsoft Huihui Voice"]
    return list(_SAPI_VOICES)


def available_voices():
    """下拉选项：神经网络自然音色优先，其后是系统 SAPI 音色。"""
    options = [
        {"value": value, "label": label, "engine": "neural"}
        for value, label in NEURAL_VOICES
    ]
    for name in installed_voices():
        if any(o["value"] == name for o in options):
            continue
        options.append({"value": name, "label": name, "engine": "sapi"})
    return options


def set_enabled(flag):
    """训练启动时由前端显式传入；False 时立即停止播报并清空待播队列。"""
    global _enabled
    _enabled = bool(flag)
    if not _enabled:
        _clear_queue()
        stop_current()


def is_enabled():
    return _enabled


def recording_path(key):
    if key not in RESULT_KEYS:
        return None
    return os.path.join(VOICE_DIR, f"{key}.wav")


def _play_file(path):
    safe = path.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$p=New-Object System.Media.SoundPlayer('%s');$p.PlaySync()" % safe
    )
    _ps(script)


def _edge_rate(rate):
    """SAPI 的 -10~10 映射到 edge-tts 的百分比语速。"""
    return "%+d%%" % (max(-10, min(10, int(rate))) * 10)


def _edge_volume(volume):
    """edge-tts 的音量是相对 100% 的偏移量。"""
    return "%+d%%" % (max(0, min(100, int(volume))) - 100)


def _neural_cache_path(text, voice, rate, volume):
    key = f"{text}|{voice}|{rate}|{volume}".encode("utf-8")
    digest = hashlib.sha256(key).hexdigest()[:24]
    return os.path.join(_TTS_CACHE_DIR, f"{digest}.mp3")


def _synthesize_neural(text, voice, rate, volume):
    """用 edge-tts 生成自然语音，命中缓存时不再联网。"""
    try:
        import edge_tts
    except ImportError as e:
        raise RuntimeError("未安装 edge-tts，无法使用自然音色") from e
    path = _neural_cache_path(text, voice, rate, volume)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path
    os.makedirs(_TTS_CACHE_DIR, exist_ok=True)
    tmp = path + ".part"
    communicate = edge_tts.Communicate(
        text, voice, rate=_edge_rate(rate), volume=_edge_volume(volume))
    asyncio.run(communicate.save(tmp))
    if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        raise RuntimeError("自然语音合成结果为空")
    os.replace(tmp, path)
    return path


def _play_media(path):
    """用 Windows Media Player 同步播放 mp3；不可用时交给系统默认播放器。"""
    safe = path.replace("'", "''")
    states = ",".join(str(s) for s in _PLAY_STATES)
    script = (
        "$w=New-Object -ComObject WMPlayer.OCX;"
        "$w.URL='%s';"
        "for($i=0;$i -lt 100 -and $w.playState -ne 1;$i++){Start-Sleep -Milliseconds 100};"
        "$w.controls.play();"
        "for($i=0;$i -lt 900 -and ($w.playState -eq %s);$i++){Start-Sleep -Milliseconds 100};"
        "$w.close()"
        % (safe, " -or $w.playState -eq ".join(states.split(",")))
    )
    try:
        _ps(script, timeout=100)
    except Exception:
        starter = getattr(os, "startfile", None)
        if starter:
            starter(path)


def _sapi_voice_name(voice):
    """选择的 SAPI 音色不存在时，退到已安装的中文音色，避免静默用错声音。"""
    names = installed_voices()
    if voice in names:
        return voice
    lowered = [n for n in names if "huihui" in n.lower() or "yaoyao" in n.lower()]
    if lowered:
        return lowered[0]
    chinese = [n for n in names if "chinese" in n.lower() or "中文" in n]
    return chinese[0] if chinese else (names[0] if names else voice)


def _play_sapi(text, cfg):
    voice = _sapi_voice_name(str(cfg["voice"])).replace("'", "''")
    safe = str(text).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "try { $s.SelectVoice('%s') } catch {};"
        "$s.Rate=%d;$s.Volume=%d;$s.Speak('%s')"
        % (voice, cfg["rate"], cfg["volume"], safe)
    )
    _ps(script)


def _play_with_config(text, cfg):
    voice = str(cfg["voice"])
    if voice in NEURAL_IDS or voice.startswith("zh-"):
        try:
            path = _synthesize_neural(text, voice, cfg["rate"], cfg["volume"])
            _play_media(path)
            return
        except Exception as e:
            print(f"[tts] 自然语音不可用，回退系统语音: {e}", flush=True)
    _play_sapi(text, cfg)


def _play(text):
    """按当前设置播报；保持单参数签名以兼容现有调用与自检脚本。"""
    try:
        _play_with_config(text, settings())
    except Exception as e:
        print(f"[tts] 播放失败: {e}", flush=True)


def preview(text, voice=None, rate=None, volume=None):
    """试听指定音色，不受训练播报开关和家长录音影响。"""
    if not text or not str(text).strip():
        return {"ok": False, "msg": "试听内容不能为空"}
    cfg = settings()
    for key, value in (("voice", voice), ("rate", rate), ("volume", volume)):
        if value is not None and value != "":
            cfg[key] = value
    with _play_lock:
        _play_with_config(str(text).strip(), cfg)
    return {"ok": True, "voice": cfg["voice"]}


def _clear_queue():
    with _pending_lock:
        while True:
            try:
                _queue.get_nowait()
            except queue.Empty:
                break
            else:
                _queue.task_done()
        _pending.clear()


def _worker_loop():
    while True:
        item = _queue.get()
        try:
            if item is None:
                break
            text, key = item
            if not _enabled:
                continue
            with _play_lock:
                path = recording_path(key) if key else None
                if path and os.path.isfile(path):
                    try:
                        _play_file(path)
                        continue
                    except Exception:
                        pass  # 录音损坏时回退到合成语音
                _play(text)
        finally:
            with _pending_lock:
                _pending.pop(item, None)
            _queue.task_done()


def _ensure_worker():
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(
                target=_worker_loop, daemon=True, name="tts-worker")
            _worker.start()


def speak(text, key=None):
    """把一句提示放入播报队列（立即返回），由工作线程按顺序逐句播放。

    key 命中家长录音时优先播放录音；队列内相同文本、或 2 秒内重复的同一句
    指令会被跳过，避免同一指令反复触发叠音。
    """
    global _last_text, _last_at
    if not _enabled or not text:
        return
    text = str(text).strip()
    if not text:
        return

    now = time.monotonic()
    item = (text, key)
    with _pending_lock:
        if item in _pending:
            return
        if text == _last_text and now - _last_at < _DEDUP_WINDOW_SEC:
            return
        _pending[item] = now
        _last_text = text
        _last_at = now

    _ensure_worker()
    _queue.put(item)
