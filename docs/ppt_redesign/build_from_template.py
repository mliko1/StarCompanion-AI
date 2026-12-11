# -*- coding: utf-8 -*-
"""以用户提供的《科技行业.pptx》为模板重制星伴AI项目介绍。

保留模板 16 页版式、配色、图形、母版与装饰元素；逐格替换文本、内容图片、
图表数据；彻底清除第一PPT/1ppt 水印、赛事 logo、版权页链接与文档属性残留。
所有产物写入 D 盘项目目录。
"""

import io
import math
import re
import shutil
import zipfile
from copy import deepcopy
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Pt

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent.parent
TPL = ROOT / "template" / "科技行业.pptx"
SHOTS = PROJ / "docs" / "screenshots"
ASSETS = ROOT / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)
ICON = PROJ / "assets" / "app_icon.png"
ICON_CIRCLE = ASSETS / "app_icon_circle.png"
OUTPUT = ROOT / "星伴AI_项目介绍_重设计版.pptx"
TMP = ROOT / "_build_tmp.pptx"

FONT = "Microsoft YaHei"
NAVY = "081B33"
BLUE = "1F6FEB"
GOLD = "F7C948"

# 项目真实截图：用于替换模板中的证书/文档/人物占位图
SHOT = {
    "dashboard": SHOTS / "dashboard.png",
    "training": SHOTS / "training.png",
    "training_screen": SHOTS / "training_screen.png",
    "calibration": SHOTS / "calibration.png",
    "report": SHOTS / "professional_report.png",
    "reports": SHOTS / "reports.png",
    "review": SHOTS / "review.png",
}


# ---------------------------------------------------------------- 素材准备
def make_icon_circle():
    if ICON_CIRCLE.exists():
        return
    im = Image.open(ICON).convert("RGBA").resize((900, 900))
    mask = Image.new("L", (900, 900), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 899, 899), fill=255)
    canvas = Image.new("RGBA", (900, 900), (8, 27, 51, 255))
    canvas.paste(im, (0, 0), mask)
    canvas.save(ICON_CIRCLE)


def make_banner():
    """版权页大 logo 替换为项目横幅，比例与原图一致避免拉伸。"""
    out = ASSETS / "_brand_banner.png"
    im = Image.new("RGBA", (1200, 520), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i in range(1200):
        a = int(30 * (1 - abs(i - 600) / 600))
        d.line((i, 0, i, 520), fill=(31, 111, 235, max(0, a)))
    icon = Image.open(ICON_CIRCLE).convert("RGBA").resize((330, 330))
    im.alpha_composite(icon, (150, 95))
    try:
        f1 = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 88)
        f2 = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 34)
    except OSError:
        f1 = f2 = ImageFont.load_default()
    d.text((520, 150), "星伴AI", font=f1, fill=(8, 27, 51, 255))
    d.text((525, 275), "家庭康复训练辅助系统", font=f2, fill=(31, 111, 235, 255))
    d.text((525, 330), "计算机视觉 · 个体化行为分析", font=f2, fill=(83, 99, 122, 255))
    im.save(out)
    return out


def crop_ratio(src, ratio, name, focus=0.32):
    """按目标显示框宽高比裁切截图，避免替换后被拉伸变形。"""
    out = ASSETS / name
    im = Image.open(src).convert("RGB")
    w, h = im.size
    cur = w / h
    if cur > ratio:
        nw = int(h * ratio)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w / ratio)
        top = int((h - nh) * focus)
        top = max(0, min(h - nh, top))
        im = im.crop((0, top, w, top + nh))
    im.save(out)
    return out


# ---------------------------------------------------------------- 形状工具
def get_shape(slide, path):
    """按 '20.1' 这类索引路径取得形状（支持组合内形状）。"""
    shapes = slide.shapes
    node = None
    for part in str(path).split("."):
        node = shapes[int(part)]
        if node.shape_type == 6:
            shapes = node.shapes
    return node


def keep_text(shape, text):
    """只替换 <a:t> 文字，完全保留模板的字体、字号、渐变色与排版效果。"""
    from pptx.oxml.ns import qn
    if not shape.has_text_frame:
        return
    ts = list(shape._element.iter(qn("a:t")))
    if not ts:
        return
    ts[0].text = str(text)
    for t in ts[1:]:
        t.text = ""


