# -*- coding: utf-8 -*-
"""
星伴AI 声明式动作识别引擎（可无限扩展，加动作=改 JSON，不写代码）

核心思想：人的动作是无限的，不可能逐个手写。因此把动作拆成
"原子特征 + 规则组合"，每个动作只是一条 JSON 规则。

原子特征（每帧从姿态关键点算出一个标量）：
    dy       a.y - b.y      （a 相对 b 的高低，负=更高）
    dx       a.x - b.x      （a 相对 b 的左右）
    dist     a 与 b 的距离
    ratio    dist(a,b) / dist(c,d)  （距离比，对距离远近免疫）
    angle    以 b 为顶点的夹角（度）
    dy_ratio (b.y - a.y) / dist(c,d)（肩宽归一化的高低比，正值= a 比 b 高）
    vis      a 的可见性（置信度）

规则：多个条件 AND 组合，每个条件 {f,a,b[,c,d],op,val}，op ∈ < > <= >=。
动作级字段 min_visibility：该动作所有关键点的可见性门槛（默认 0.3），
用于置信度门控（P1 多条件举手对肩/肘/腕要求更高可见性）。

点引用：整数索引、"mid:i:j"（中点）、"hc:L"/"hc:R"（手掌中心）、
        "chest"/"belly"（胸/腹中心）。

动作定义在 data/actions.json，本引擎只负责解释执行。
"""

import json
import math
import os
from collections import namedtuple

from pose_utils import body_scale, hand_center_21
from action_base import clap_check, ClapCounter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTIONS_JSON = os.path.join(ROOT, "data", "actions.json")

Pt = namedtuple("Pt", ["x", "y", "z", "visibility"])

# 动作级可见性默认门控（原 0.3）。低可见不再直接拒绝，按权重降低置信度。
DEFAULT_MIN_VISIBILITY = 0.2
# 加权置信度命中阈值：几何条件刚过阈值约 0.5，可见度不足时按比例降分。
HIT_CONFIDENCE = 0.45

_OPS = {
    "<": lambda v, t: v < t,
    ">": lambda v, t: v > t,
    "<=": lambda v, t: v <= t,
    ">=": lambda v, t: v >= t,
}

# 个体化幅度缩放作用于「幅度/伸直程度类」特征：
#   dy_ratio 肩宽归一化高低比（举手"手腕高出肩"的核心特征）
#   ratio    距离比（拍手"掌心距/肩宽"的核心特征）
#   angle    关节夹角（举手"手臂伸直"的核心特征，仅放宽 >/>=，见下）
# 方向性（dx）与可见性（vis）等特征不做缩放，避免误判。
AMPLITUDE_FEATURES = {"dy_ratio", "ratio", "angle"}


def _scaled_val(f, op, val, scale):
    """个体化幅度缩放：scale<1 表示孩子动作幅度小，放宽判定。

    op 为 >/>= 时降低阈值、</<= 时提高阈值，保证 scale<1 更宽松；
    scale=1.0 或非幅度类特征时原样返回（默认行为完全不变）。
    angle 的 </<=（如"摸头"肘角<130）不缩放，避免把干扰动作一起放宽；
    只放宽 >/>=（如"举手"肘角>90），适配手臂没完全伸直的孩子。
    """
    if scale == 1.0 or f not in AMPLITUDE_FEATURES:
        return val
    if f == "angle" and op in ("<", "<="):
        return val
    if op in ("<", "<="):
        return val / scale
    return val * scale


def _pt_indices(p, hands=None):
    """返回点引用涉及的关键点索引集合；使用有效手部 21 点时不再依赖 Pose 手点。"""
    if isinstance(p, int):
        return {p}
    if p.startswith("mid:"):
        _, i, j = p.split(":")
        return {int(i), int(j)}
    if p == "hc:L":
        return (set() if hands and hand_center_21(hands.get("L")) is not None
                else {15, 17, 19, 21})
    if p == "hc:R":
        return (set() if hands and hand_center_21(hands.get("R")) is not None
                else {16, 18, 20, 22})
    if p in ("chest", "belly"):
        return {11, 12, 23, 24}
    raise ValueError(f"未知点引用: {p}")


