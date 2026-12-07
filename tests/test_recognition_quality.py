# -*- coding: utf-8 -*-
"""识别质量相关单元测试：自适应平滑 / 多人锁定 / 手部关联 / 置信度门槛。"""

import math
import os
import sys
from collections import namedtuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "vision"))

import action_engine  # noqa: E402
from pose_utils import (  # noqa: E402
    AdaptiveLandmarkSmoother, associate_hands, select_primary_pose,
)
from services.training_service import SENSITIVITY  # noqa: E402

Pt = namedtuple("Pt", ["x", "y", "z", "visibility"])


def _lms(n=33, x=0.5, y=0.5):
    return [Pt(x, y, 0.0, 1.0) for _ in range(n)]


def test_adaptive_smoother_follows_fast_motion():
    slow_base = _lms()
    fast_base = _lms()
    slow_new = list(slow_base)
    slow_new[0] = Pt(0.52, 0.5, 0.0, 1.0)
    fast_new = list(fast_base)
    fast_new[0] = Pt(0.70, 0.5, 0.0, 1.0)

    slow_smoother = AdaptiveLandmarkSmoother()
    fast_smoother = AdaptiveLandmarkSmoother()
    slow_smoother.update(slow_base)
    fast_smoother.update(fast_base)
    out_slow = slow_smoother.update(slow_new, dt=1.0 / 30.0)
    out_fast = fast_smoother.update(fast_new, dt=1.0 / 30.0)
    err_fast = abs(out_fast[0].x - 0.70) / 0.20
    err_slow = abs(out_slow[0].x - 0.52) / 0.02
    assert err_fast < err_slow


def test_select_primary_pose_prefers_larger_and_centered():
    small = _lms()
    for i in range(33):
        small[i] = Pt(0.1 + (i % 3) * 0.01, 0.1 + (i % 3) * 0.01, 0.0, 1.0)
    big = _lms()
    for i in range(33):
        big[i] = Pt(0.3 + (i % 6) * 0.08, 0.25 + (i % 6) * 0.08, 0.0, 1.0)
    assert select_primary_pose([small, big]) is big
    assert select_primary_pose([]) is None


def test_associate_hands_by_wrist_distance():
    pose = _lms()
    pose[15] = Pt(0.7, 0.5, 0.0, 1.0)   # L 手腕在画面右侧
    pose[16] = Pt(0.3, 0.5, 0.0, 1.0)   # R 手腕在画面左侧
    hand_left = [Pt(0.7, 0.45, 0.0, 1.0) for _ in range(21)]
    hand_right = [Pt(0.3, 0.45, 0.0, 1.0) for _ in range(21)]
    hands = associate_hands([hand_right, hand_left], pose)
    assert hands["L"] is hand_left
    assert hands["R"] is hand_right


def test_action_tracker_min_score_gate():
    old = action_engine.detect_actions_with_scores
    lms = _lms()
    try:
        action_engine.detect_actions_with_scores = lambda *a, **kw: (
            ["raise_left"], {"raise_left": 0.45})
        loose = action_engine.ActionTracker(actions=[], stable_frames=1,
                                            min_score=0.4)
        strict = action_engine.ActionTracker(actions=[], stable_frames=1,
                                             min_score=0.5)
        assert loose.detect(lms, 1.0, frame_id=1) == ["raise_left"]
        assert strict.detect(lms, 1.0, frame_id=1) == []
    finally:
        action_engine.detect_actions_with_scores = old


def test_sensitivity_thresholds_are_calibrated():
    # 内置标注基准：置信度门槛超过 0.54 后召回明显下降，0.65 只剩 0.424。
    assert SENSITIVITY["relaxed"]["min_score"] == 0.52
    assert SENSITIVITY["standard"]["min_score"] == 0.52
    assert SENSITIVITY["strict"]["min_score"] == 0.54
    assert SENSITIVITY["strict"]["amplitude"] > SENSITIVITY["standard"]["amplitude"]
    assert SENSITIVITY["strict"]["stable"] > SENSITIVITY["standard"]["stable"]


def main():
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"ALL PASS ({len(tests)})")


if __name__ == "__main__":
    main()
