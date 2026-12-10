# -*- coding: utf-8 -*-
"""动作识别量化评估：分动作 Precision / Recall / F1 + 交叉误报矩阵 + 置信度阈值扫描。

两种口径：
- 单帧规则口径：直接调用 detect_actions_with_scores，衡量规则本身；
- 生产链路口径：调用 ActionTracker（3 帧稳定确认 + 拍手骤降防伪 + 帧号去重），
  与训练实际运行路径一致，衡量家长真正看到的识别结果。
  内置样本是彼此独立的姿态，不是连续视频帧，因此不跑生产链路口径。

两种数据：
1. 内置合成样本（默认）：来自 tests/test_action_engine.py 的标注姿态，
   用于回归检测规则是否被改动破坏；
2. 真实标注 JSONL：每行
   {"timestamp":"...", "frame_id":123, "landmarks": {...}, "hands": {...}, "labels": ["动作id"]}。
   labels 可为空数组；landmarks 为 33 个 MediaPipe Pose 关键点（索引 0~32）；
   hands 可选，含 21 点手部关键点时会自动参与规则判定。

用法：
    python tests/evaluate_recognition.py
    python tests/evaluate_recognition.py --dataset data/labeled/pose_eval.jsonl
    python tests/evaluate_recognition.py --dataset data/labeled/pose_eval.jsonl --mode tracker

输出：
    logs/recognition_eval.csv       每帧预测、命中情况与置信度
    docs/recognition_eval.md        两种口径的指标、交叉误报与置信度阈值扫描
"""

import argparse
import csv
import datetime
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vision"))

from action_engine import ActionTracker, Pt, detect_actions_with_scores  # noqa: E402


def detect_actions(lms, **kwargs):
    """兼容旧调用方（如 test_dataset_tools.py）：只返回动作 id 列表。"""
    return detect_actions_with_scores(lms, **kwargs)[0]


DEFAULT_DATASET = "builtin"
CSV_PATH = os.path.join(ROOT, "logs", "recognition_eval.csv")
MD_PATH = os.path.join(ROOT, "docs", "recognition_eval.md")


def builtin_dataset():
    """从动作单测的合成标注样本构造评估数据（非真实儿童数据）。"""
    tests_dir = os.path.join(ROOT, "tests")
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    import test_action_engine as fixtures  # noqa: E402
    rows = []
    for name, spec in fixtures.SAMPLE.items():
        pose = dict(fixtures.NEUTRAL)
        pose.update(spec["pose"])
        rows.append({
            "source": f"builtin:{name}",
            "landmarks": {str(i): list(pose[i]) for i in range(33)},
            "labels": [name],
        })
    rows.append({
        "source": "builtin:neutral",
        "landmarks": {str(i): list(fixtures.NEUTRAL[i]) for i in range(33)},
        "labels": ["stand_up", "arms_down"],
    })
    return rows


def load_dataset(path):
    if not path or path == DEFAULT_DATASET:
        return builtin_dataset(), "内置合成标注样本"
    rows = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            rows.append({
                "source": obj.get("source", f"jsonl:{lineno}"),
                "timestamp": obj.get("timestamp"),
                "frame_id": obj.get("frame_id", lineno),
                "landmarks": obj["landmarks"],
                "hands": obj.get("hands") or {},
                "labels": list(obj.get("labels") or []),
            })
    return rows, path


def to_landmarks(raw):
    out = []
    for i in range(33):
        v = raw[str(i)] if str(i) in raw else raw[i]
        v = list(v)
        if len(v) == 2:
            v += [0.0, 1.0]
        elif len(v) == 3:
            v += [1.0]
        out.append(Pt(float(v[0]), float(v[1]), float(v[2]), float(v[3])))
    return out


def to_hands(raw):
    """{'L': [[x,y,z,vis], ...], 'R': ...} -> {'L': [Pt...], 'R': [Pt...]}。"""
    out = {}
    for side, pts in (raw or {}).items():
        converted = []
        for p in pts:
            p = list(p)
            if len(p) == 2:
                p += [0.0, 1.0]
            elif len(p) == 3:
                p += [1.0]
            converted.append(Pt(float(p[0]), float(p[1]),
                                float(p[2]), float(p[3])))
        out[side] = converted
    return out


def _frame_time(row, fallback):
    """把采集时间（ISO 字符串）转成秒；缺失时按 15 FPS 递增。"""
    ts = row.get("timestamp")
    if isinstance(ts, str):
        try:
            return datetime.datetime.fromisoformat(ts).timestamp()
        except (ValueError, TypeError):
            pass
    return fallback


