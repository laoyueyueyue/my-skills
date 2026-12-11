# -*- coding: utf-8 -*-
"""把转写 json 导成可批注的 Excel：逐段一行，带时间戳、所属章节、空白备注列。

用途：用户边看边标色 / 写备注，复盘时用 Excel 搜索或按分片、章节筛选。

用法：
  python make_xlsx.py 输出.xlsx \
      --seg "第一场|BV1XXXXXXXXX1|转写原文/第一场_BV1XXXXXXXXX1.json" \
      --seg "第二场上|BV1XXXXXXXXX2 P1|转写原文/第二场上_BV1XXXXXXXXX2_P1.json" \
      --topic "2026-11-15 一句话问题-关键内容（文字全录版）.md" \
      --min-chars 0   # 默认即为 0（逐段不合并，保证行数=转写段数）；--topic 必须传文字全录版，勿传逻辑版

产出三个 sheet：
  原稿      序号 / 合并时间 / 分片 / 片内时间 / 所属章节 / 正文 / 备注
  分片      各分片的片源、时长、合并起止、段数、字数
  说明      用法与反查方法
"""
import argparse
import json
import math
import os
import re
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HEAD_FILL = PatternFill("solid", fgColor="2F3E46")
HEAD_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
NOTE_FILL = PatternFill("solid", fgColor="FFF9E3")
TS_FONT = Font(name="Consolas", size=9.5)
BODY_FONT = Font(name="Microsoft YaHei", size=10)
SMALL_FONT = Font(name="Microsoft YaHei", size=9, color="6B6B6B")
THIN = Side(style="thin", color="D0D0D0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

COLS = [
    ("序号", 6, "center"),
    ("合并起", 11, "center"),
    ("合并止", 11, "center"),
    ("分片", 11, "center"),
    ("片内起", 11, "center"),
    ("所属章节", 30, "left"),
    ("正文", 92, "left"),
    ("备注", 28, "left"),
]


def fmt(ms):
    s = int(ms // 1000)
    return "%02d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


def merge_segments(segs, min_chars=15, gap_ms=3000):
    """把过短的碎片并进后一段，避免「嗯」「哎」占满整行。

    VAD 会把一句话切成若干碎片，逐段一行既难读也难批注。合并到累计字数达到
    min_chars 就切行；两段间隔超过 gap_ms 则不合并（说明话题断了）。
    只在分片内部合并，不跨分片。
    """
    out = []
    buf = None
    for r in segs:
        if buf is None:
            buf = {"start": r["start"], "end": r["end"], "text": r["text"]}
        elif len(buf["text"]) < min_chars and r["start"] - buf["end"] <= gap_ms:
            buf["text"] += r["text"]
            buf["end"] = r["end"]
        else:
            out.append(buf)
            buf = {"start": r["start"], "end": r["end"], "text": r["text"]}
    if buf:
        out.append(buf)
    return out


def parse_topic(md_path):
    """从成稿 md 解析 [(章节标题, 起秒, 止秒)]，用于反推每段归属。

    同时收 h2 与 h3；匹配时取范围最小的那个，所以小节会盖过大章。
    """
    if not md_path or not os.path.exists(md_path):
        return []
    text = open(md_path, encoding="utf-8").read()
    out = []
    cur = None
    for line in text.splitlines():
        m = re.match(r"^(#{2,3})\s+(.*)$", line)
        if m:
            cur = re.sub(r"\s*[#*`]+\s*$", "", m.group(2)).strip()
            continue
        m = re.match(r'<span class="chapmeta">(.*?)</span>', line.strip())
        if m and cur:
            stamps = re.findall(r"(\d{2}):(\d{2}):(\d{2})", m.group(1))
            if stamps:
                secs = [int(h) * 3600 + int(mi) * 60 + int(s) for h, mi, s in stamps]
                out.append((cur, min(secs), max(secs)))
            cur = None
    return out


# 章节空档的容忍阈值（秒）。空档在这以内视为「同一话题讲到一半」，归上一章；
# 超过则留空——空档很长的多半是被删掉的放歌、闲聊、弹幕互动，归给某章会误导筛选。
GAP_TOLERANCE = 90


def pick_topic(t, topics, gap=GAP_TOLERANCE):
    """t 为秒（与 chapmeta 解析出的秒对齐）"""
    if not topics:
        return ""
    hits = [(b - a, name) for name, a, b in topics if a <= t <= b]
    if hits:
        return min(hits)[1]
    prev = [(b, name) for name, a, b in topics if b < t]
    if prev:
        b, name = max(prev)
        if t - b <= gap:
            return name
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seg", action="append", required=True,
                    help="分片名|片源|json路径")
    ap.add_argument("--topic", default=None, help="文字全录版 md（兼容旧版文字筛选版，勿传逻辑版），用于解析章节归属")
    ap.add_argument("--title", default="", help="写进说明页的标题")
    ap.add_argument("--gap", type=int, default=GAP_TOLERANCE,
                    help="章节空档容忍秒数，超过则留空（默认 %d）" % GAP_TOLERANCE)
    ap.add_argument("--min-chars", type=int, default=0,
                    help="短段合并阈值，默认 0（逐段不合并，保证行数=json段数）；如需可读压缩版可显式传 15")
    args = ap.parse_args()

    segs = []
    for s in args.seg:
        parts = s.split("|")
        if len(parts) != 3:
            sys.exit("--seg 需要三段式：分片名|片源|json路径，收到：%s" % s)
        name, src, path = parts
        d = json.load(open(path, encoding="utf-8"))
        segs.append({"name": name, "src": src, "dur": d["duration_ms"],
                     "segs": d["segments"]})

    topics = parse_topic(args.topic)

    wb = Workbook()
    ws = wb.active
    ws.title = "原稿"

    for i, (h, w, _) in enumerate(COLS, 1):
        c = ws.cell(row=1, column=i, value=h)
        c.fill, c.font, c.border = HEAD_FILL, HEAD_FONT, BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 30

    off = 0
    row = 2
    meta = []
    for sg in segs:
        start_off = off
        n_char = 0
        rows = (merge_segments(sg["segs"], args.min_chars)
                if args.min_chars > 0 else sg["segs"])
        for r in rows:
            t_abs = off + r["start"]
            spk = (r.get("speaker") or "").strip()
            body = ("[%s] %s" % (spk, r["text"])) if spk else r["text"]
            n_char += len(body)
            vals = [row - 1, fmt(t_abs), fmt(off + r["end"]), sg["name"],
                    fmt(r["start"]), pick_topic(t_abs / 1000.0, topics, args.gap), body, ""]
            for i, v in enumerate(vals, 1):
                c = ws.cell(row=row, column=i, value=v)
                c.border = BORDER
                if i in (1, 2, 3, 4, 5):
                    c.font = TS_FONT if i in (2, 3, 5) else SMALL_FONT
                    c.alignment = Alignment(horizontal="center", vertical="center")
                elif i == 6:
                    c.font = SMALL_FONT
                    c.alignment = Alignment(horizontal="left", vertical="center",
                                            wrap_text=True)
                elif i == 7:
                    c.font = BODY_FONT
                    c.alignment = Alignment(horizontal="left", vertical="center",
                                            wrap_text=True)
                else:
                    c.fill = NOTE_FILL
                    c.alignment = Alignment(horizontal="left", vertical="center",
                                            wrap_text=True)
            lines = max(1, math.ceil(len(body) / 44))
            ws.row_dimensions[row].height = min(15 * lines + 6, 156)
            row += 1
        off += sg["dur"]
        meta.append({"name": sg["name"], "src": sg["src"], "dur": sg["dur"],
                     "start": start_off, "end": off - 1,
                     "n": len(sg["segs"]), "chars": n_char})

    ws.freeze_panes = "B2"
    ws.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(COLS)), row - 1)

    # ---- 分片页 ----
    w2 = wb.create_sheet("分片")
    h2 = ["分片", "片源", "时长", "合并起始", "合并结束", "段数", "字数"]
    for i, h in enumerate(h2, 1):
        c = w2.cell(row=1, column=i, value=h)
        c.fill, c.font, c.border = HEAD_FILL, HEAD_FONT, BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")
    for w, col in zip([14, 28, 12, 12, 12, 8, 10], range(1, 8)):
        w2.column_dimensions[get_column_letter(col)].width = w
    for i, m in enumerate(meta, 2):
        vals = [m["name"], m["src"],
                "%.1f 分" % (m["dur"] / 60000),
                fmt(m["start"]), fmt(m["end"]), m["n"], m["chars"]]
        for j, v in enumerate(vals, 1):
            c = w2.cell(row=i, column=j, value=v)
            c.border = BORDER
            c.font = SMALL_FONT
            c.alignment = Alignment(horizontal="center" if j != 2 else "left",
                                    vertical="center")
    w2.freeze_panes = "A2"

    # ---- 说明页 ----
    w3 = wb.create_sheet("说明")
    w3.column_dimensions["A"].width = 96
    lines = [
        (args.title or "转写原稿（可批注）", Font(name="Microsoft YaHei", size=14, bold=True)),
        ("", BODY_FONT),
        ("本表用途", Font(name="Microsoft YaHei", size=10, bold=True)),
        ("逐段一行，边看边在「备注」列写字、或者给整行填色，复盘时用 Ctrl+F 直接搜正文。", SMALL_FONT),
        ("", BODY_FONT),
        ("怎么反查原片", Font(name="Microsoft YaHei", size=10, bold=True)),
        ("「合并时间」是多段累加后的时间轴，不是钟表时间；「片内时间」是这一段在它所属那个视频里的位置。", SMALL_FONT),
        ("跳到原片：用「片内时间」。例：片内 00:03:12 → bilibili 播放器拖到 3 分 12 秒。", SMALL_FONT),
        ("", BODY_FONT),
        ("几个好用的操作", Font(name="Microsoft YaHei", size=10, bold=True)),
        ("1. 首行已冻结，滚动时表头不动；已开自动筛选，可只显示某一场或某一章。", SMALL_FONT),
        ("2. 按「分片」筛选，可以只看第一场 / 第二场上 / 第二场下。", SMALL_FONT),
        ("3. 按「所属章节」筛选，可以只看某一个主题；留空的是未归入成稿的段落（闲聊、被删部分）。", SMALL_FONT),
        ("4. 备注列是浅黄底，可直接写；想标重点就给整行填充颜色。", SMALL_FONT),
        ("", BODY_FONT),
        ("分片对照", Font(name="Microsoft YaHei", size=10, bold=True)),
    ]
    for i, (txt, font) in enumerate(lines, 1):
        c = w3.cell(row=i, column=1, value=txt)
        c.font = font
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    r = len(lines) + 1
    for m in meta:
        c = w3.cell(row=r, column=1,
                    value="%s｜%s｜%s – %s｜%.1f 分钟" % (
                        m["name"], m["src"], fmt(m["start"]), fmt(m["end"]),
                        m["dur"] / 60000))
        c.font = SMALL_FONT
        c.alignment = Alignment(horizontal="left", vertical="center")
        r += 1

    wb.save(args.out)
    print("[ok] %s" % args.out)
    print("     共 %d 段 / %d 行；分片 %d 个；章节 %d 个" % (
        row - 2, row - 2, len(meta), len(topics)))


if __name__ == "__main__":
    main()
