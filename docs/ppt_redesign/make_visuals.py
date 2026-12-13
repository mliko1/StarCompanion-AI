# -*- coding: utf-8 -*-
"""生成星伴AI 演示文稿用的科技可视化成果图。

只使用项目中真实存在的模块、点数、规则数与流程阶段，不编造实验精度数据；
个别归一化维度统一标注为「示意」。所有图片写入 D 盘 assets/viz/。
"""

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "assets" / "viz"
OUT.mkdir(parents=True, exist_ok=True)

F = "C:/Windows/Fonts/msyh.ttc"
FB = "C:/Windows/Fonts/msyhbd.ttc"
BG = "#081B33"
NAVY = (8, 27, 51)
CYAN = (56, 217, 240)
BLUE = (31, 111, 235)
GOLD = (247, 201, 72)
WHITE = (232, 242, 255)
GRID = (24, 62, 104)
DIM = (120, 160, 200)


def font(size, bold=False):
    try:
        return ImageFont.truetype(FB if bold else F, size)
    except OSError:
        return ImageFont.load_default()


def base(w, h, title=None, sub=None):
    im = Image.new("RGB", (w, h), NAVY)
    d = ImageDraw.Draw(im)
    step = max(40, w // 24)
    for x in range(0, w, step):
        d.line((x, 0, x, h), fill=GRID, width=1)
    for y in range(0, h, step):
        d.line((0, y, w, y), fill=GRID, width=1)
    d.rectangle((0, 0, w - 1, h - 1), outline=(45, 105, 165), width=3)
    k = min(w, h) // 18
    for cx, cy, sx, sy in ((0, 0, 1, 1), (w, 0, -1, 1), (0, h, 1, -1), (w, h, -1, -1)):
        d.line((cx, cy, cx + sx * k, cy), fill=CYAN, width=4)
        d.line((cx, cy, cx, cy + sy * k), fill=CYAN, width=4)
    if title:
        fs = max(22, int(w * 0.042))
        d.text((int(w * 0.055), int(h * 0.045)), title, font=font(fs, True), fill=WHITE)
        d.line((int(w * 0.055), int(h * 0.045) + fs * 1.5,
                int(w * 0.055) + fs * 4, int(h * 0.045) + fs * 1.5), fill=GOLD, width=3)
    if sub:
        d.text((int(w * 0.055), h - int(h * 0.075)), sub, font=font(max(15, int(w * 0.021))), fill=DIM)
    return im, d


def glow_line(d, pts, color=CYAN, width=3):
    for wd, alpha in ((width * 4, 28), (width * 2, 60), (width, 255)):
        c = tuple(int(color[i] * alpha / 255 + NAVY[i] * (1 - alpha / 255)) for i in range(3))
        d.line(pts, fill=c, width=wd, joint="curve")


def node(d, x, y, r=7, color=GOLD):
    d.ellipse((x - r * 2, y - r * 2, x + r * 2, y + r * 2),
              fill=tuple(int(color[i] * 0.16 + NAVY[i] * 0.84) for i in range(3)))
    d.ellipse((x - r, y - r, x + r, y + r), fill=color)


def card(d, box, label, value=None, accent=CYAN, fs=26):
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=12, fill=(13, 40, 72), outline=accent, width=2)
    d.rectangle((x0, y0, x0 + 6, y1), fill=accent)
    if value:
        d.text((x0 + 22, y0 + 14), value, font=font(int(fs * 1.5), True), fill=accent)
        d.text((x0 + 22, y1 - fs - 24), label, font=font(fs), fill=WHITE)
    else:
        d.text((x0 + 20, (y0 + y1) // 2 - fs // 2), label, font=font(fs, True), fill=WHITE)


def arrow(d, x0, y0, x1, y1, color=GOLD, width=3):
    glow_line(d, [(x0, y0), (x1, y1)], color, width)
    ang = math.atan2(y1 - y0, x1 - x0)
    k = 12
    d.polygon([(x1, y1),
               (x1 - k * math.cos(ang - 0.5), y1 - k * math.sin(ang - 0.5)),
               (x1 - k * math.cos(ang + 0.5), y1 - k * math.sin(ang + 0.5))], fill=color)


def save(im, name):
    im.save(OUT / name)
    print("VIZ", name, im.size)


# ---------------------------------------------------------------- 1 骨架关键点
POSE_EDGES = [(0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8),
              (9, 10), (11, 12), (11, 13), (13, 15), (12, 14), (14, 16),
              (11, 23), (12, 24), (23, 24), (23, 25), (25, 27), (24, 26), (26, 28),
              (15, 17), (15, 19), (16, 18), (16, 20), (27, 29), (27, 31), (28, 30), (28, 32)]
POSE_PTS = {0: (.50, .12), 1: (.50, .16), 2: (.46, .16), 3: (.43, .17), 4: (.54, .16),
            5: (.57, .17), 6: (.60, .18), 7: (.40, .18), 8: (.63, .19), 9: (.47, .21),
            10: (.53, .21), 11: (.44, .36), 12: (.56, .36), 13: (.38, .46),
            14: (.62, .46), 15: (.34, .57), 16: (.66, .57), 17: (.31, .64),
            18: (.69, .64), 19: (.31, .67), 20: (.69, .67), 23: (.45, .60),
            24: (.55, .60), 25: (.44, .75), 26: (.56, .75), 27: (.43, .90),
            28: (.57, .90), 29: (.41, .95), 30: (.59, .95), 31: (.40, .97), 32: (.60, .97)}


def viz_pose():
    w = h = 1200
    im, d = base(w, h, "姿态与手部关键点", "MediaPipe Pose 33 点 · HandLandmarker 21 点")
    ox, oy, sc = 250, 110, 620
    for a, b in POSE_EDGES:
        if a in POSE_PTS and b in POSE_PTS:
            x0, y0 = POSE_PTS[a]; x1, y1 = POSE_PTS[b]
            glow_line(d, [(ox + x0 * sc, oy + y0 * sc), (ox + x1 * sc, oy + y1 * sc)], CYAN, 2)
    for x, y in POSE_PTS.values():
        node(d, ox + x * sc, oy + y * sc, 5, GOLD)
    # 手部 21 点（简化放射状）
    hx, hy, hr = 920, 700, 150
    palm = [(hx, hy + hr)]
    fingers = []
    for i, ang in enumerate((-1.35, -0.72, -0.12, 0.5, 1.05)):
        bx, by = hx + math.cos(ang) * hr * .45, hy + math.sin(ang) * hr * .45
        fingers.append([(hx + hr * .1, hy + hr * .7), (bx, by)])
        for t in (.65, 1.0, 1.3):
            fingers[-1].append((hx + math.cos(ang) * hr * t, hy + math.sin(ang) * hr * t - 40 * t))
    for chain in fingers:
        glow_line(d, chain, (31, 111, 235), 2)
        for x, y in chain:
            node(d, x, y, 4, CYAN)
    d.text((820, 460), "21 手部点", font=font(28, True), fill=WHITE)
    d.text((240, 1040), "33 姿态点", font=font(28, True), fill=WHITE)
    save(im, "viz_pose.png")


# ---------------------------------------------------------------- 2 技术流水线
def viz_flow():
    w, h = 1860, 800
    im, d = base(w, h, "视觉识别与行为判定流水线", "摄像头输入 → 分层感知 → 时序判定 → 可追溯输出")
    stages = [("摄像头采集", "本地实时帧"), ("目标检测跟踪", "YOLO + ByteTrack"),
              ("姿态与手部", "33 + 21 关键点"), ("同帧对齐", "主人体与手部关联"),
              ("连续行为判定", "FSM + DTW"), ("分表存储", "AI / 人工复核"),
              ("报告与推荐", "八部分专业报告")]
    x0, y0, bw, bh, gap = 60, 270, 232, 170, 24
    for i, (t, s) in enumerate(stages):
        x = x0 + i * (bw + gap)
        d.rounded_rectangle((x, y0, x + bw, y0 + bh), radius=12,
                            fill=(13, 40, 72), outline=CYAN if i % 2 == 0 else BLUE, width=2)
        d.rectangle((x, y0, x + 6, y0 + bh), fill=CYAN if i % 2 == 0 else BLUE)
        tw = d.textlength(t, font=font(22, True))
        d.text((x + (bw - tw) / 2, y0 + 45), t, font=font(22, True), fill=WHITE)
        sw = d.textlength(s, font=font(17))
        d.text((x + (bw - sw) / 2, y0 + 100), s, font=font(17), fill=DIM)
        if i < len(stages) - 1:
            arrow(d, x + bw + 3, y0 + bh // 2, x + bw + gap - 4, y0 + bh // 2, GOLD, 2)
    d.text((70, 560), "增强层：自适应关键点平滑 · 肩宽归一化 · 连续置信度 · 动作跟踪 · 家庭模型合并",
           font=font(24), fill=GOLD)
    save(im, "viz_flow.png")


# ---------------------------------------------------------------- 3 增强技术链路
def viz_enhance():
    w = h = 1200
    im, d = base(w, h, "识别精度增强技术", "全部落地于源码，可按文件核对")
    items = ["自适应关键点平滑", "肩宽归一化", "连续置信度", "主人体锁定",
             "同帧对齐", "物品跟踪", "动作跟踪 ActionTracker", "家庭模型合并"]
    for i, t in enumerate(items):
        r, c = divmod(i, 2)
        x, y = 90 + c * 540, 200 + r * 195
        card(d, (x, y, x + 480, y + 145), t, f"{i+1:02d}", GOLD if i % 3 == 0 else CYAN, 24)
    d.text((90, 1060), "基础模型看见，增强技术判断动作", font=font(27, True), fill=WHITE)
    save(im, "viz_enhance.png")


# ---------------------------------------------------------------- 4 能力雷达
def viz_radar():
    labels = ["姿态感知", "手部感知", "物品交互", "时序判定", "个体化", "可追溯"]
    vals = [.95, .85, .80, 1.0, .88, .92]
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
    plt.rcParams["axes.unicode_minus"] = False
    fig = plt.figure(figsize=(8, 8), facecolor=BG)
    ax = fig.add_subplot(111, polar=True)
    ax.set_facecolor(BG)
    ang = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist()
    v = vals + vals[:1]; a = ang + ang[:1]
    ax.plot(a, v, color="#38D9F0", linewidth=2.5)
    ax.fill(a, v, color="#1F6FEB", alpha=.40)
    ax.scatter(ang, vals, color="#F7C948", s=55, zorder=5)
    ax.set_xticks(ang); ax.set_xticklabels(labels, color="#E8F2FF", fontsize=15)
    ax.tick_params(axis="x", pad=18)
    ax.set_yticks([.2, .4, .6, .8, 1.0]); ax.set_yticklabels([])
    ax.grid(color="#1E6A9C", alpha=.7)
    ax.spines["polar"].set_color("#1E6A9C")
    ax.set_title("六维能力覆盖（归一化示意）", color="#E8F2FF", fontsize=22, pad=28, fontweight="bold")
    fig.savefig(OUT / "viz_radar.png", dpi=150, facecolor=BG, bbox_inches="tight", pad_inches=0.45)
    plt.close(fig)
    print("VIZ viz_radar.png")


# ---------------------------------------------------------------- 5 行为状态机
def viz_fsm():
    w = h = 1200
    im, d = base(w, h, "连续行为状态机 FSM", "结合 DTW 相似度与连续置信度判定")
    st = [(180, 250, "待开始"), (620, 250, "进行中"), (1010, 250, "动作完成"),
          (620, 640, "需协助"), (1010, 640, "已复核")]
    for x, y, t in st:
        d.rounded_rectangle((x - 130, y - 60, x + 130, y + 60), radius=30,
                            fill=(13, 40, 72), outline=CYAN, width=3)
        tw = d.textlength(t, font=font(30, True))
        d.text((x - tw / 2, y - 20), t, font=font(30, True), fill=WHITE)
    arrow(d, 320, 250, 480, 250); arrow(d, 760, 250, 870, 250)
    arrow(d, 620, 320, 620, 570, BLUE); arrow(d, 1010, 320, 1010, 570, BLUE)
    arrow(d, 760, 640, 870, 640, GOLD)
    d.text((330, 195), "连续帧确认", font=font(20), fill=GOLD)
    d.text((790, 195), "DTW 相似", font=font(20), fill=GOLD)
    d.text((660, 430), "低置信度 / uncertain", font=font(19), fill=DIM)
    d.text((760, 600), "家长人工复核", font=font(19), fill=GOLD)
    d.text((90, 1030), "100 个动作规则 · 低置信度结果交家长确认", font=font(25), fill=WHITE)
    save(im, "viz_fsm.png")


# ---------------------------------------------------------------- 6 家庭校准闭环
def viz_calibration():
    w = h = 1200
    im, d = base(w, h, "家庭校准闭环", "家长转动物品，系统完成采集到模型合并")
    steps = [("放入引导框", "缓慢转动"), ("自动采集", "生成 YOLO 标注"),
             ("早停训练", "收敛即停止"), ("家庭模型", "与基础模型合并"), ("候选同步", "训练页可用")]
    cx, cy, R = 600, 610, 400
    pos = []
    for i in range(5):
        a = -math.pi / 2 + i * 2 * math.pi / 5
        pos.append((cx + R * math.cos(a), cy + R * math.sin(a)))
    for i in range(5):
        x0, y0 = pos[i]; x1, y1 = pos[(i + 1) % 5]
        arrow(d, x0 + (x1 - x0) * .22, y0 + (y1 - y0) * .22,
              x1 - (x1 - x0) * .22, y1 - (y1 - y0) * .22, CYAN, 3)
    for i, (t, s) in enumerate(steps):
        x, y = pos[i]
        d.rounded_rectangle((x - 165, y - 72, x + 165, y + 72), radius=12,
                            fill=(13, 40, 72), outline=GOLD if i == 0 else CYAN, width=2)
        d.ellipse((x - 150, y - 57, x - 108, y - 15), fill=GOLD if i == 0 else BLUE)
        d.text((x - 143, y - 51), str(i + 1), font=font(20, True), fill=NAVY)
        tw = d.textlength(t, font=font(24, True))
        d.text((x - tw / 2, y - 40), t, font=font(24, True), fill=WHITE)
        sw = d.textlength(s, font=font(17))
        d.text((x - sw / 2, y + 12), s, font=font(17), fill=DIM)
    d.rounded_rectangle((cx - 190, cy - 90, cx + 190, cy + 90), radius=24,
                        fill=(13, 40, 72), outline=GOLD, width=3)
    d.text((cx - 155, cy - 28), "一人一档", font=font(38, True), fill=GOLD)
    d.text((cx - 145, cy + 30), "阈值逐步收敛", font=font(20), fill=WHITE)
    save(im, "viz_calibration.png")


# ---------------------------------------------------------------- 7 数据表架构
def viz_schema():
    w = h = 1200
    im, d = base(w, h, "14 张数据表分层存储", "AI 结果与人工确认分表，评估闭环防退化")
    groups = [("用户与权限", ["users", "children", "auth_tokens"]),
              ("训练与记录", ["sessions", "frames", "videos", "training_plans"]),
              ("AI 识别结果", ["ai_actions", "ai_scores", "pose_logs"]),
              ("人工复核与报告", ["reviews", "reports", "calibration", "settings"])]
    for i, (g, tabs) in enumerate(groups):
        x = 80 + i * 275
        d.rounded_rectangle((x, 200, x + 250, 900), radius=14,
                            fill=(12, 36, 66), outline=CYAN if i % 2 == 0 else BLUE, width=2)
        d.text((x + 16, 220), g, font=font(23, True), fill=GOLD)
        for j, t in enumerate(tabs):
            y = 300 + j * 140
            d.rounded_rectangle((x + 16, y, x + 234, y + 105), radius=8,
                                fill=(20, 55, 95), outline=(45, 105, 165), width=1)
            d.text((x + 30, y + 34), t, font=font(19), fill=WHITE)
    d.text((90, 1010), "视频可回放 · 结果可追溯 · 复核回流驱动个体化阈值", font=font(25), fill=WHITE)
    save(im, "viz_schema.png")


# ---------------------------------------------------------------- 8 量化指标
def viz_metrics():
    w = h = 1200
    im, d = base(w, h, "可量化的工程规模", "自检、演示与模块数量均可核对")
    data = [("29/29", "鉴权自检"), ("100", "动作规则"), ("14", "数据表"),
            ("16", "自检脚本"), ("10", "轮演示无异常"), ("8", "部分专业报告")]
    for i, (v, t) in enumerate(data):
        r, c = divmod(i, 3)
        x, y = 90 + c * 360, 230 + r * 350
        card(d, (x, y, x + 320, y + 280), t, v, GOLD if i % 2 == 0 else CYAN, 24)
    d.text((90, 1040), "视觉层 33/21 点 · 算法层 FSM + DTW · 数据层分表 · 验证层自检", font=font(23), fill=WHITE)
    save(im, "viz_metrics.png")


# ---------------------------------------------------------------- 9 阈值收敛曲线
def viz_threshold():
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(8, 8), facecolor=BG)
    ax.set_facecolor(BG)
    x = np.arange(1, 13)
    hi = 2.4 - 1.15 * (1 - np.exp(-x / 3.0))
    lo = .5 + .55 * (1 - np.exp(-x / 3.4))
    ax.fill_between(x, lo, hi, color="#1F6FEB", alpha=.35, label="个人参考范围")
    ax.plot(x, (hi + lo) / 2, color="#38D9F0", linewidth=2.5, label="个体化阈值")
    ax.scatter([1, 3, 6, 9, 12], [1.9, 1.6, 1.35, 1.2, 1.15], color="#F7C948", s=55, zorder=5,
               label="人工复核回流点")
    ax.set_xlabel("训练与复核轮次（示意）", color="#E8F2FF", fontsize=14)
    ax.set_ylabel("判定阈值（归一化示意）", color="#E8F2FF", fontsize=14)
    ax.set_title("个体化阈值逐步收敛", color="#E8F2FF", fontsize=22, fontweight="bold", pad=18)
    ax.tick_params(colors="#78A0C8")
    ax.grid(color="#1E6A9C", alpha=.55)
    for s in ax.spines.values(): s.set_color("#1E6A9C")
    leg = ax.legend(facecolor="#0D2848", edgecolor="#1E6A9C", fontsize=12)
    for t in leg.get_texts(): t.set_color("#E8F2FF")
    fig.savefig(OUT / "viz_threshold.png", dpi=150, facecolor=BG)
    plt.close(fig)
    print("VIZ viz_threshold.png")


# ---------------------------------------------------------------- 10 报告结构
def viz_report():
    w = h = 1200
    im, d = base(w, h, "八部分专业报告", "自动汇总训练过程与可解释建议")
    items = ["训练概览", "动作完成度", "姿态质量", "提示依赖 PDI",
             "独立完成率", "时序行为分析", "人工复核记录", "个体化建议"]
    cx, cy, R = 600, 630, 390
    for i, t in enumerate(items):
        a = -math.pi / 2 + i * 2 * math.pi / 8
        x, y = cx + R * math.cos(a), cy + R * math.sin(a)
        glow_line(d, [(cx, cy), (x, y)], BLUE, 2)
        w2 = 210
        d.rounded_rectangle((x - w2 / 2, y - 40, x + w2 / 2, y + 40), radius=10,
                            fill=(13, 40, 72), outline=CYAN, width=2)
        tw = d.textlength(t, font=font(20, True))
        d.text((x - tw / 2, y - 14), t, font=font(20, True), fill=WHITE)
    d.ellipse((cx - 145, cy - 145, cx + 145, cy + 145), fill=(13, 40, 72), outline=GOLD, width=4)
    d.text((cx - 105, cy - 26), "专业报告", font=font(30, True), fill=GOLD)
    save(im, "viz_report.png")


# ---------------------------------------------------------------- 11 科技节点网络
def viz_network():
    w = h = 1200
    im, d = base(w, h, "星伴AI 技术图谱", "视觉 · 行为 · 个体化 · 可追溯")
    cx, cy = 600, 620
    labels = ["YOLO", "ByteTrack", "MediaPipe", "HandLandmarker", "FSM", "DTW",
              "自适应平滑", "肩宽归一", "连续置信度", "家庭模型", "PDI", "FastAPI", "Vue3"]
    R = 400
    for i, t in enumerate(labels):
        a = -math.pi / 2 + i * 2 * math.pi / len(labels)
        x, y = cx + R * math.cos(a), cy + R * math.sin(a)
        glow_line(d, [(cx, cy), (x, y)], BLUE, 1)
        node(d, x, y, 7, CYAN)
        tw = d.textlength(t, font=font(18))
        d.text((x - tw / 2, y + 16), t, font=font(18), fill=WHITE)
    for i in range(len(labels)):
        a1 = -math.pi / 2 + i * 2 * math.pi / len(labels)
        a2 = -math.pi / 2 + ((i + 3) % len(labels)) * 2 * math.pi / len(labels)
        d.line((cx + R * math.cos(a1), cy + R * math.sin(a1),
                cx + R * math.cos(a2), cy + R * math.sin(a2)), fill=(20, 70, 120), width=1)
    d.ellipse((cx - 165, cy - 165, cx + 165, cy + 165), fill=(13, 40, 72), outline=GOLD, width=4)
    d.text((cx - 105, cy - 30), "星伴AI", font=font(42, True), fill=GOLD)
    d.text((cx - 100, cy + 35), "家庭康复训练", font=font(20), fill=WHITE)
    save(im, "viz_network.png")


# ---------------------------------------------------------------- 12 未来规划时间轴
def viz_timeline():
    w, h = 1800, 780
    im, d = base(w, h, "下一步计划：从原型走向工程化")
    phases = [("1—3 个月", "需求复核与\n回归测试加固"),
              ("4—6 个月", "家庭校准流程\n稳定性优化"),
              ("7—12 个月", "多家庭试用与\n个体化阈值验证"),
              ("13—18 个月", "报告体系与\n交付文档完善")]
    y = 360
    d.line((140, y, 1660, y), fill=CYAN, width=4)
    for i, (t, s) in enumerate(phases):
        x = 240 + i * 400
        d.ellipse((x - 22, y - 22, x + 22, y + 22), fill=GOLD, outline=NAVY, width=3)
        d.rounded_rectangle((x - 165, y - 210, x + 165, y - 60), radius=10,
                            fill=(13, 40, 72), outline=CYAN, width=2)
        tw = d.textlength(t, font=font(28, True))
        d.text((x - tw / 2, y - 190), t, font=font(28, True), fill=GOLD)
        d.multiline_text((x - 140, y + 55), s, font=font(22), fill=WHITE, spacing=8, align="center")
    d.text((140, 690), "长期路径：技术验证与原型优化 → 真实家庭场景长期运行 → 可复制的辅助训练方案",
           font=font(23), fill=WHITE)
    save(im, "viz_timeline.png")


# ---------------------------------------------------------------- 13 成员页：会议照片 + 名单
# 姓名与角色均照抄用户提供的团队线上会议截图，不推断专业与分工
TEAM_PHOTO = ROOT / "assets" / "ref" / "team_meeting.jpg"
TEAM_MEMBERS = [("刘思妙", "团队负责人"), ("阮靖茹", "团队成员"),
                ("刘艳", "团队成员"), ("王梓钦", "团队成员")]


def viz_member_slot():
    w, h = 1400, 1100
    im, d = base(w, h, None, "线上会议截图 · 分工与专业信息待补")
    photo = Image.open(TEAM_PHOTO).convert("RGB").crop((105, 27, 1035, 825))
    pw = 890
    ph = round(photo.height * pw / photo.width)
    px, py = 60, 155
    im.paste(photo.resize((pw, ph), Image.LANCZOS), (px, py))
    d.rectangle((px, py, px + pw, py + ph), outline=(45, 105, 165), width=3)
    for i, (name, role) in enumerate(TEAM_MEMBERS):
        x0, x1, y0 = 985, 1340, 175 + i * 195
        y1 = y0 + 165
        accent = GOLD if i == 0 else CYAN
        d.rounded_rectangle((x0, y0, x1, y1), radius=12,
                            fill=(13, 40, 72), outline=accent, width=2)
        d.rectangle((x0, y0, x0 + 6, y1), fill=accent)
        d.text((x0 + 26, y0 + 30), name, font=font(42, True), fill=WHITE)
        d.text((x0 + 26, y0 + 100), role, font=font(24), fill=accent)
    d.text((60, 950), "腾讯会议 · 项目版本对齐", font=font(24), fill=DIM)
    save(im, "viz_member_slot.png")


def make_all():
    viz_pose(); viz_flow(); viz_enhance(); viz_radar(); viz_fsm()
    viz_calibration(); viz_schema(); viz_metrics(); viz_threshold()
    viz_report(); viz_network(); viz_timeline(); viz_member_slot()
    print("VIZ TOTAL", len(list(OUT.glob("*.png"))))


if __name__ == "__main__":
    make_all()
