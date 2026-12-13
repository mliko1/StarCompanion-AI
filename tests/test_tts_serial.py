# -*- coding: utf-8 -*-
"""语音播报串行化自检：不并发、按入队顺序播放、短时间内重复指令去重。

运行：python tests/test_tts_serial.py
（用假的播放函数计时，不会真的发声）
"""

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import services.tts as tts  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS" if ok else "FAIL"), name, detail)


def main():
    calls = []
    active = [0]
    max_active = [0]
    lock = threading.Lock()

    def fake_play(text):
        with lock:
            active[0] += 1
            max_active[0] = max(max_active[0], active[0])
        time.sleep(0.2)
        with lock:
            calls.append(text)
            active[0] -= 1

    tts._play = fake_play
    tts._last_text = None
    tts._last_at = 0.0

    tts.speak("训练开始")
    tts.speak("第一轮")
    tts.speak("第一轮")          # 队列中已有，应跳过
    tts.speak("第二轮")
    tts.speak("训练结束")
    time.sleep(1.6)

    check("按入队顺序逐句播放", calls == ["训练开始", "第一轮", "第二轮", "训练结束"],
          str(calls))
    check("同一时刻只有一句在播", max_active[0] == 1, f"max_active={max_active[0]}")

    tts.speak("训练开始")        # 已超过去重窗口，应再次播放
    time.sleep(0.6)
    check("窗口外重复指令可再次播放", calls[-1] == "训练开始", str(calls))
    check("仍保持单句串行", max_active[0] == 1, f"max_active={max_active[0]}")

    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项：", "，".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