def _resolve(lms, p, hands=None):
    """点引用 -> Pt 坐标；优先使用 MediaPipe Hands 的 21 点掌心。"""
    if isinstance(p, int):
        lm = lms[p]
        return Pt(lm.x, lm.y, lm.z, lm.visibility)
    if p.startswith("mid:"):
        _, i, j = p.split(":")
        i, j = int(i), int(j)
        return Pt((lms[i].x + lms[j].x) / 2, (lms[i].y + lms[j].y) / 2,
                  0.0, min(lms[i].visibility, lms[j].visibility))
    if p in ("hc:L", "hc:R") and hands:
        side = "L" if p == "hc:L" else "R"
        c = hand_center_21(hands.get(side))
        if c is not None:
            return Pt(c[0], c[1], 0.0, 1.0)
    if p == "hc:L":
        idx = [15, 17, 19, 21]
    elif p == "hc:R":
        idx = [16, 18, 20, 22]
    elif p == "chest":
        idx = [11, 12]          # 双肩中点
    else:                        # belly：躯干中心（肩+髋平均）
        idx = [11, 12, 23, 24]
    return Pt(sum(lms[i].x for i in idx) / len(idx),
              sum(lms[i].y for i in idx) / len(idx),
              0.0, min(lms[i].visibility for i in idx))


