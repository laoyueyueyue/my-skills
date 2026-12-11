#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""chunk_raw.py — 将长转写 JSON 按时间窗口与字数上限智能切块，防漏段、防估时间戳。

为什么需要它
------------
面对 3–8 万字的长采访/直播原稿，一次性通读并边写边取时间戳容易触发注意力衰减
（跳过片段或按比例估算时间）。本脚本将单场或多片原稿按 15 分钟 / 4,000 字切为
可逐块消化的小文件，并尽量贴近自然停顿或句末标点切分，同时生成进度索引与统一原稿。

用法
----
  # 单片 JSON
  python scripts/chunk_raw.py --json "转写原文/interview.json" --outdir "chunks"

  # 多分片按顺序拼接时间轴并切块，同时产出统一原稿 MD
  python scripts/chunk_raw.py \
      --seg "P1|转写原文/p1.json" \
      --seg "P2|转写原文/p2.json" \
      --outdir "chunks" \
      --merged-raw "2026-12-08 原稿-带时间戳.md"
"""
import argparse
import json
import os
import re
import sys

SENT_END_RE = re.compile(r"[。！？.!?…]$")


def fmt_ts(ms):
    sec = max(0, int(ms // 1000))
    return "%02d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def load_parts(json_paths, seg_specs):
    """加载单/多 JSON 并计算累计时间偏移。"""
    parts = []
    for p in json_paths:
        parts.append((os.path.splitext(os.path.basename(p))[0], p))
    for spec in seg_specs:
        if "|" not in spec:
            sys.exit("--seg 格式需为 分片名|json路径，收到：%s" % spec)
        name, p = spec.split("|", 1)
        parts.append((name.strip(), p.strip()))

    if not parts:
        sys.exit("请至少提供一个 --json 或 --seg")

    all_segs = []
    offset_ms = 0
    idx = 0
    for part_name, path in parts:
        if not os.path.exists(path):
            sys.exit("找不到 JSON 文件：%s" % path)
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        segs = d.get("segments") or d.get("utterances") or []
        dur = d.get("duration_ms")
        if dur is None:
            dur = max((s.get("end", 0) for s in segs), default=0)
        for s in segs:
            txt = s.get("text", "")
            if not isinstance(txt, str):
                txt = "".join(txt or [])
            txt = txt.strip()
            if not txt:
                continue
            idx += 1
            all_segs.append({
                "idx": idx,
                "part": part_name,
                "start": offset_ms + int(s.get("start", 0)),
                "end": offset_ms + int(s.get("end", s.get("start", 0))),
                "local_start": int(s.get("start", 0)),
                "speaker": (s.get("speaker") or "").strip(),
                "text": txt,
            })
        offset_ms += int(dur)
    return all_segs, offset_ms


def split_chunks(segs, target_ms, max_chars, min_chars, pause_ms):
    """按时长或字数切块，在达到阈值后优先等待自然停顿或句末边界。"""
    if not segs:
        return []
    chunks = []
    cur = []
    cur_chars = 0
    start_ms = segs[0]["start"]

    for i, s in enumerate(segs):
        cur.append(s)
        cur_chars += len(s["text"])
        elapsed = s["end"] - start_ms
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        if nxt is None:
            break

        hard_cap = int(max_chars * 1.25)
        reached_soft = (elapsed >= target_ms or cur_chars >= max_chars) and cur_chars >= min_chars
        reached_hard = cur_chars >= hard_cap or elapsed >= int(target_ms * 1.35)

        if not reached_soft and not reached_hard:
            continue

        gap = nxt["start"] - s["end"]
        part_changed = nxt["part"] != s["part"]
        spk_changed = bool(nxt["speaker"] and s["speaker"] and nxt["speaker"] != s["speaker"])
        natural_break = (
            gap >= pause_ms
            or part_changed
            or spk_changed
            or bool(SENT_END_RE.search(s["text"]))
        )
        if natural_break or reached_hard:
            chunks.append(cur)
            cur = []
            cur_chars = 0
            start_ms = nxt["start"]

    if cur:
        # 若最后一块过短（< min_chars 的一半）且前一块未超硬上限，并入前一块
        last_chars = sum(len(x["text"]) for x in cur)
        if chunks and last_chars < max(300, min_chars // 2):
            prev_chars = sum(len(x["text"]) for x in chunks[-1])
            if prev_chars + last_chars <= int(max_chars * 1.35):
                chunks[-1].extend(cur)
                cur = []
        if cur:
            chunks.append(cur)
    return chunks


def write_outputs(chunks, all_segs, total_ms, outdir, merged_raw):
    os.makedirs(outdir, exist_ok=True)
    total_chunks = len(chunks)
    manifest = {
        "total_segments": len(all_segs),
        "total_chars": sum(len(s["text"]) for s in all_segs),
        "total_duration": fmt_ts(total_ms),
        "n_chunks": total_chunks,
        "chunks": [],
    }

    readme_lines = [
        "# 原稿切块索引（共 %d 块 / %d 段 / 总时长 %s）\n"
        % (total_chunks, len(all_segs), fmt_ts(total_ms)),
        "> 整理规范（全观点零筛选）：按块顺序逐块、逐行无损清稿并归入章节；只做断句、标点、修 ASR 错字与结构归纳，不做任何内容筛选或跳句；每块写完立刻核对时间戳。\n",
        "| 块 | 文件 | 时间范围 | 段号范围 | 字数 | 状态 |",
        "|---|---|---|---|---|---|",
    ]

    for ci, ch in enumerate(chunks, 1):
        fname = "chunk_%02d.md" % ci
        fpath = os.path.join(outdir, fname)
        t0, t1 = fmt_ts(ch[0]["start"]), fmt_ts(ch[-1]["end"])
        s0, s1 = ch[0]["idx"], ch[-1]["idx"]
        nchars = sum(len(x["text"]) for x in ch)
        parts = list(dict.fromkeys(x["part"] for x in ch))

        with open(fpath, "w", encoding="utf-8") as w:
            w.write(
                "# Chunk %02d / %02d（%s – %s｜segments #%d – #%d｜%d 字）\n\n"
                % (ci, total_chunks, t0, t1, s0, s1, nchars)
            )
            w.write(
                "> 来源分片：%s。逐段通读，`<span class=\"ts\">[HH:MM:SS]</span>` "
                "直接取自下方行首时间。\n\n" % " / ".join(parts)
            )
            prev_part = None
            for x in ch:
                if len(parts) > 1 and x["part"] != prev_part:
                    w.write("\n<!-- 分片：%s -->\n\n" % x["part"])
                    prev_part = x["part"]
                spk = "[%s] " % x["speaker"] if x["speaker"] else ""
                w.write("- [%s] (#%04d) %s%s\n" % (fmt_ts(x["start"]), x["idx"], spk, x["text"]))

        manifest["chunks"].append({
            "index": ci,
            "file": fname,
            "start": t0,
            "end": t1,
            "seg_start": s0,
            "seg_end": s1,
            "segments": len(ch),
            "chars": nchars,
            "parts": parts,
        })
        readme_lines.append(
            "| %02d | [%s](./%s) | %s – %s | #%d–#%d | %d | [ ] |"
            % (ci, fname, fname, t0, t1, s0, s1, nchars)
        )

    with open(os.path.join(outdir, "manifest.json"), "w", encoding="utf-8") as w:
        json.dump(manifest, w, ensure_ascii=False, indent=2)
    with open(os.path.join(outdir, "README.md"), "w", encoding="utf-8") as w:
        w.write("\n".join(readme_lines) + "\n")

    if merged_raw:
        raw_dir = os.path.dirname(os.path.abspath(merged_raw))
        os.makedirs(raw_dir, exist_ok=True)
        with open(merged_raw, "w", encoding="utf-8") as w:
            for x in all_segs:
                spk = "[%s] " % x["speaker"] if x["speaker"] else ""
                w.write("[%s] %s%s\n" % (fmt_ts(x["start"]), spk, x["text"]))
        print("[ok] 统一原稿：%s (%d 段)" % (merged_raw, len(all_segs)))

    print("[ok] 已切分 %d 块 -> %s/（共 %d 段, %d 字, %s）" % (
        total_chunks, outdir, len(all_segs), manifest["total_chars"], fmt_ts(total_ms)
    ))


def main():
    ap = argparse.ArgumentParser(description="将长转写 JSON 切块为可控工作块")
    ap.add_argument("--json", action="append", default=[], help="转写 JSON 路径，可多次指定")
    ap.add_argument("--seg", action="append", default=[], help="分片名|json路径，可多次指定")
    ap.add_argument("--outdir", default="chunks", help="输出切块目录（默认 chunks）")
    ap.add_argument("--minutes", type=float, default=15.0, help="每块目标时长（分钟，默认 15）")
    ap.add_argument("--max-chars", type=int, default=4000, help="每块软上限字数（默认 4000）")
    ap.add_argument("--min-chars", type=int, default=1200, help="切块最小字数阈值（默认 1200）")
    ap.add_argument("--pause-ms", type=int, default=1200, help="自然停顿间隔毫秒（默认 1200）")
    ap.add_argument("--merged-raw", default=None, help="可选：输出对齐时间轴的 原稿-带时间戳.md")
    args = ap.parse_args()

    all_segs, total_ms = load_parts(args.json, args.seg)
    if not all_segs:
        sys.exit("输入 JSON 中没有有效文本段")

    chunks = split_chunks(
        all_segs,
        target_ms=int(args.minutes * 60_000),
        max_chars=args.max_chars,
        min_chars=args.min_chars,
        pause_ms=args.pause_ms,
    )
    write_outputs(chunks, all_segs, total_ms, args.outdir, args.merged_raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