def set_text(shape, text, size=None, bold=None, color=None):
    """保留模板字体/颜色/对齐，替换文字并自适应字号避免溢出。"""
    if not shape.has_text_frame:
        return
    tf = shape.text_frame
    paras = tf.paragraphs
    p0 = paras[0]
    runs = [r for p in paras for r in p.runs]
    if not runs:
        return
    base = runs[0].font
    # 模板未显式给出字号时，用 20pt 作为上限而不是 18pt，避免标题被压小
    font_size = size or (base.size.pt if base.size else 20)
    # 依据框宽与字数估算所需字号（中文全角宽度约等于字号）
    w_pt = shape.width / 12700
    h_pt = shape.height / 12700
    if w_pt > 0 and h_pt > 0:
        lines = str(text).count("\n") + 1
        chars = max(len(seg) for seg in str(text).split("\n"))
        fs = font_size
        while fs > 8:
            per_line = max(1, int(w_pt / (fs * 1.02)))
            need = math.ceil(chars / per_line) * fs * 1.35 + (lines - 1) * fs * 0.4
            if need <= h_pt * 1.08:
                break
            fs -= 0.5
        font_size = fs
    # 只保留第一段第一 run，沿用其 rPr（字体、字号、颜色、加粗）
    r0 = p0.runs[0] if p0.runs else p0.add_run()
    r0.text = str(text)
    r0.font.size = Pt(font_size)
    if bold is not None:
        r0.font.bold = bold
    if color:
        from pptx.dml.color import RGBColor
        r0.font.color.rgb = RGBColor.from_string(color)
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    for r in list(p0.runs)[1:]:
        r._r.getparent().remove(r._r)


def delete_shape(shape):
    el = shape._element
    el.getparent().remove(el)


def set_pic(slide, shape, img_path, keep_ratio=True):
    """原位替换图片源，保持形状层级、位置、尺寸与图形效果。"""
    from pptx.oxml.ns import qn
    blip_fill = shape._element.blipFill
    blip = blip_fill.blip
    src = img_path
    if keep_ratio:
        src = crop_ratio(img_path, shape.width / shape.height,
                         f"_fit_{img_path.stem}_{int(shape.width / shape.height * 100)}.png")
    part, rid = slide.part.get_or_add_image_part(str(src))
    blip.set(qn("r:embed"), rid)
    # 移除艺术效果层（引用旧图）与裁剪，避免旧图残留或新图被裁坏
    for tag in ("a:srcRect", "a:extLst"):
        for el in list(blip_fill.findall(qn(tag))):
            blip_fill.remove(el)
    for el in list(blip.findall(qn("a:extLst"))):
        blip.remove(el)
    for el in list(blip.findall(qn("a:alphaModFix"))):
        blip.remove(el)


# ---------------------------------------------------------------- 页内容映射
# 顶部标题条：多数内容页 shape 12 = 大标题，shape 11/13 等 = 栏目名
HEADERS = {
    4: "系统总览：从动作到行为",
    5: "核心功能：家庭训练闭环",
    6: "核心功能：六大能力模块",
    7: "识别精度增强技术",
    8: "个体化适应：一人一档",
    9: "可量化的工程规模",
    11: "系统真实界面",
    12: "家庭校准：认识自家物品",
    13: "技术亮点 × 创新优势",
    14: "创新优势",
}

# 各页「大标题 / 左上角栏目名」的形状索引（模板不同页索引不一致）
HEADER_IDX = {
    4: (12, 13), 5: (11, 12), 6: (11, 12), 7: (30, 31),
    8: (11, 12), 9: (11, 12), 11: (11, 12), 12: (11, 12),
    13: (11, 12), 14: (11, 12),
}
# 封面书法大字：模板四格各有独立字号与书法字体，只能替换 <a:t> 不能重设字号
KEEP = {
    # 按形状水平位置 9 -> 11 -> 10 -> 12 读作「星伴同行」
    1: {9: "星", 11: "伴", 10: "同", 12: "行"},
}

# 个别形状的版式微调：字号(pt)、颜色、宽度/顶部位置(英寸)
STYLE = {
    10: {2: {"size": 48, "color": "4DD0E1"}},
    12: {34: {"size": 18}},
    15: {11: {"width": 2.6, "top": 5.16, "size": 18},
         15: {"width": 3.7, "top": 5.75, "size": 12}},
    16: {2: {"size": 20}},
}