def _hypot(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


def _angle(a, b, c):
    ba = (a.x - b.x, a.y - b.y)
    bc = (c.x - b.x, c.y - b.y)
    na = math.hypot(*ba)
    nc = math.hypot(*bc)
    if na < 1e-6 or nc < 1e-6:
        return 0.0
    cos = max(-1.0, min(1.0, (ba[0] * bc[0] + ba[1] * bc[1]) / (na * nc)))
    return math.degrees(math.acos(cos))


def _value_threshold(lms, cond, scale=1.0, hands=None, geom_scale=1.0):
    """返回条件的实际值 v 与（个体化缩放后的）阈值 t。"""
    f = cond["f"]
    if f == "dy":
        v = (_resolve(lms, cond["a"], hands).y -
             _resolve(lms, cond["b"], hands).y) * geom_scale
    elif f == "dx":
        v = (_resolve(lms, cond["a"], hands).x -
             _resolve(lms, cond["b"], hands).x) * geom_scale
    elif f == "dist":
        v = _hypot(_resolve(lms, cond["a"], hands),
                   _resolve(lms, cond["b"], hands)) * geom_scale
    elif f == "ratio":
        v = _hypot(_resolve(lms, cond["a"], hands),
                   _resolve(lms, cond["b"], hands)) / \
            max(_hypot(_resolve(lms, cond["c"], hands),
                       _resolve(lms, cond["d"], hands)), 1e-6)
    elif f == "angle":
        v = _angle(_resolve(lms, cond["a"], hands),
                   _resolve(lms, cond["b"], hands),
                   _resolve(lms, cond["c"], hands))
    elif f == "dy_ratio":
        # 肩宽归一化的高低比：(b.y - a.y) / dist(c, d)，正值= a 比 b 高。
        # 对人物远近/体型免疫（P1 多条件举手用）。
        v = (_resolve(lms, cond["b"], hands).y -
             _resolve(lms, cond["a"], hands).y) / \
            max(_hypot(_resolve(lms, cond["c"], hands),
                       _resolve(lms, cond["d"], hands)), 1e-6)
    elif f == "vis":
        # 关键点可见性（置信度），供规则内显式门控。
        v = _resolve(lms, cond["a"], hands).visibility
    else:
        raise ValueError(f"未知特征: {f}")
    return v, _scaled_val(f, cond["op"], cond["val"], scale)


def _eval(lms, cond, scale=1.0, hands=None, geom_scale=1.0):
    v, val = _value_threshold(lms, cond, scale, hands, geom_scale)
    return _OPS[cond["op"]](v, val)


# 条件"Margin"折算成置信度时的尺度：角度用度、其余用归一化坐标
_SCORE_SPAN = {
    "dy": 0.12, "dx": 0.12, "dist": 0.12, "ratio": 0.30,
    "dy_ratio": 0.20, "angle": 30.0, "vis": 0.20,
}


def _cond_score(lms, cond, scale=1.0, hands=None, geom_scale=1.0):
    """单条件连续置信度 0~1：刚过阈值约 0.5，越充分越接近 1。"""
    v, t = _value_threshold(lms, cond, scale, hands, geom_scale)
    margin = t - v if cond["op"] in ("<", "<=") else v - t
    span = _SCORE_SPAN.get(cond["f"], 0.2)
    return max(0.0, min(1.0, 0.5 + margin / (2.0 * span)))


def _point_weight(lm, min_visibility):
    """单关键点可见度权重 0~1。

    低于门控不再直接拒绝：可见度越低权重越小，最终按加权置信度判定。
    出画（坐标越界）额外减半，避免模型"猜"出来的坐标主导判定。
    """
    if lm is None:
        return 0.0
    vis = float(getattr(lm, "visibility", 0.0) or 0.0)
    floor = max(0.05, min_visibility * 0.25)
    w = (vis - floor) / max(min_visibility - floor, 1e-6)
    w = max(0.0, min(1.0, w))
    if not (-0.02 < lm.x < 1.02 and -0.02 < lm.y < 1.02):
        w *= 0.5
    return w


def _needed_points(action, hands=None):
    needed = set()
    for group in action["rules"]:
        for c in group:
            for key in ("a", "b", "c", "d"):
                if key in c:
                    needed |= _pt_indices(c[key], hands)
    return needed


def _visibility_factor(lms, action, hands=None):
    """动作关键点的可见度因子（木桶效应：最差点决定可信度）。"""
    needed = _needed_points(action, hands)
    if not needed:
        return 1.0
    min_vis = action.get("min_visibility", DEFAULT_MIN_VISIBILITY)
    weights = [_point_weight(lms[i] if i < len(lms) else None, min_vis)
               for i in needed]
    return min(weights) if weights else 1.0


def find_action(action_id, actions=None):
    """按动作 id 取动作定义；找不到返回 None。"""
    if not action_id:
        return None
    for a in (actions if actions is not None else load_actions()):
        if a["id"] == action_id:
            return a
    return None


def explain_miss(lms, action, amplitude_scale=1.0, hands=None,
                 normalize_scale=True):
    """未命中诊断：返回最接近命中的条件组、未满足条件与关键点可见性。

    用于训练时输出诊断日志（帧号由调用方补充），便于量化误拒原因。
    """
    if not lms or not action:
        return None
    geom_scale = 1.0 / (body_scale(lms) if normalize_scale else 1.0)
    needed = _needed_points(action, hands)
    visibility = {i: round(float(getattr(lms[i], "visibility", 0.0) or 0.0), 3)
                  for i in sorted(needed) if i < len(lms)}
    best = None
    for group in action["rules"]:
        conds = []
        for c in group:
            v, t = _value_threshold(lms, c, amplitude_scale, hands, geom_scale)
            conds.append({
                "feature": c["f"], "op": c["op"],
                "threshold": round(float(t), 4), "value": round(float(v), 4),
                "ok": bool(_OPS[c["op"]](v, t)),
                "score": round(_cond_score(
                    lms, c, amplitude_scale, hands, geom_scale), 3),
            })
        group_score = min((c["score"] for c in conds), default=0.0)
        if best is None or group_score > best["group_score"]:
            best = {"group_score": group_score, "conditions": conds}
    unmet = [f"{c['feature']}{c['op']}{c['threshold']} "
             f"(\u5b9e\u9645 {c['value']})"
             for c in best["conditions"] if not c["ok"]]
    gate = _visibility_factor(lms, action, hands)
    return {
        "action_id": action["id"],
        "min_visibility": action.get("min_visibility",
                                     DEFAULT_MIN_VISIBILITY),
        "visibility": visibility,
        "visibility_factor": round(gate, 3),
        "unmet": unmet,
        "group_score": best["group_score"],
        "hit_confidence": HIT_CONFIDENCE,
    }


def load_actions(path=ACTIONS_JSON):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["actions"]


def _resolve_conflicts(hits, actions, protect=None):
    """冲突消解：高优先级动作可压制其 excludes 里声明的动作；出现任意
    非 base（非静止姿态）动作时，隐藏所有 base 静止姿态（如"站直"）。

    protect：受保护的动作 id 集合（当前训练目标），任何动作都不得压制它们。
    解决"孩子做对了目标动作，却被相似动作（如摸头）的 excludes 抹掉"的问题。

    返回按 actions 原始顺序排列的 id 列表，保证显示顺序稳定。"""
    keep = set(hits)
    protected = set(protect or ())

    # 1) 按优先级从高到低处理 excludes（单方向压制，避免同时报多个重叠动作）
    ordered = sorted((a for a in actions if a["id"] in keep),
                     key=lambda a: a.get("priority", 0), reverse=True)
    for a in ordered:
        if a["id"] not in keep:
            continue
        for ex in a.get("excludes", []):
            if ex in protected:
                continue
            keep.discard(ex)

    # 2) 只要存在非静止动作，就隐藏静止姿态（站直等）
    base_ids = {a["id"] for a in actions if a.get("base")}
    if keep - base_ids:
        keep -= base_ids

    return [a["id"] for a in actions if a["id"] in keep]


def _detect_with_scores(lms, actions=None, amplitude_scale=1.0,
                        allowed=None, protect=None, hands=None,
                        normalize_scale=True):
    """内部实现：返回 (动作 id 列表, {id: 连续置信度})。lms 为原始关键点。

    规则结构：a["rules"] 是一组条件组（组内 AND，组间 OR）。
    例如"摸头"可用左手或右手，写成两组。
    命中后再做冲突消解（excludes / 优先级 / base 静止姿态）。

    amplitude_scale：个体化幅度缩放，<1 表示孩子动作幅度小，
    对 dy_ratio/ratio/angle(仅 >/>=) 阈值放宽判定；默认 1.0 不变。
    allowed：动作白名单（id 集合）。训练单个动作时只检测目标动作，
    从源头避免"摸头"等相似动作抢判定；None 表示全量检测（兼容旧调用）。
    protect：受保护动作 id 集合，冲突消解时不得被压制。
    """
    if not lms:
        return [], {}
    actions = actions if actions is not None else load_actions()
    allow_set = set(allowed) if allowed is not None else None
    # 身体尺度归一：把不同远近的孩子投影回参考肩宽，阈值不必按距离手调。
    geom_scale = 1.0 / (body_scale(lms) if normalize_scale else 1.0)
    hits = set()
    scores = {}
    for a in actions:
        if allow_set is not None and a["id"] not in allow_set:
            continue
        # 可见度不再「全部关键点必须可靠」硬拒绝，改为可视度权重：
        # 关键点缺失/低可见时按最差点降低整体置信度，仍有机会在几何充分时命中。
        vis_factor = _visibility_factor(lms, a, hands)
        if vis_factor <= 0.0:
            continue
        for group in a["rules"]:
            if not all(_eval(lms, c, amplitude_scale, hands, geom_scale)
                       for c in group):
                continue
            # 组内 AND 取最弱条件（木桶效应），再按可见度打折（最多打五折）
            base = min(_cond_score(lms, c, amplitude_scale, hands, geom_scale)
                       for c in group)
            score = base * (0.5 + 0.5 * vis_factor)
            if score < HIT_CONFIDENCE:
                continue
            hits.add(a["id"])
            scores[a["id"]] = max(scores.get(a["id"], 0.0), score)
    return _resolve_conflicts(hits, actions, protect=protect), scores


def detect_actions(lms, actions=None, amplitude_scale=1.0,
                   allowed=None, protect=None, hands=None, normalize_scale=True):
    """返回命中的所有动作 id 列表。"""
    return _detect_with_scores(lms, actions, amplitude_scale, allowed,
                               protect, hands, normalize_scale)[0]


def detect_actions_with_scores(lms, actions=None, amplitude_scale=1.0,
                               allowed=None, protect=None, hands=None,
                               normalize_scale=True):
    """返回 (动作 id 列表, {id: 连续置信度 0~1})。"""
    return _detect_with_scores(lms, actions, amplitude_scale, allowed,
                               protect, hands, normalize_scale)


class ActionTracker:
    """有状态动作检测器：detect_actions + 拍手骤降防伪 + 稳定性确认。

    - clap 是瞬时动作：追加骤降防伪，只有合拢前 0.35 秒内比例快速骤降
      才认定命中，避免缓慢靠近被误判为拍手；
    - 其他动作：连续 stable_frames 帧命中才输出，避免单帧抖动/误触被记录；
    - allowed 白名单：训练单个动作时只检测目标动作，避免相似动作抢判定；
    - protect 保护集：目标动作不被其他动作的 excludes 压制。

    用法：
        tracker = ActionTracker(allowed={"raise_left"}, protect={"raise_left"})
        hits = tracker.detect(lms, now)   # now 为当前时间戳（秒）
    """

    def __init__(self, actions=None, amplitude_scale=1.0, speed_scale=1.0,
                 allowed=None, protect=None, stable_frames=3,
                 min_score=0.0, smooth_threshold=None):
        self.actions = actions if actions is not None else load_actions()
        self.amplitude_scale = amplitude_scale
        self.speed_scale = speed_scale
        self.allowed = allowed
        self.protect = protect
        self.stable_frames = max(1, int(stable_frames))
        self.min_score = float(min_score)   # 连续置信度门槛，过滤"刚蹭到阈值"的误判
        # None 表示关闭加权平滑命中（严格 stable_frames）；训练链路按灵敏度档位开启
        self.smooth_threshold = (None if smooth_threshold is None
                                 else float(smooth_threshold))
        self._clap = ClapCounter(speed_scale=speed_scale)
        self._streak = {}
        self._smooth = {}       # 命中帧的加权平滑置信度（允许 2 帧强命中确认）
        self._last_frame_id = None
        self.last_scores = {}   # 最近一帧各命中动作的连续置信度

    def reset(self):
        self._clap.reset()
        self._streak.clear()
        self._smooth.clear()
        self._last_frame_id = None
        self.last_scores = {}

    def detect(self, lms, now, hands=None, frame_id=None):
        if frame_id is not None:
            if frame_id == self._last_frame_id:
                return []
            self._last_frame_id = frame_id
        hits, scores = detect_actions_with_scores(
            lms, self.actions, amplitude_scale=self.amplitude_scale,
            allowed=self.allowed, protect=self.protect, hands=hands)
        self.last_scores = scores
        if self.min_score > 0:
            hits = [h for h in hits if scores.get(h, 0.0) >= self.min_score]
        # 每帧都维护 clap 的 ratio 历史（骤降防伪需要"分开→合拢"的完整
        # 时序，不能只在单帧命中 clap 时才更新，否则高 ratio 入不了历史）。
        contact, ratio = clap_check(lms, self._clap.contact, hands=hands)
        if contact is None:
            self._clap.contact = False
        else:
            self._clap.update(ratio, contact, now)
        # clap 命中 = 单帧规则命中 且 骤降防伪通过（真合拢）
        if "clap" in hits and not self._clap.contact:
            hits = [h for h in hits if h != "clap"]
        # 稳定性确认：非瞬时动作默认需连续 stable_frames 帧命中；
        # 同时允许「加权平滑命中」：连续 2 帧且平滑置信度 >= smooth_threshold
        # 也确认，减少孩子动作幅度小/关键点抖动造成的漏判。clap 跳过此步。
        stable = []
        for hid in hits:
            if hid == "clap":
                stable.append(hid)
                continue
            score = float(scores.get(hid, 0.5))
            self._streak[hid] = self._streak.get(hid, 0) + 1
            prev = self._smooth.get(hid, score)
            self._smooth[hid] = 0.5 * score + 0.5 * prev
            if (self._streak[hid] >= self.stable_frames or
                    (self.smooth_threshold is not None and
                     self._streak[hid] >= 2 and
                     self._smooth[hid] >= self.smooth_threshold)):
                stable.append(hid)
        for hid in list(self._streak):
            if hid not in hits:
                del self._streak[hid]
                if hid in self._smooth:
                    self._smooth[hid] *= 0.5
                    if self._smooth[hid] < 0.2:
                        del self._smooth[hid]
        return stable