def evaluate(rows, mode="frame"):
    """mode='frame' 单帧规则；mode='tracker' 生产链路（稳定帧/防伪/去重）。

    返回 (per_action, crosstalk, frame_rows, conf_rows)；conf_rows 供阈值扫描。
    """
    per_action = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    crosstalk = Counter()
    frame_rows = []
    conf_rows = []
    tracker = ActionTracker() if mode == "tracker" else None
    seen_frames = set()
    fallback = 0.0
    for i, row in enumerate(rows):
        if tracker is not None:
            fid = row.get("frame_id", i)
            if fid in seen_frames:
                continue  # 与训练一致：同一帧只消费一次
            seen_frames.add(fid)
        lms = to_landmarks(row["landmarks"])
        hands = to_hands(row.get("hands"))
        now = _frame_time(row, fallback)
        fallback = now + 1.0 / 15.0
        if tracker is not None:
            hits = tracker.detect(lms, now=now, hands=hands, frame_id=fid)
            scores = dict(tracker.last_scores)
        else:
            hits, scores = detect_actions_with_scores(lms, hands=hands)
        predicted = set(hits)
        labels = set(row["labels"])
        for aid in labels & predicted:
            per_action[aid]["tp"] += 1
        for aid in labels - predicted:
            per_action[aid]["fn"] += 1
        for aid in predicted - labels:
            per_action[aid]["fp"] += 1
            if labels:
                for truth in labels:
                    crosstalk[(truth, aid)] += 1
        frame_rows.append({
            "source": row["source"],
            "labels": "|".join(sorted(labels)),
            "predicted": "|".join(sorted(predicted)),
            "tp": "|".join(sorted(labels & predicted)),
            "fn": "|".join(sorted(labels - predicted)),
            "fp": "|".join(sorted(predicted - labels)),
            "confidence": "|".join(
                f"{k}:{v:.2f}" for k, v in sorted(scores.items())),
            "mode": mode,
        })
        # 阈值扫描只用冲突消解后真正输出的动作，避免把被压制的候选算成误报
        conf_rows.append({
            "labels": labels,
            "scores": {k: v for k, v in scores.items() if k in predicted},
        })
    return per_action, crosstalk, frame_rows, conf_rows


def sweep_thresholds(conf_rows, thresholds=(0.50, 0.60, 0.70, 0.80, 0.90)):
    """扫描判定阈值：仅接受连续置信度 >= 阈值的命中，观察 P/R/F1 变化。"""
    out = []
    for t in thresholds:
        counts = {"tp": 0, "fp": 0, "fn": 0}
        for row in conf_rows:
            predicted = {a for a, c in row["scores"].items() if c >= t}
            labels = row["labels"]
            counts["tp"] += len(labels & predicted)
            counts["fn"] += len(labels - predicted)
            counts["fp"] += len(predicted - labels)
        out.append((t, counts, prf(counts)))
    return out


def prf(counts):
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f1


def summarise(per_action):
    totals = {"tp": 0, "fp": 0, "fn": 0}
    for c in per_action.values():
        for k in totals:
            totals[k] += c[k]
    micro = prf(totals)
    macro = tuple(sum(prf(c)[i] for c in per_action.values()) /
                  len(per_action) if per_action else 0.0 for i in range(3))
    return totals, micro, macro