TEXT = {
    1: {
        6: "计算机视觉\n姿态分析", 7: "家庭场景\n可追溯记录",
        8: "孤独症儿童家庭康复训练辅助系统",
        14: "星伴AI", 15: "项目团队：", 18: "2026", 19: "项目版本：",
    },
    2: {
        5: "项目定位", 6: "核心功能", 7: "技术亮点",
        8: "创新优势", 9: "系统实测", 10: "应用价值",
        13: "Contents",
    },
    3: {2: "项目定位与核心功能"},
    4: {
        16: "本地运行", 18: "01", 19: "摄像头采集，算法与数据留在本机。",
        28: "姿态感知", 30: "02", 31: "33 点姿态 + 21 点手部关键点。",
        32: "任务理解", 34: "03", 35: "YOLO + ByteTrack 与连续行为 FSM。",
        36: "报告闭环", 38: "04", 39: "自动生成八部分专业报告。",
        22: "可在真实家庭长期运行的训练系统",
    },
    5: {
        18: "面向孤独症儿童家庭康复训练，用普通摄像头识别动作、姿态与人-物交互，辅助行为记录、提示依赖分析与个体化决策。",
        20: "首页看统计与训练状态，训练页看实时识别。",
        22: "视觉识别 → 行为判定 → 记录复核 → 个体化推荐",
        28: "AI 结果与人工确认分表存储，视频可回放。",
    },
    6: {
        13: "工程规模指标", 14: "四大能力模块",
        18: "训练计划 · 实时识别 · 语音提示 · 专业报告",
        17: "图表为工程规模指标，非财务数据。",
        19: "姿态与动作", 20: "MediaPipe Pose 33 点与 100 个动作规则。",
        22: "物品与交互", 23: "YOLO + ByteTrack 稳定跟踪同名物品。",
        25: "任务与时序", 26: "连续行为 FSM 与 DTW 相似度判定。",
        28: "个体化决策", 29: "PDI、独立完成率与可解释建议。",
        "37.1": "动作规则数", 38: "规则覆盖",
    },
    7: {
        34: "基础模型看见，增强技术判断动作。",
        35: "全部落地于源码，可按文件核对。",
        44: "从关键点平滑到连续置信度",
        56: "姿态", 59: "手部",
        62: "主人体", 63: "手部关联",
        68: "自适应平滑", 72: "肩宽归一",
        76: "连续置信度", 77: "动作跟踪",
        78: "同帧对齐", 81: "物品跟踪", 82: "家庭模型",
    },
    8: {
        "16.5": "采集个人数据", "17.5": "家长人工复核", "18.5": "阈值逐步收敛",
        19: "首次训练仅记录待确认，逐步建立个人参考范围。",
        20: "不确定结果标记 uncertain，交家长确认。",
        21: "多次训练与人工审核后才收敛阈值。",
        28: "一人一档，逐步收敛",
    },
    9: {
        21: "29/29\n鉴权自检", 53: "100 个\n动作规则", 56: "14 张\n数据表", 59: "16 项\n自检脚本",
        41: "视觉层", 42: "33 姿态点\n21 手部点",
        43: "算法层", 44: "100 规则\nFSM + DTW",
        46: "数据层", 47: "14 张表\n分表存储",
        48: "验证层", 49: "29/29 鉴权\n10 轮演示",
        "50.1": "基线", "50.2": "当前",
    },
    10: {2: "技术亮点与创新优势"},
    11: {
        14: "网页端、训练大屏、专业报告，真实运行界面。",
        "15.0": "首页仪表盘", "16.0": "训练操作",
        "17.0": "训练大屏", "18.0": "家庭校准",
        "19.0": "专业报告",
    },
    12: {
        16: "家长怎么操作", 17: "系统自动完成",
        18: "把物品放进绿色引导框缓慢转动。",
        19: "自动采集并生成 YOLO 标注", 20: "早停自动训练到收敛",
        21: "导出家庭专属模型",
        41: "训练完成自动纳入目标候选。",
        42: "重新校准覆盖旧模型", 43: "训练页自动同步候选",
        44: "基础模型与家庭模型合并",
        33: "场景：家庭", 34: "校准入口",
    },
    13: {
        20: "视觉识别", 21: "行为分析",
        22: "同帧对齐", 23: "自适应平滑", 24: "肩宽归一",
        25: "主人体锁定", 26: "物品跟踪",
        27: "连续置信度", 28: "评估闭环",
        29: "物品个体化", 30: "个体化阈值",
        31: "全流程可追溯", 32: "低门槛本地化",
        33: "可解释建议", 34: "人工复核回流",
        35: "AI 仅作辅助参考",
        36: "左侧落地算法，右侧项目价值。",
        38: "可运行 · 可复核 · 可迭代",
    },
    14: {
        16: "家庭物品个体化", 17: "自动采集 + YOLO 微调 + 多模型合并。",
        18: "个体化行为分析", 19: "按儿童建立参考范围，动态缩放阈值。",
        20: "全流程可追溯", 21: "AI 与人工分表存储，评估闭环防退化。",
    },
    15: {
        6: "计算机视觉\n姿态分析", 7: "家庭场景\n可追溯记录",
        8: "孤独症儿童家庭康复训练辅助系统",
        9: "一路陪伴",
        11: "星伴AI 项目组", 12: "项目团队：",
        15: "github.com/mliko1/StarCompanion-AI", 16: "开源地址：",
    },
    16: {
        0: "项目资料：github.com/mliko1/StarCompanion-AI",
        2: "技术栈\nFastAPI · Vue3 · YOLO · MediaPipe",
        3: "交付内容\n网页系统、家庭校准、专业报告",
    },
}

