# -*- coding: utf-8 -*-
"""重建星伴AI项目介绍PPT：完全新建，不复用模板旧内容或水印。"""

import math
import os
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent.parent
SHOTS = PROJ / "docs" / "screenshots"
ASSETS = ROOT / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)
OUTPUT = ROOT / "星伴AI_项目介绍_重设计版.pptx"

FONT = "Microsoft YaHei"
W, H = 13.333, 7.5

NAVY = "081B33"
NAVY2 = "0F3159"
BLUE = "1F6FEB"
CYAN = "2DD4BF"
GOLD = "F7C948"
GOLD_DARK = "A86B00"
WHITE = "FFFFFF"
INK = "13213A"
MUTED = "53637A"
FOOTER_DARK = "E8F1FB"
LIGHT = "F5F8FD"
CARD = "FFFFFF"
LINE = "DCE5F2"
TEAL_DARK = "0E7C86"
CORAL = "F2766B"


def rgb(hexstr):
    return RGBColor.from_string(hexstr)


def lerp(a, b, t):
    return int(round(a + (b - a) * t))


def make_bg(path, dark=True):
    w, h = 1600, 900
    img = Image.new("RGB", (w, h))
    top = (8, 27, 51) if dark else (247, 250, 255)
    bot = (13, 55, 102) if dark else (231, 239, 250)
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        c = tuple(lerp(top[i], bot[i], t) for i in range(3))
        for x in range(w):
            px[x, y] = c
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    if dark:
        d.ellipse((1000, -220, 1650, 430), fill=(31, 111, 235, 55))
        d.ellipse((-180, 560, 420, 1050), fill=(45, 212, 191, 35))
        grid = (255, 255, 255, 16)
    else:
        d.ellipse((1180, -260, 1750, 360), fill=(31, 111, 235, 30))
        d.ellipse((-220, 620, 380, 1080), fill=(45, 212, 191, 22))
        grid = (31, 111, 235, 12)
    overlay = overlay.filter(ImageFilter.GaussianBlur(75))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d2 = ImageDraw.Draw(img, "RGBA")
    for x in range(0, w, 80):
        d2.line((x, 0, x, h), fill=grid, width=1)
    for y in range(0, h, 80):
        d2.line((0, y, w, y), fill=grid, width=1)
    rnd = random.Random(12 if dark else 21)
    for _ in range(45 if dark else 24):
        x = rnd.randint(20, w - 20)
        y = rnd.randint(20, h - 20)
        r = rnd.choice((1, 2, 2, 3))
        col = (247, 201, 72, 170) if dark else (31, 111, 235, 90)
        d2.ellipse((x - r, y - r, x + r, y + r), fill=col)
    img.save(path, quality=92)


def crop_top(src, dst, top_ratio=0.62, width=1254):
    im = Image.open(src).convert("RGB")
    h = int(im.height * top_ratio)
    im = im.crop((0, 0, im.width, h))
    target_h = int(width * h / im.width)
    im = im.resize((width, target_h), Image.Resampling.LANCZOS)
    im.save(dst, quality=94)


make_bg(ASSETS / "dark_bg.png", True)
make_bg(ASSETS / "light_bg.png", False)
crop_top(SHOTS / "dashboard.png", ASSETS / "dashboard_crop.png", 0.42, 1100)
crop_top(SHOTS / "training.png", ASSETS / "training_crop.png", 0.58, 1100)
crop_top(SHOTS / "calibration.png", ASSETS / "calibration_crop.png", 0.28, 1100)
crop_top(SHOTS / "professional_report.png", ASSETS / "report_crop.png", 0.18, 1100)
crop_top(SHOTS / "reports.png", ASSETS / "reports_crop.png", 0.27, 1100)

_icon = Image.open(PROJ / "assets" / "app_icon.png").convert("RGBA")
_size = min(_icon.size)
_icon = _icon.crop((0, 0, _size, _size)).resize((900, 900), Image.Resampling.LANCZOS)
_mask = Image.new("L", (900, 900), 0)
ImageDraw.Draw(_mask).ellipse((12, 12, 888, 888), fill=255)
_icon.putalpha(_mask)
_icon.save(ASSETS / "app_icon_circle.png")

DARK_BG = str(ASSETS / "dark_bg.png")
LIGHT_BG = str(ASSETS / "light_bg.png")
ICON = str(ASSETS / "app_icon_circle.png")


