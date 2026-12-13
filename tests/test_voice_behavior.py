# -*- coding: utf-8 -*-
"""语音开关 / 个性化录音 / 推荐计划路由的行为自检（不播放真实声音）。"""

import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import tts  # noqa: E402
from services.training_service import training  # noqa: E402

calls = []
tts._play = lambda text: calls.append(("tts", text))
tts._play_file = lambda path: calls.append(("file", path))


def wait():
    for _ in range(30):
        if calls:
            return
        time.sleep(0.02)


def test_voice_toggle():
    calls.clear()
    tts.set_enabled(False)
    tts.speak("不该出声", key="start")
    time.sleep(0.1)
    assert not calls, "关闭语音后不应有任何播报"

    calls.clear()
    tts.set_enabled(True)
    tts.speak("该出声")
    wait()
    assert calls and calls[0][0] == "tts", "开启后应回退到合成语音"


def test_recording_first():
    calls.clear()
    tmp = tempfile.mkdtemp()
    old_dir = tts.VOICE_DIR
    tts.VOICE_DIR = tmp
    try:
        with open(os.path.join(tmp, "start.wav"), "wb") as f:
            f.write(b"fake wav")
        tts.speak("合成语音", key="start")
        wait()
        assert calls and calls[0][0] == "file", "家长录音存在时应优先播放录音"
    finally:
        tts.VOICE_DIR = old_dir


def test_prompt_level_decoupling():
    assert training._voice_on(None, 0) is False
    assert training._voice_on(None, 1) is False
    assert training._voice_on(None, 2) is True
    assert training._voice_on(False, 2) is False
    assert training._voice_on(True, 0) is True


def test_recommend_route_uses_plan_mode():
    from api.training import StartPlanRequest, start_plan_impl
    captured = {}
    old = training.start_plan
    training.start_plan = lambda *a, **kw: captured.update(args=a, kwargs=kw) or {"ok": True}
    try:
        r = start_plan_impl(StartPlanRequest(
            task_ids=["a", "b"], reps=[2, 1], prompt_level=3,
            voice_enabled=True, sensitivity="strict"))
        assert r["ok"] is True
        assert captured["args"][0] == ["a", "b"]
        assert captured["args"][5] == [2, 1]
        assert captured["args"][6] is True
        assert captured["args"][7] == "strict"
    finally:
        training.start_plan = old


def test_sensitivity_levels():
    old = (training.sensitivity, training.miss_tolerance, training.effective)
    try:
        training.effective = {}
        training._set_sensitivity("relaxed")
        relaxed = training._make_action_tracker("raise_right")
        assert relaxed.stable_frames == 2
        assert relaxed.amplitude_scale < 1.0
        assert all(a.get("min_visibility") == 0.3 for a in relaxed.actions)

        training._set_sensitivity("standard")
        standard = training._make_action_tracker("raise_right")
        assert standard.stable_frames == 3
        assert standard.amplitude_scale == 1.0

        training._set_sensitivity("strict")
        strict = training._make_action_tracker("raise_right")
        assert strict.stable_frames == 4
        assert strict.amplitude_scale > 1.0
        assert strict.actions[0].get("min_visibility") == 0.50
    finally:
        training.sensitivity, training.miss_tolerance, training.effective = old


def test_preview_bypasses_toggle_and_recording():
    old_play = tts._play_with_config
    old_dir = tts.VOICE_DIR
    tmp = tempfile.mkdtemp()
    calls.clear()
    tts._play_with_config = lambda text, cfg: calls.append(("preview", text, cfg["voice"]))
    tts.set_enabled(False)
    tts.VOICE_DIR = tmp
    try:
        with open(os.path.join(tmp, "start.wav"), "wb") as f:
            f.write(b"fake wav")
        result = tts.preview("这是试听", voice="zh-CN-YunxiNeural")
        assert result["ok"] is True
        assert calls == [("preview", "这是试听", "zh-CN-YunxiNeural")]
    finally:
        tts.VOICE_DIR = old_dir
        tts._play_with_config = old_play


def test_preview_overrides_settings():
    old_play = tts._play_with_config
    old_settings = tts.settings
    captured = {}
    tts._play_with_config = lambda text, cfg: captured.update(text=text, cfg=dict(cfg))
    tts.settings = lambda: {"voice": "old", "rate": 0, "volume": 50}
    try:
        tts.preview("你好", voice="zh-CN-XiaoxiaoNeural", rate=2, volume=80)
        assert captured["cfg"] == {
            "voice": "zh-CN-XiaoxiaoNeural", "rate": 2, "volume": 80,
        }
    finally:
        tts.settings = old_settings
        tts._play_with_config = old_play


def test_available_voices_and_edge_mapping():
    old_installed = tts.installed_voices
    tts.installed_voices = lambda: ["Microsoft Huihui Voice"]
    try:
        options = tts.available_voices()
        assert options[0]["engine"] == "neural"
        assert any(o["value"] == "zh-CN-XiaoxiaoNeural" for o in options)
        assert any(o["value"] == "Microsoft Huihui Voice" for o in options)
    finally:
        tts.installed_voices = old_installed
    assert tts._edge_rate(-5) == "-50%"
    assert tts._edge_volume(100) == "+0%"


def main():
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"ALL PASS ({len(tests)})")


if __name__ == "__main__":
    main()