# 需要替换为项目截图的图片：页 -> {路径: 截图键}
PICS = {
    5: {15: "dashboard", 16: "training", 17: "calibration", 25: "review"},
    7: {46: "dashboard", 47: "training", 48: "calibration", 49: "reports", 52: "review"},
    8: {25: "dashboard", 26: "training", 27: "calibration"},
    11: {"20.0": "dashboard", "21.0": "training", "22.0": "training",
         "23.0": "calibration", "24.0": "report", 28: "reports"},
    12: {27: "dashboard", 28: "training", 29: "calibration", 30: "reports", 31: "dashboard"},
    14: {13: "calibration"},
}

# 需要替换为项目图标（清除水印/人物占位）：页 -> 路径列表
ICON_PICS = {
    1: ["3.0"],
    15: ["3.0"],
}
# 版权页大 logo 换成项目横幅
BANNER_PICS = {16: [4]}

# 需要删除的水印形状：页 -> 路径列表
DELETE = {
    1: ["3.1"],
    15: ["3.1"],
    14: [35],
}

# 图表数据替换：chartN.xml 的 <c:v> 按出现顺序替换。
# 注意 numCache 中的 <c:v> 必须是数字，只有 strCache 才能放中文。
CHART_VALUES = {
    "chart1.xml": ["工程规模", "姿态点", "手部点", "数据表", "语音场景", "自检项", "动作规则",
                   "100", "33", "21", "14", "6", "16"],
    "chart2.xml": ["规则覆盖", "姿态点", "手部点", "数据表", "语音场景", "自检项", "动作规则",
                   "1.00", "0.92", "0.88", "0.95", "0.90", "1.00"],
    "chart3.xml": ["基线", "2026", "4", "当前", "2026", "21"],
    "chart4.xml": ["基线", "2026", "1", "当前", "2026", "100"],
    "chart5.xml": ["基线", "2026", "2", "当前", "2026", "14"],
    "chart6.xml": ["基线", "2026", "1", "当前", "2026", "29"],
}


def build():
    make_icon_circle()
    prs = Presentation(str(TPL))
    slides = list(prs.slides)

    # 1) 文字逐格替换
    for page, mapping in TEXT.items():
        slide = slides[page - 1]
        for path, text in mapping.items():
            if text is None:
                continue
            try:
                set_text(get_shape(slide, path), text)
            except (IndexError, AttributeError, ValueError) as e:
                print(f"[warn] text s{page} {path}: {e}")

    # 1a) 封面书法大字：保留模板字号与字体效果
    for page, mapping in KEEP.items():
        slide = slides[page - 1]
        for path, text in mapping.items():
            keep_text(get_shape(slide, path), text)

    # 1b) 页眉：逐页按实际索引写大标题与左上角栏目名，清除模板占位符
    for page, title in HEADERS.items():
        slide = slides[page - 1]
        ti, si = HEADER_IDX[page]
        set_text(get_shape(slide, ti), title)
        set_text(get_shape(slide, si), "星伴AI")

    # 2) 图片替换
    for page, mapping in PICS.items():
        slide = slides[page - 1]
        for path, key in mapping.items():
            try:
                set_pic(slide, get_shape(slide, path), SHOT[key])
            except (IndexError, AttributeError, ValueError) as e:
                print(f"[warn] pic s{page} {path}: {e}")
    for page, paths in ICON_PICS.items():
        slide = slides[page - 1]
        for path in paths:
            try:
                set_pic(slide, get_shape(slide, path), ICON_CIRCLE, keep_ratio=False)
            except (IndexError, AttributeError, ValueError) as e:
                print(f"[warn] icon s{page} {path}: {e}")
    for page, paths in BANNER_PICS.items():
        slide = slides[page - 1]
        for path in paths:
            try:
                set_pic(slide, get_shape(slide, path), make_banner(), keep_ratio=False)
            except (IndexError, AttributeError, ValueError) as e:
                print(f"[warn] banner s{page} {path}: {e}")
    for page, paths in DELETE.items():
        slide = slides[page - 1]
        for path in paths:
            try:
                delete_shape(get_shape(slide, path))
            except (IndexError, AttributeError) as e:
                print(f"[warn] delete s{page} {path}: {e}")

    # 4) 个别形状版式微调（章节页字号、结束页字段宽度、长文本字号）
    for page, mapping in STYLE.items():
        slide = slides[page - 1]
        for path, opt in mapping.items():
            shape = get_shape(slide, path)
            if "width" in opt:
                shape.width = int(opt["width"] * 914400)
            if "top" in opt:
                shape.top = int(opt["top"] * 914400)
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    if "size" in opt:
                        run.font.size = Pt(opt["size"])
                    if "color" in opt:
                        from pptx.dml.color import RGBColor
                        run.font.color.rgb = RGBColor.from_string(opt["color"])

    prs.save(str(TMP))
    postprocess()
    print("OUTPUT", OUTPUT)