prs = Presentation()
prs.slide_width = Inches(W)
prs.slide_height = Inches(H)
blank = prs.slide_layouts[6]


def add_bg(slide, dark=False):
    slide.shapes.add_picture(DARK_BG if dark else LIGHT_BG, 0, 0, width=prs.slide_width, height=prs.slide_height)


def add_text(slide, text, x, y, w, h, size=18, color=INK, bold=False,
             align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, font=FONT,
             spacing=1.0, margin=0, italic=False):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(margin)
    tf.vertical_anchor = valign
    lines = str(text).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = line
        p.alignment = align
        p.line_spacing = spacing
        p.space_after = Pt(0)
        for run in p.runs:
            run.font.name = font
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.italic = italic
            run.font.color.rgb = rgb(color)
    return box


def add_rect(slide, x, y, w, h, fill=CARD, line=None, rounded=False, radius=0.12):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = rgb(fill)
    if line:
        shp.line.color.rgb = rgb(line)
        shp.line.width = Pt(1)
    else:
        shp.line.fill.background()
    if rounded:
        try:
            shp.adjustments[0] = radius
        except Exception:
            pass
    return shp


def add_circle(slide, x, y, d, fill, line=None):
    shp = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    shp.fill.solid()
    shp.fill.fore_color.rgb = rgb(fill)
    if line:
        shp.line.color.rgb = rgb(line)
        shp.line.width = Pt(1)
    else:
        shp.line.fill.background()
    return shp