def _summary_block(per_action, title):
    totals, micro, macro = summarise(per_action)
    lines = [
        f"### {title}", "",
        "| 口径 | Precision | Recall | F1 |",
        "|---|---:|---:|---:|",
        "| Micro | {:.3f} | {:.3f} | {:.3f} |".format(*micro),
        "| Macro | {:.3f} | {:.3f} | {:.3f} |".format(*macro),
        "",
        f"合计：TP={totals['tp']}，FP={totals['fp']}，FN={totals['fn']}",
        "",
        "| 动作 | 支持数 | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for aid in sorted(per_action):
        c = per_action[aid]
        p, r, f1 = prf(c)
        support = c["tp"] + c["fn"]
        lines.append(
            "| {} | {} | {} | {} | {} | {:.3f} | {:.3f} | {:.3f} |".format(
                aid, support, c["tp"], c["fp"], c["fn"], p, r, f1))
    return lines, totals, micro, macro


def write_outputs(frame_result, tracker_result, source_name, sweeps):
    """frame_result / tracker_result 均为 (per_action, crosstalk, frame_rows, conf_rows)。"""
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(MD_PATH), exist_ok=True)
    all_rows = list(frame_result[2]) + (list(tracker_result[2]) if tracker_result else [])
    with open(CSV_PATH, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "source", "mode", "labels", "predicted", "tp", "fn", "fp", "confidence"])
        writer.writeheader()
        writer.writerows(all_rows)

    lines = [
        "# 动作识别量化评估", "",
        f"- 数据来源：{source_name}",
        f"- 单帧规则口径标注帧数：{len(frame_result[2])}",
    ]
    if tracker_result:
        lines.append(f"- 生产链路口径标注帧数：{len(tracker_result[2])}")
    lines += [
        "- 口径：逐帧动作 id 集合对比；多动作标签按集合计算 TP/FP/FN。",
        "- 生产链路口径与训练一致：3 帧稳定确认、拍手骤降防伪、同帧只消费一次；",
        "  独立姿态样本（内置数据）不是连续视频帧，不跑该口径。",
        "- 注意：内置样本是合成姿态（回归用），不是真实儿童数据；",
        "  真实精度请用摄像头采集的 JSONL 标注数据。", "",
        "## 一、单帧规则口径", "",
    ]
    f_lines, f_totals, f_micro, f_macro = _summary_block(frame_result[0], "汇总")
    lines += f_lines
    lines += ["", "## 二、生产链路口径（ActionTracker）", ""]
    if tracker_result:
        t_lines, t_totals, t_micro, t_macro = _summary_block(tracker_result[0], "汇总")
        lines += t_lines
    else:
        lines.append("内置样本为彼此独立的姿态，非连续帧序列，不适用本口径。")
        t_totals = t_micro = t_macro = None

    lines += ["", "## 三、置信度阈值扫描（单帧规则口径）", "",
              "仅接受连续置信度 ≥ 阈值的命中；阈值越高误报越少、漏报可能越多。", "",
              "| 阈值 | TP | FP | FN | Precision | Recall | F1 |",
              "|---:|---:|---:|---:|---:|---:|---:|"]
    best_t, best_f1 = None, -1.0
    for t, counts, (p, r, f1) in sweeps:
        lines.append("| {:.2f} | {} | {} | {} | {:.3f} | {:.3f} | {:.3f} |".format(
            t, counts["tp"], counts["fp"], counts["fn"], p, r, f1))
        if f1 > best_f1:
            best_t, best_f1 = t, f1
    lines += ["", f"内置基准 F1 最高阈值为 **{best_t:.2f}**（F1={best_f1:.3f}）；"
              "生产链路自 v3.17 起按灵敏度使用 0.52 / 0.52 / 0.54，"
              "两者口径不同，不可直接等同。", ""]

    lines += ["## 四、交叉误报（真实标签 → 误报动作）", ""]
    for title, result in (("单帧规则口径", frame_result), ("生产链路口径", tracker_result)):
        if not result:
            continue
        lines += [f"**{title}**", "", "| 真实动作 | 误报动作 | 次数 |", "|---|---|---:|"]
        for (truth, wrong), n in result[1].most_common(30):
            lines.append(f"| {truth} | {wrong} | {n} |")
        if not result[1]:
            lines.append("| — | — | 0 |")
        lines.append("")
    with open(MD_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return (f_totals, f_micro, f_macro), (t_totals, t_micro, t_macro)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=DEFAULT_DATASET,
                        help="'builtin' 或标注 JSONL 路径")
    parser.add_argument("--mode", choices=("both", "frame", "tracker"), default="both",
                        help="评估口径：both=两种都跑（内置样本自动跳过 tracker）")
    args = parser.parse_args()
    rows, name = load_dataset(args.dataset)
    is_builtin = args.dataset == DEFAULT_DATASET
    frame_result = evaluate(rows, mode="frame") if args.mode in ("both", "frame") else None
    tracker_result = (None if is_builtin or args.mode == "frame"
                      else evaluate(rows, mode="tracker"))
    frame_result = frame_result or evaluate(rows, mode="frame")
    sweeps = sweep_thresholds(frame_result[3])
    (f_totals, f_micro, f_macro), _ = write_outputs(
        frame_result, tracker_result, name, sweeps)
    print(f"数据源: {name}")
    print(f"单帧口径标注帧数: {len(frame_result[2])}")
    print("单帧 Micro P/R/F1: {:.3f}/{:.3f}/{:.3f}".format(*f_micro))
    print("单帧 Macro P/R/F1: {:.3f}/{:.3f}/{:.3f}".format(*f_macro))
    print(f"单帧 TP={f_totals['tp']} FP={f_totals['fp']} FN={f_totals['fn']}")
    if tracker_result:
        totals, micro, macro = summarise(tracker_result[0])
        print(f"生产链路口径标注帧数: {len(tracker_result[2])}")
        print("生产链路 Micro P/R/F1: {:.3f}/{:.3f}/{:.3f}".format(*micro))
        print(f"生产链路 TP={totals['tp']} FP={totals['fp']} FN={totals['fn']}")
    best_t, best = max(((t, p[2]) for t, _, p in sweeps), key=lambda x: x[1])
    print(f"F1 最高的置信度阈值: {best_t:.2f} (F1={best:.3f})")
    print(f"明细: {CSV_PATH}")
    print(f"报告: {MD_PATH}")


if __name__ == "__main__":
    main()
