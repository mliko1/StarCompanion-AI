# -*- coding: utf-8 -*-
"""评估脚本单测：双口径、帧去重、时间戳解析与置信度阈值扫描。

运行：python tests/test_evaluate_recognition.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "vision"))

import evaluate_recognition as er  # noqa: E402


def test_frame_time_parsing():
    raw = "2026-11-29T10:00:00"
    ts = er._frame_time({"timestamp": raw}, 0.0)
    assert ts > 1_700_000_000, ts
    assert er._frame_time({"timestamp": "bad"}, 12.0) == 12.0
    assert er._frame_time({}, 12.0) == 12.0


def test_threshold_sweep_matches_default_on_builtin():
    rows = er.builtin_dataset()
    _, _, _, conf_rows = er.evaluate(rows, mode="frame")
    sweeps = er.sweep_thresholds(conf_rows, thresholds=(0.50,))
    t, counts, (p, r, f1) = sweeps[0]
    assert t == 0.50
    assert counts["tp"] == 33 and counts["fp"] == 3 and counts["fn"] == 0
    assert abs(p - 0.917) < 0.002 and abs(f1 - 0.957) < 0.002


def test_tracker_mode_deduplicates_same_frame():
    rows = er.builtin_dataset()
    seq = []
    fid = 100
    for row in rows[:5]:
        for _ in range(3):
            item = dict(row)
            item["frame_id"] = fid
            item["timestamp"] = "2026-11-29T10:00:00"
            seq.append(item)
        fid += 1
    # 每个动作重复 3 行同帧号：生产链路口径只消费一次
    _, _, frame_rows, _ = er.evaluate(seq, mode="tracker")
    assert len(frame_rows) == 5, len(frame_rows)


def test_tracker_mode_requires_stable_frames():
    rows = er.builtin_dataset()
    raise_row = next(r for r in rows if r["labels"] == ["raise_right"])
    seq = []
    for i in range(3):
        item = dict(raise_row)
        item["frame_id"] = 200 + i
        item["timestamp"] = f"2026-11-29T10:00:0{i}"
        seq.append(item)
    per_action, _, frame_rows, _ = er.evaluate(seq, mode="tracker")
    assert len(frame_rows) == 3
    # 单帧不输出、两帧不满足稳定门槛、第三帧确认
    assert frame_rows[0]["predicted"] == ""
    assert frame_rows[1]["predicted"] == ""
    assert "raise_right" in frame_rows[2]["predicted"]
    assert per_action["raise_right"]["tp"] == 1


def main():
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS:", t.__name__)
    print(f"test_evaluate_recognition：{len(tests)}/{len(tests)} 通过")


if __name__ == "__main__":
    main()