def add_pill(slide, text, x, y, w, h=0.34, fill=BLUE, color=WHITE, size=11):
    add_rect(slide, x, y, w, h, fill=fill, rounded=True, radius=0.3)
    add_text(slide, text, x + 0.08, y + 0.01, w - 0.16, h - 0.02,
             size=size, color=color, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def add_kicker(slide, text, dark=False):
    add_text(slide, text, 0.65, 0.50, 5.5, 0.28, size=11,
             color=GOLD if dark else BLUE, bold=True)


def add_title(slide, title, dark=False, subtitle=None, x=0.65, y=0.78, w=12.0):
    add_text(slide, title, x, y, w, 0.72, size=34, color=WHITE if dark else INK, bold=True)
    if subtitle:
        add_text(slide, subtitle, x, y + 0.78, w, 0.42, size=14,
                 color="C7D7EC" if dark else MUTED)


def add_footer(slide, page, dark=False):
    col = FOOTER_DARK if dark else MUTED
    add_text(slide, "星伴AI · 家庭康复训练辅助系统", 0.65, 6.94, 6.0, 0.26, size=10, color=col)
    add_text(slide, f"{page:02d} / 16", 11.9, 6.94, 0.8, 0.26, size=10, color=col, align=PP_ALIGN.RIGHT)


def add_number(slide, n, x, y, d=0.44, fill=BLUE):
    add_circle(slide, x, y, d, fill)
    add_text(slide, f"{n:02d}", x, y + 0.01, d, d - 0.02, size=12, color=WHITE,
             bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def add_card_title(slide, title, x, y, w, color=INK, size=17):
    add_text(slide, title, x, y, w, 0.36, size=size, color=color, bold=True)


def add_card_body(slide, lines, x, y, w, h, size=12.5, color=MUTED):
    add_text(slide, lines, x, y, w, h, size=size, color=color, spacing=1.12)


def add_image_card(slide, path, x, y, w, h, caption=None):
    add_rect(slide, x - 0.05, y - 0.05, w + 0.1, h + 0.1, fill=WHITE, line=LINE, rounded=True, radius=0.08)
    slide.shapes.add_picture(path, Inches(x), Inches(y), width=Inches(w), height=Inches(h))
    if caption:
        add_text(slide, caption, x, y + h + 0.14, w, 0.24, size=10.5, color=INK)


def add_chevron(slide, x, y, w=0.42, h=0.52, fill=BLUE):
    shp = slide.shapes.add_shape(MSO_SHAPE.CHEVRON, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid(); shp.fill.fore_color.rgb = rgb(fill); shp.line.fill.background()
    return shp


# 01 封面
s = prs.slides.add_slide(blank); add_bg(s, True)
add_rect(s, 0.0, 0.0, 0.16, H, fill=GOLD)
add_text(s, "INNOVATION  ·  COMPUTER VISION  ·  AUTISM SUPPORT", 0.78, 0.72, 8.2, 0.3,
         size=11, color=GOLD, bold=True)
add_text(s, "星伴AI", 0.78, 1.28, 6.8, 1.12, size=54, color=WHITE, bold=True)
add_text(s, "基于计算机视觉与个体化行为分析的\n孤独症儿童家庭康复训练辅助系统", 0.82, 2.55, 7.2, 1.35,
         size=24, color="DDE9F8", bold=True, spacing=1.16)
add_rect(s, 0.82, 4.18, 5.7, 0.66, fill=BLUE, rounded=True, radius=0.18)
add_text(s, "让每一次训练，都被看见、被理解、被记录", 1.02, 4.28, 5.3, 0.46,
         size=16, color=WHITE, bold=True, valign=MSO_ANCHOR.MIDDLE)
add_text(s, "大学生创新创业项目  |  本地化部署 · 普通摄像头即可使用", 0.84, 5.12, 7.4, 0.36,
         size=13, color="AFC5DF")
add_circle(s, 8.45, 1.22, 4.15, NAVY2)
s.shapes.add_picture(ICON, Inches(8.65), Inches(1.42), width=Inches(3.75), height=Inches(3.75))
add_text(s, "github.com/mliko1/StarCompanion-AI", 8.75, 5.62, 3.6, 0.3,
         size=11.5, color=WHITE, align=PP_ALIGN.CENTER)
add_footer(s, 1, True)

# 02 目录
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "CONTENTS")
add_title(s, "项目概览", subtitle="从真实家庭痛点出发，形成“识别—训练—分析—推荐”的完整闭环")
items = [
    ("01", "项目定位", "为什么做、为谁做"),
    ("02", "解决方案", "系统如何运转"),
    ("03", "核心功能", "训练、校准、报告、语音"),
    ("04", "技术亮点", "YOLO / MediaPipe 之上的增强"),
    ("05", "创新优势", "个体化、低成本、可落地"),
    ("06", "项目展望", "产品化与扩展方向"),
]
for i, (num, ttl, desc) in enumerate(items):
    col, row = i % 2, i // 2
    x = 0.72 + col * 6.2
    y = 2.10 + row * 1.48
    add_rect(s, x, y, 5.65, 1.25, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_number(s, int(num), x + 0.24, y + 0.28, 0.52, BLUE if i % 2 == 0 else TEAL_DARK)
    add_card_title(s, ttl, x + 0.95, y + 0.24, 3.8, size=18)
    add_card_body(s, desc, x + 0.95, y + 0.68, 4.1, 0.35, size=12)
add_footer(s, 2)

# 03 项目背景
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "01  项目定位")
add_title(s, "为什么需要星伴AI？", subtitle="孤独症儿童家庭训练缺的不是爱，而是可持续、可量化的辅助")
add_rect(s, 0.72, 2.08, 11.9, 0.84, fill=NAVY, rounded=True, radius=0.12)
add_text(s, "普通摄像头 + 计算机视觉 + 个体化行为分析 = 家庭可负担的训练辅助系统", 1.02, 2.28, 11.3, 0.44,
         size=18, color=WHITE, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
pains = [
    ("01", "家庭训练难量化", "动作是否完成、完成质量如何，往往只能凭家长主观感受。"),
    ("02", "专业资源难持续", "康复专业人员时间有限，难以及时跟进每一次日常训练。"),
    ("03", "孩子差异被忽略", "动作幅度、惯用手、节奏快慢不同，统一阈值容易产生误判。"),
]
for i, (num, ttl, desc) in enumerate(pains):
    x = 0.72 + i * 4.05
    add_rect(s, x, 3.08, 3.75, 3.18, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_number(s, i + 1, x + 0.28, 3.38, 0.5, CORAL)
    add_card_title(s, ttl, x + 0.28, 4.06, 3.15, size=18)
    add_card_body(s, desc, x + 0.28, 4.58, 3.15, 1.25, size=13)
add_text(s, "定位：不是医疗诊断工具，而是家庭训练的记录、分析与辅助决策系统。", 0.76, 6.58, 11.6, 0.3,
         size=11, color=MUTED)
add_footer(s, 3)

# 04 解决方案总览
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "02  解决方案")
add_title(s, "一套完整的家庭训练闭环", subtitle="从摄像头画面到训练建议，全链路本地运行")
steps = [
    ("摄像头", "普通家庭设备", BLUE),
    ("视觉感知", "Pose / Hands / YOLO", TEAL_DARK),
    ("行为理解", "规则 / FSM / DTW", BLUE),
    ("个体化决策", "阈值 / 方案推荐", TEAL_DARK),
    ("训练闭环", "报告 / 复核 / 语音", BLUE),
]
for i, (ttl, desc, col) in enumerate(steps):
    x = 0.65 + i * 2.42
    add_rect(s, x, 2.05, 2.18, 1.55, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_rect(s, x, 2.05, 2.18, 0.12, fill=col)
    add_text(s, ttl, x + 0.16, 2.36, 1.86, 0.42, size=17, color=INK, bold=True, align=PP_ALIGN.CENTER)
    add_text(s, desc, x + 0.12, 2.92, 1.94, 0.44, size=10.5, color=MUTED, align=PP_ALIGN.CENTER)
    if i < 4:
        add_chevron(s, x + 2.06, 2.56, 0.3, 0.46, GOLD)
add_image_card(s, str(ASSETS / "dashboard_crop.png"), 1.05, 4.00, 5.15, 2.24,
               "首页仪表盘：训练次数、完成率、PDI、独立完成情况一目了然")
add_rect(s, 6.75, 4.00, 5.55, 2.47, fill=NAVY, rounded=True, radius=0.1)
add_text(s, "数据本地化", 7.1, 4.46, 4.9, 0.4, size=20, color=WHITE, bold=True)
add_text(s, "摄像头算法与业务数据均在电脑本地运行；手机/平板仅通过局域网访问，降低隐私风险。", 7.1, 5.02, 4.85, 1.05,
         size=13, color="C8D8EA", spacing=1.15)
add_pill(s, "LOCAL FIRST", 7.1, 6.02, 1.45, 0.32, fill=GOLD, color=NAVY)
add_footer(s, 4)

# 05 核心能力矩阵
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "四大核心能力，覆盖训练全过程", subtitle="既有“看得见”的识别，也有“用得上”的训练反馈")
cards = [
    ("人体姿态与动作识别", "MediaPipe Pose 33 点 + 100 动作声明式规则引擎；支持举手、拍手等动作与稳定性确认。", BLUE),
    ("人与物品交互理解", "YOLO 物品检测 + ByteTrack 跟踪 + 人-物交互 + 连续行为 FSM，支撑生活技能多步骤任务。", TEAL_DARK),
    ("个体化训练方案", "按完成率自动生成需加强/巩固/新动作/复习计划，并按儿童个体阈值动态适配。", GOLD),
    ("报告与人工复核", "训练结束生成家长可读报告；不确定结果交家长确认，纠正结果回流个体化档案。", CORAL),
]
for i, (ttl, desc, col) in enumerate(cards):
    x = 0.72 + (i % 2) * 6.18
    y = 2.08 + (i // 2) * 2.25
    add_rect(s, x, y, 5.78, 1.95, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_circle(s, x + 0.28, y + 0.32, 0.62, col)
    add_text(s, str(i + 1), x + 0.28, y + 0.33, 0.62, 0.6, size=18,
             color=NAVY if col == GOLD else WHITE,
             bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    add_card_title(s, ttl, x + 1.1, y + 0.34, 4.3, size=18)
    add_card_body(s, desc, x + 1.1, y + 0.86, 4.3, 0.95, size=12.5)
add_footer(s, 5)

# 06 训练闭环
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "从推荐到报告：训练全链路自动化", subtitle="一键开始，系统自动完成轮次切换、语音播报、结果记录")
add_image_card(s, str(ASSETS / "training_crop.png"), 0.72, 2.08, 5.6, 4.18,
               "训练页：今日推荐、任务选择、实时识别状态")
flow = [
    ("01", "识别动作", "规则引擎 + ActionTracker 连续帧确认"),
    ("02", "记录结果", "完成 / 未完成 / 不确定三态记录"),
    ("03", "生成报告", "训练摘要、能力表现、建议与下一步"),
    ("04", "家长复核", "不确定结果人工确认，纠正回流"),
    ("05", "更新推荐", "完成率与 PDI 驱动下一轮计划"),
]
for i, (num, ttl, desc) in enumerate(flow):
    y = 2.10 + i * 0.86
    add_number(s, int(num), 6.85, y, 0.46, BLUE if i % 2 == 0 else TEAL_DARK)
    add_card_title(s, ttl, 7.48, y - 0.02, 4.4, size=15.5)
    add_card_body(s, desc, 7.48, y + 0.34, 4.7, 0.42, size=11.5)
    if i < 4:
        add_rect(s, 7.06, y + 0.48, 0.04, 0.42, fill=LINE)
add_footer(s, 6)

# 07 家庭校准
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "家庭校准：让系统认识“你家”的物品", subtitle="像人脸识别一样展示物品，自动采集、标注并训练专属模型")
add_image_card(s, str(ASSETS / "calibration_crop.png"), 0.72, 2.08, 5.85, 1.56,
               "家庭校准页：命名物品、放入绿色引导框、自动采集")
add_rect(s, 0.72, 4.05, 5.85, 2.15, fill=WHITE, line=LINE, rounded=True, radius=0.1)
add_rect(s, 0.72, 4.05, 0.14, 2.15, fill=GOLD)
add_text(s, "训练完成后", 1.05, 4.32, 5.1, 0.36, size=17, color=INK, bold=True)
add_text(s, "模型自动出现在训练页的“家庭自定义”候选中，无需手动导入；重新校准会用最新模型覆盖旧文件。",
         1.05, 4.82, 5.1, 1.0, size=12, color=MUTED, spacing=1.15)
cal = [
    ("放入绿框", "把收纳盒等自定义物品放进画面中央引导框，缓慢转动。"),
    ("自动采集", "画面变化即自动拍照，并生成 YOLO 标签，无需手动画框。"),
    ("自动训练", "300 轮 + 早停，自动训练到收敛并导出 custom_<类名>.pt。"),
    ("直接可用", "模型自动进入训练页“自定义物品候选”，绿色标签标识。"),
]
for i, (ttl, desc) in enumerate(cal):
    x = 7.0 + (i % 2) * 2.75
    y = 2.10 + (i // 2) * 2.18
    add_rect(s, x, y, 2.55, 1.85, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_pill(s, f"0{i+1}", x + 0.18, y + 0.18, 0.62, 0.3, fill=GOLD if i % 2 else BLUE,
             color=NAVY if i % 2 else WHITE)
    add_card_title(s, ttl, x + 0.18, y + 0.62, 2.2, size=15)
    add_card_body(s, desc, x + 0.18, y + 1.0, 2.2, 0.72, size=11)
add_text(s, "价值：解决 COCO 预训练模型无法识别“收纳盒”等家庭自定义物品的问题。", 7.0, 6.42, 5.6, 0.34,
         size=11.5, color=MUTED)
add_footer(s, 7)

# 08 智能推荐
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "个性化训练方案：练得越差的，越优先", subtitle="今日推荐自动给出动作、类型与训练次数，一键连续执行")
add_image_card(s, str(ASSETS / "training_crop.png"), 0.72, 2.08, 6.05, 4.18,
               "训练计划按表现自动排序，并支持按推荐连续训练")
plans = [("需加强", "3~5 次", CORAL), ("巩固", "2 次", GOLD), ("新动作", "2 次", BLUE), ("复习", "1 次", TEAL_DARK)]
for i, (ttl, num, col) in enumerate(plans):
    x = 7.15 + (i % 2) * 2.62
    y = 2.10 + (i // 2) * 1.95
    add_rect(s, x, y, 2.4, 1.72, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_text(s, num, x + 0.2, y + 0.22, 2.0, 0.72, size=32,
             color=GOLD_DARK if col == GOLD else col, bold=True)
    add_text(s, ttl, x + 0.2, y + 1.05, 2.0, 0.34, size=14, color=INK, bold=True)
add_rect(s, 7.15, 6.05, 5.02, 0.62, fill=NAVY, rounded=True, radius=0.15)
add_text(s, "语音逐轮播报：第几个动作 · 第几轮，准备好咯", 7.38, 6.18, 4.6, 0.36,
         size=12, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_footer(s, 8)

# 09 技术章节页
s = prs.slides.add_slide(blank); add_bg(s, True)
add_text(s, "TECHNOLOGY", 0.82, 1.32, 5.2, 0.4, size=13, color=GOLD, bold=True)
add_text(s, "技术亮点与创新", 0.82, 2.0, 8.2, 1.15, size=48, color=WHITE, bold=True)
add_text(s, "不是单一 YOLO + MediaPipe，而是叠加了识别、时序、置信度与个体化的多层增强。", 0.86, 3.42, 8.6, 0.8,
         size=18, color="CFDDF0", spacing=1.2)
add_circle(s, 10.2, 1.6, 2.2, BLUE)
add_circle(s, 9.55, 3.2, 1.35, TEAL_DARK)
add_circle(s, 11.1, 4.1, 0.9, GOLD)
add_text(s, "CV", 10.55, 2.25, 1.5, 0.5, size=26, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_footer(s, 9, True)

# 10 技术架构分层
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "04  技术亮点")
add_title(s, "三层技术架构：看见 → 理解 → 决策", subtitle="基础模型负责感知，增强算法负责判断，个体化引擎负责适配")
layers = [
    ("决策层", "个体化阈值 · 方案推荐 · PDI · 人工复核回流", "core/personalization.py · core/plan.py · services/training_service.py", GOLD),
    ("增强层", "ActionTracker · 连续置信度 · 自适应平滑 · FSM · DTW", "vision/action_engine.py · vision/pose_utils.py · vision/dtw_similarity.py", TEAL_DARK),
    ("感知层", "YOLO / 自定义 YOLO · ByteTrack · MediaPipe Pose / Hands", "vision/object_detector.py · services/camera_service.py", BLUE),
]
for i, (ttl, tech, files, col) in enumerate(layers):
    y = 2.05 + i * 1.48
    add_rect(s, 0.78, y, 11.78, 1.3, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_rect(s, 0.78, y, 0.16, 1.3, fill=col)
    add_text(s, ttl, 1.12, y + 0.2, 1.45, 0.42, size=18, color=col, bold=True)
    add_text(s, tech, 2.75, y + 0.18, 8.8, 0.45, size=15, color=INK, bold=True)
    add_text(s, files, 2.75, y + 0.72, 8.8, 0.32, size=10.5, color=MUTED)
add_text(s, "YOLO/自定义 YOLO 负责“看见物品”，MediaPipe 负责“看见人和手”，增强算法负责“判断是否真的完成”。",
         0.84, 6.58, 11.5, 0.32, size=11.5, color=MUTED)
add_footer(s, 10)

# 11 动作识别增强
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "04  技术亮点")
add_title(s, "动作识别精度增强：从“关键点”到“可靠行为”", subtitle="P0/P1 与后续精度优化已全部落地")
techs = [
    ("21 点手部关键点", "MediaPipe HandLandmarker + 五点掌心；手部模型缺失时回退 Pose 4 点掌心。"),
    ("帧号对齐与去重", "姿态与手部使用同一帧号，训练循环按 frame_id 去重，避免重复计数。"),
    ("肩宽归一化", "位移/距离按肩宽缩放，远近与体型差异不再明显改变动作阈值。"),
    ("自适应关键点平滑", "慢动作强平滑去抖，快动作减弱平滑。"),
    ("主人体锁定", "多人场景按清晰度、居中度、连续性锁定目标儿童，家长入镜不抢识别。"),
    ("手部一对一关联", "手部 21 点按最近手腕关联到左右手，减少错配与多人抢手。"),
]
for i, (ttl, desc) in enumerate(techs):
    x = 0.72 + (i % 3) * 4.05
    y = 2.08 + (i // 3) * 2.08
    add_rect(s, x, y, 3.75, 1.9, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_pill(s, f"0{i+1}", x + 0.2, y + 0.18, 0.62, 0.3, fill=BLUE if i < 3 else TEAL_DARK)
    add_card_title(s, ttl, x + 0.2, y + 0.58, 3.3, size=15)
    add_card_body(s, desc, x + 0.2, y + 1.0, 3.3, 0.72, size=11.5)
add_footer(s, 11)

# 12 物品与时序
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "04  技术亮点")
add_title(s, "物品、时序与置信度：让多步骤任务真正跑通", subtitle="生活技能任务需要同时判断“人做了什么”和“物品怎么动”")
left = [
    ("YOLO + ByteTrack", "检测结果带 track_id，同类物品稳定跟踪，防串台。"),
    ("家庭自定义模型", "custom_<类名>.pt 与 COCO 结果合并，识别自家物品。"),
    ("人-物交互识别", "掌心距、距离阈值与物品 ID 联合判断拿取/放置。"),
]
right = [
    ("连续行为 FSM", "寻找→接近→拿起→移动→放入，串联成完整任务链。"),
    ("DTW 相似度", "对动作/行为时序进行相似度判定，增强流程一致性。"),
    ("连续置信度", "命中率 × 规则裕量；ActionTracker 连续帧确认降低误判。"),
]
for i, (ttl, desc) in enumerate(left):
    y = 2.10 + i * 1.42
    add_rect(s, 0.72, y, 5.65, 1.26, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_circle(s, 0.98, y + 0.34, 0.52, BLUE)
    add_text(s, str(i + 1), 0.98, y + 0.35, 0.52, 0.5, size=13, color=WHITE,
             bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    add_card_title(s, ttl, 1.72, y + 0.2, 4.2, size=16)
    add_card_body(s, desc, 1.72, y + 0.62, 4.2, 0.5, size=11.5)
for i, (ttl, desc) in enumerate(right):
    y = 2.10 + i * 1.42
    add_rect(s, 6.82, y, 5.65, 1.26, fill=WHITE, line=LINE, rounded=True, radius=0.1)
    add_circle(s, 7.08, y + 0.34, 0.52, TEAL_DARK)
    add_text(s, str(i + 4), 7.08, y + 0.35, 0.52, 0.5, size=13, color=WHITE,
             bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    add_card_title(s, ttl, 7.82, y + 0.2, 4.2, size=16)
    add_card_body(s, desc, 7.82, y + 0.62, 4.2, 0.5, size=11.5)
add_text(s, "人工复核纠正结果会回流个体化档案，按儿童建立幅度、速度、惯用手参考范围。",
         0.82, 6.55, 11.5, 0.3, size=11.5, color=MUTED)
add_footer(s, 12)

# 13 报告与数据
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "训练报告：让每一次训练都有证据", subtitle="家长可读的分析报告 + 可追溯的原始记录 + 下一步建议")
add_image_card(s, str(ASSETS / "report_crop.png"), 0.72, 2.10, 5.95, 2.95,
               "训练分析报告弹窗：基线、本次表现、下一阶段目标")
stats = [
    ("100", "动作规则库", BLUE),
    ("14", "规范数据表", TEAL_DARK),
    ("P/R/F1", "识别评估口径", GOLD_DARK),
    ("29/29", "鉴权自检通过", CORAL),
]
for i, (num, label, col) in enumerate(stats):
    x = 7.12 + (i % 2) * 2.65
    y = 2.12 + (i // 2) * 1.58
    add_rect(s, x, y, 2.42, 1.42, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_text(s, num, x + 0.2, y + 0.18, 2.0, 0.62, size=26, color=col, bold=True)
    add_text(s, label, x + 0.2, y + 0.9, 2.0, 0.3, size=12, color=INK, bold=True)
add_rect(s, 7.12, 5.45, 5.07, 1.02, fill=NAVY, rounded=True, radius=0.13)
add_text(s, "内置样本 Micro P/R/F1 = 0.917 / 1.000 / 0.957\nMacro P/R/F1 = 0.941 / 0.971 / 0.951",
         7.38, 5.62, 4.55, 0.72, size=11.5, color="DCE8F7", spacing=1.15)
add_footer(s, 13)

# 14 语音交互
s = prs.slides.add_slide(blank); add_bg(s)
add_kicker(s, "03  核心功能")
add_title(s, "自然语音与家长录音：训练更贴近家庭", subtitle="选择音色即可试听；没有录音时用自然音色播报")
add_rect(s, 0.72, 2.08, 4.55, 4.35, fill=NAVY, rounded=True, radius=0.1)
add_text(s, "VOICE", 1.06, 2.25, 3.9, 0.34, size=12, color=GOLD, bold=True)
add_text(s, "让提示语\n听得清、听得懂、愿意听", 1.06, 2.82, 3.85, 1.25, size=25, color=WHITE, bold=True, spacing=1.18)
bars = [(0.35, BLUE), (0.62, CYAN), (0.42, GOLD), (0.82, WHITE), (0.5, CYAN), (0.7, GOLD), (0.38, BLUE)]
for i, (hh, col) in enumerate(bars):
    add_rect(s, 1.12 + i * 0.46, 4.8 - hh / 2, 0.22, hh, fill=col, rounded=True, radius=0.4)
add_text(s, "晓晓 / 云希等神经网络自然音色", 1.12, 5.42, 3.8, 0.36, size=14, color=WHITE, bold=True)
voice = [
    ("选择即试听", "下拉选择音色自动试听，也可输入自定义内容。"),
    ("家长录音优先", "6 类提示场景可录家长自己的声音，训练时优先播放。"),
    ("离线可回退", "未安装自然语音依赖或离线时自动回退系统语音。"),
    ("开关独立", "语音播报由训练页开关控制，与提示等级解耦。"),
]
for i, (ttl, desc) in enumerate(voice):
    x = 5.8 + (i % 2) * 3.35
    y = 2.10 + (i // 2) * 2.08
    add_rect(s, x, y, 3.05, 1.9, fill=WHITE, line=LINE, rounded=True, radius=0.12)
    add_pill(s, f"0{i+1}", x + 0.2, y + 0.18, 0.62, 0.3, fill=BLUE if i % 2 == 0 else TEAL_DARK)
    add_card_title(s, ttl, x + 0.2, y + 0.58, 2.65, size=15)
    add_card_body(s, desc, x + 0.2, y + 0.98, 2.65, 0.72, size=11.5)
add_footer(s, 14)

# 15 创新优势
s = prs.slides.add_slide(blank); add_bg(s, True)
add_kicker(s, "05  创新优势")
add_title(s, "项目含金量：面向真实家庭的四个关键突破", dark=True,
          subtitle="不是演示型算法堆叠，而是可运行、可记录、可复核、可迭代的系统")
adv = [
    ("家庭物品个体化", "自动采集 + YOLO 微调 + 多模型合并，解决自定义物品识别。"),
    ("个体化行为分析", "按儿童建立幅度/速度/惯用手参考范围，动态缩放阈值。"),
    ("全流程可追溯", "AI 结果与人工确认分表存储，视频回放与报告可核验。"),
    ("低门槛本地化", "普通摄像头、电脑本地运行，手机/平板局域网访问。"),
]
for i, (ttl, desc) in enumerate(adv):
    x = 0.72 + (i % 2) * 6.18
    y = 2.08 + (i // 2) * 1.95
    add_rect(s, x, y, 5.78, 1.6, fill="123A64", line="2D5A8A", rounded=True, radius=0.1)
    add_rect(s, x, y, 0.14, 1.6, fill=GOLD if i % 2 else CYAN)
    add_text(s, ttl, x + 0.38, y + 0.26, 5.0, 0.4, size=19, color=WHITE, bold=True)
    add_text(s, desc, x + 0.38, y + 0.78, 5.0, 0.62, size=12.5, color="C9D9EC", spacing=1.15)
add_rect(s, 0.72, 6.18, 11.9, 0.62, fill=BLUE, rounded=True, radius=0.16)
add_text(s, "边界清晰：AI 结果仅作辅助参考，不替代专业康复人员判断。", 1.0, 6.31, 11.35, 0.36,
         size=14, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_footer(s, 15, True)

# 16 结尾
s = prs.slides.add_slide(blank); add_bg(s, True)
add_rect(s, 0, 0, 0.16, H, fill=GOLD)
s.shapes.add_picture(ICON, Inches(5.55), Inches(0.85), width=Inches(2.25), height=Inches(2.25))
add_text(s, "让科技更懂陪伴", 0.8, 3.35, 11.7, 0.95, size=46, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_text(s, "慢一点也没关系，我们陪着你。", 0.8, 4.5, 11.7, 0.55,
         size=20, color=GOLD, bold=True, align=PP_ALIGN.CENTER)
add_text(s, "星伴AI · 基于计算机视觉与个体化行为分析的孤独症儿童家庭康复训练辅助系统",
         1.2, 5.45, 10.9, 0.42, size=14, color=WHITE, bold=True, align=PP_ALIGN.CENTER)
add_text(s, "github.com/mliko1/StarCompanion-AI", 1.2, 5.92, 10.9, 0.36,
         size=12.5, color=GOLD, align=PP_ALIGN.CENTER)
add_footer(s, 16, True)

prs.save(OUTPUT)
print(OUTPUT)