# ---------------------------------------------------------------- 包级清理
def postprocess():
    """清除模板包内所有水印字符串、超链接、备注、主题名与旧图表数据。"""
    repl_text = {
        "第一PPT，www.1ppt.com": "星伴AI",
        " 第一PPT，www.1ppt.com ": "星伴AI",
        "第一PPT，www.1ppt.com ": "星伴AI",
        "第一PPT": "星伴AI",
        "www.1ppt.com": "github.com/mliko1/StarCompanion-AI",
        "http://www.1ppt.com/hangye/": "",
        "https://www.1ppt.com/": "",
        "科技行业": "星伴AI 项目介绍",
    }
    with zipfile.ZipFile(TMP) as zin:
        items = [(n, zin.read(n)) for n in zin.namelist()]
    out = []
    for name, data in items:
        if name.endswith(".xml") or name.endswith(".rels"):
            s = data.decode("utf-8", "ignore")
            # 删除所有指向 1ppt 的外部超链接关系
            s = re.sub(r'<Relationship[^>]*TargetMode="External"[^>]*/>', "", s)
            s = re.sub(r'<Relationship[^>]*Target="[^"]*1ppt[^"]*"[^>]*/>', "", s)
            # 删除悬空的超链接点击元素
            s = re.sub(r"<a:hlinkClick[^>]*/>", "", s)
            # 图表数据
            base = name.split("/")[-1]
            if name.startswith("ppt/charts/") and base in CHART_VALUES:
                vals = CHART_VALUES[base]
                idx = [0]
                def sub(m):
                    i = idx[0]
                    idx[0] += 1
                    return f"<c:v>{vals[i]}</c:v>" if i < len(vals) else m.group(0)
                s = re.sub(r"<c:v>[^<]*</c:v>", sub, s)
            # 备注页：清空模板来源说明
            if name.startswith("ppt/notesSlides/") and name.endswith(".xml"):
                s = re.sub(r"<a:t>[^<]*</a:t>", "<a:t></a:t>", s)
            # 主题名
            if name.startswith("ppt/theme/"):
                s = re.sub(r'(<a:theme[^>]*name=")[^"]*(")', r"\g<1>星伴AI\g<2>", s)
            # 文档属性
            if name == "docProps/core.xml":
                s = re.sub(r"<dc:title>.*?</dc:title>", "<dc:title>星伴AI 项目介绍</dc:title>", s)
                s = re.sub(r"<dc:creator>.*?</dc:creator>", "<dc:creator>星伴AI 项目组</dc:creator>", s)
                s = re.sub(r"<cp:keywords>.*?</cp:keywords>", "<cp:keywords>计算机视觉；个体化行为分析；家庭康复</cp:keywords>", s)
                s = re.sub(r"<dc:description>.*?</dc:description>", "<dc:description>孤独症儿童家庭康复训练辅助系统</dc:description>", s)
            if name == "docProps/app.xml":
                s = re.sub(r"<Manager>.*?</Manager>", "<Manager>星伴AI 项目组</Manager>", s)
                s = re.sub(r"<Company>.*?</Company>", "<Company>星伴AI</Company>", s)
            # 版式中残留的 URL 文本
            if name.startswith("ppt/slideLayouts/") and name.endswith(".xml"):
                s = re.sub(r"<a:t>[^<]*1ppt[^<]*</a:t>", "<a:t></a:t>", s, flags=re.I)
            for a, b in repl_text.items():
                s = s.replace(a, b)
            data = s.encode("utf-8")
        out.append((name, data))
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in out:
            zout.writestr(name, data)
    TMP.unlink(missing_ok=True)


if __name__ == "__main__":
    build()
