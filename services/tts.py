# -*- coding: utf-8 -*-
"""语音播报服务：训练过程中的实时语音指令。

- 是否播报由 set_enabled() 显式控制（默认关闭），不再与「提示等级」混淆；
- 音色 / 语速 / 音量由家长在「档案与设置」里选择，存 data/voice_settings.json；
- 家长录制语音（data/voice/<key>.wav）存在时优先播放录音，否则才用 Windows SAPI 合成；
- 播报串行执行，避免多个指令声音重叠。
"""

import json
import os
import subprocess
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICE_DIR = os.path.join(ROOT, "data", "voice")
SETTINGS_PATH = os.path.join(ROOT, "data", "voice_settings.json")

DEFAULTS = {"voice": "Microsoft Huihui Voice", "rate": -1, "volume": 100}
RESULT_KEYS = ("start", "next", "praise", "retry", "uncertain", "finish")

_play_lock = threading.Lock()
_enabled = False

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(script, timeout=15):
    """执行一段 PowerShell 并返回 stdout（静默窗口）。"""
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, timeout=timeout,
        creationflags=_CREATE_NO_WINDOW).stdout.decode("utf-8", "ignore")


def settings():
    """读取当前音色设置；文件不存在或损坏时回退默认值。"""
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError, TypeError):
        pass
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
    """列出系统已安装的 SAPI 中文/全部音色，供家长下拉选择。"""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        names = [line.strip() for line in _ps(script).splitlines() if line.strip()]
    except Exception:
        names = []
    return names or [DEFAULTS["voice"]]


def set_enabled(flag):
    """训练启动时由前端显式传入；False 时所有语音播报直接跳过。"""
    global _enabled
    _enabled = bool(flag)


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


def _play(text):
    cfg = settings()
    voice = str(cfg["voice"]).replace("'", "''")
    safe = str(text).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "try { $s.SelectVoice('%s') } catch {};"
        "$s.Rate=%d;$s.Volume=%d;$s.Speak('%s')"
        % (voice, cfg["rate"], cfg["volume"], safe)
    )
    try:
        _ps(script)
    except Exception as e:
        print(f"[tts] 播放失败: {e}", flush=True)


def speak(text, key=None):
    """播报一句提示；key 命中家长录音时优先播放录音。"""
    if not _enabled or not text:
        return

    def _run():
        with _play_lock:
            path = recording_path(key) if key else None
            if path and os.path.isfile(path):
                try:
                    _play_file(path)
                    return
                except Exception:
                    pass  # 录音损坏时回退到合成语音
            _play(text)

    threading.Thread(target=_run, daemon=True).start()
