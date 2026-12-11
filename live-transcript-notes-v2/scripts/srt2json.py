#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""srt2json.py — 把已有字幕（.srt / .vtt / 带时间戳 .txt）转为标准转写 JSON、TXT 与原稿 MD。

为什么需要它
------------
Skill 的下游脚本（make_xlsx / coverage_check / ts_check / chunk_raw / precheck）
统一依赖标准分段 JSON（含 duration_ms、n_segments、segments[{start, end, text}]）。
遇到 YouTube、播客、剪映导出的现成字幕时，先用本脚本转换，即可直接进入全套质检流程。

用法
----
  python scripts/srt2json.py input.srt --outdir "转写原文" --prefix "访谈"
  python scripts/srt2json.py input.vtt --outdir "转写原文" --raw-md "2026-12-08 原稿-带时间戳.md" --dedup
"""
import argparse
import json
import os
import re
import sys

TS_LINE_RE = re.compile(
    r"^\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})(.*)$"
)
TXT_LINE_RE = re.compile(
    r"^\**\s*\[(\d{2}):(\d{2}):(\d{2})(?:-(\d{2}):(\d{2}):(\d{2}))?\]\**\s*(?:#\d+\s*)?(.*)$"
)
VOICE_TAG_RE = re.compile(r"<v\s+([^>]+)>")
HTML_TAG_RE = re.compile(r"<[^>]+>")


def to_ms(h, m, s, ms):
    hh = int(h) if h else 0
    return ((hh * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms.ljust(3, "0")[:3])


def fmt_ts(ms):
    sec = max(0, int(ms // 1000))
    return "%02d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def join_lines(lines):
    """拼接字幕多行文本：中文行间不加多余空格，英文/数字边界保留空格。"""
    cleaned = [ln.strip() for ln in lines if ln.strip()]
    if not cleaned:
        return ""
    out = cleaned[0]
    for nxt in cleaned[1:]:
        if re.search(r"[A-Za-z0-9]$", out) and re.match(r"^[A-Za-z0-9]", nxt):
            out += " " + nxt
        else:
            out += nxt
    return out


def clean_caption_text(lines):
    """提取 VTT <v Speaker> 标签并剥离内联 HTML/时间标签。"""
    speaker = None
    cleaned = []
    for raw in lines:
        m = VOICE_TAG_RE.search(raw)
        if m and not speaker:
            speaker = m.group(1).strip()
        txt = HTML_TAG_RE.sub("", raw).strip()
        if txt:
            cleaned.append(txt)
    return join_lines(cleaned), speaker


def parse_srt_or_vtt(content):
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n+", content.strip())
    segments = []
    for blk in blocks:
        lines = [ln for ln in blk.split("\n") if ln.strip()]
        if not lines:
            continue
        head = lines[0].strip().upper()
        if head.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        ts_idx = None
        for i, ln in enumerate(lines[:3]):
            if "-->" in ln:
                ts_idx = i
                break
        if ts_idx is None:
            continue
        m = TS_LINE_RE.match(lines[ts_idx])
        if not m:
            continue
        start_ms = to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        end_ms = to_ms(m.group(5), m.group(6), m.group(7), m.group(8))
        text, speaker = clean_caption_text(lines[ts_idx + 1:])
        if not text:
            continue
        seg = {"start": start_ms, "end": max(end_ms, start_ms), "text": text}
        if speaker:
            seg["speaker"] = speaker
        segments.append(seg)
    return segments


def parse_timestamped_txt(content):
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    raw_items = []
    for line in content.splitlines():
        m = TXT_LINE_RE.match(line.strip())
        if not m:
            continue
        start_ms = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) * 1000
        end_ms = None
        if m.group(4):
            end_ms = (int(m.group(4)) * 3600 + int(m.group(5)) * 60 + int(m.group(6))) * 1000
        body = m.group(7).strip()
        speaker = None
        sm = re.match(r"^\[([^\]]+)\]\s*(.+)$", body)
        if sm:
            speaker, body = sm.group(1).strip(), sm.group(2).strip()
        if body:
            raw_items.append((start_ms, end_ms, body, speaker))

    segments = []
    for i, (s, e, body, spk) in enumerate(raw_items):
        if e is None:
            e = raw_items[i + 1][0] if i + 1 < len(raw_items) else s + 3000
        seg = {"start": s, "end": max(e, s), "text": body}
        if spk:
            seg["speaker"] = spk
        segments.append(seg)
    return segments


def dedup_adjacent(segments):
    """合并连续完全相同的文本片段（处理 YouTube VTT 滚动字幕重复行）。"""
    if not segments:
        return segments
    out = [dict(segments[0])]
    for seg in segments[1:]:
        prev = out[-1]
        if seg["text"] == prev["text"] and seg.get("speaker") == prev.get("speaker"):
            prev["end"] = max(prev["end"], seg["end"])
        else:
            out.append(dict(seg))
    return out


def main():
    ap = argparse.ArgumentParser(description="将 .srt / .vtt / 带时间戳 .txt 转为标准转写 JSON")
    ap.add_argument("input", help="输入字幕文件（.srt / .vtt / .txt）")
    ap.add_argument("--outdir", default=".", help="JSON 与 TXT 输出目录")
    ap.add_argument("--prefix", default=None, help="输出文件名前缀（默认取输入文件名）")
    ap.add_argument("--raw-md", default=None, help="可选：同时生成 原稿-带时间戳.md 路径")
    ap.add_argument("--dedup", action="store_true", help="合并相邻完全重复的字幕行")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        sys.exit("找不到输入文件：%s" % args.input)

    ext = os.path.splitext(args.input)[1].lower()
    with open(args.input, encoding="utf-8-sig", errors="replace") as f:
        content = f.read()

    if ext in (".srt", ".vtt"):
        segments = parse_srt_or_vtt(content)
    elif ext == ".txt":
        segments = parse_timestamped_txt(content)
    else:
        segments = parse_srt_or_vtt(content) or parse_timestamped_txt(content)

    if args.dedup:
        segments = dedup_adjacent(segments)

    if not segments:
        sys.exit("未能解析出任何带时间戳的字幕段，请检查文件格式：%s" % args.input)

    os.makedirs(args.outdir, exist_ok=True)
    stem = args.prefix or os.path.splitext(os.path.basename(args.input))[0]
    duration_ms = max(s["end"] for s in segments)

    payload = {
        "source": os.path.basename(args.input),
        "duration_ms": duration_ms,
        "n_segments": len(segments),
        "segments": segments,
    }

    json_path = os.path.join(args.outdir, stem + ".json")
    txt_path = os.path.join(args.outdir, stem + ".txt")

    with open(json_path, "w", encoding="utf-8") as w:
        json.dump(payload, w, ensure_ascii=False, indent=2)
    with open(txt_path, "w", encoding="utf-8") as w:
        for s in segments:
            w.write(s["text"] + "\n")

    if args.raw_md:
        raw_dir = os.path.dirname(os.path.abspath(args.raw_md))
        os.makedirs(raw_dir, exist_ok=True)
        with open(args.raw_md, "w", encoding="utf-8") as w:
            for s in segments:
                spk = "[%s] " % s["speaker"] if s.get("speaker") else ""
                w.write("[%s] %s%s\n" % (fmt_ts(s["start"]), spk, s["text"]))

    print("[ok] %s (%d 段, 时长 %s)" % (json_path, len(segments), fmt_ts(duration_ms)))
    print("[ok] %s" % txt_path)
    if args.raw_md:
        print("[ok] %s" % args.raw_md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
