#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""校验 md -> pdf 的完整性：逐句比对文本层，检查漏字、截断、分页与页码。

v2 升级：
  1. 拼接跨页文本层前自动剥离页脚（页码 N/M 与重复页脚前缀），大幅减少跨页切断假阳性；
  2. 对未命中句子二次探测「后半句是否存在」，区分正常跨页与「疑似真漏字/页脚截尾」；
  3. 发现页码缺失或疑似真漏字时返回退出码 1，可被脚本直接拦截。
"""
import argparse
import re
import sys

from pypdf import PdfReader


def norm(s):
    s = re.sub(r"<span class=\"ts\">.*?</span>", "", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"^\s*[-*+]\s+", "", s)
    s = re.sub(r"[#*`>|_{}\[\]()]", "", s)
    s = re.sub(r"[\ufe0e\ufe0f\u200b-\u200d\ufeff]", "", s)
    return re.sub(r"\s+", "", s)


def sentences(md_text):
    md_text = re.sub(r"<div class=\"note\"[^>]*>.*?</div>", "", md_text, flags=re.S)
    md_text = re.sub(r"<span class=\"chapmeta\">.*?</span>", "", md_text, flags=re.S)
    out = []
    for line in md_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("|") or line.startswith("```"):
            continue
        line = norm(line)
        line = re.sub(r"\[[^\]]*\]", "", line)
        parts = [p for p in re.split(r"[。！？；]", line) if len(p) >= 8]
        if not parts and len(line) >= 8:
            parts = [line]
        out.extend(parts)
    return out


def strip_page_footer(page_text, page_no, total_pages, footer_prefix=""):
    """剥离页尾页码（如 12/28）及重复页脚前缀，避免把跨页句子拦腰截断。"""
    t = page_text
    if footer_prefix:
        fp = re.sub(r"\s+", "", footer_prefix)
        if fp:
            t = t.replace(fp, "")
    pg_token = "%d/%d" % (page_no, total_pages)
    if t.endswith(pg_token):
        t = t[:-len(pg_token)]
    else:
        # 兼容页脚被放在提取文本末尾前若干字符
        idx = t.rfind(pg_token)
        if idx != -1 and len(t) - idx <= 60:
            t = t[:idx] + t[idx + len(pg_token):]
    return t


def detect_common_footer(pages):
    """如果超过半数页面尾部共享一段较长页脚文字（位于 N/M 之前），自动识别。"""
    if len(pages) < 4:
        return ""
    total = len(pages)
    tails = []
    for i, t in enumerate(pages, 1):
        tok = "%d/%d" % (i, total)
        idx = t.rfind(tok)
        if idx > 10:
            tails.append(t[max(0, idx - 120):idx])
    if len(tails) < total // 2:
        return ""
    # 从末尾找公共后缀
    rev = [x[::-1] for x in tails]
    prefix = ""
    for chs in zip(*rev):
        if len(set(chs)) == 1:
            prefix += chs[0]
        else:
            break
    common = prefix[::-1]
    return common if len(common) >= 6 else ""


def main():
    ap = argparse.ArgumentParser(description="校验 Markdown 与生成 PDF 的文本层完整性")
    ap.add_argument("md")
    ap.add_argument("pdf")
    ap.add_argument("--footer", default="", help="可选：显式指定页脚左文本以便精准剥离")
    args = ap.parse_args()

    with open(args.md, encoding="utf-8") as f:
        md = f.read()
    reader = PdfReader(args.pdf)
    raw_pages = []
    for p in reader.pages:
        try:
            txt = re.sub(r"[\ufe0e\ufe0f\u200b-\u200d\ufeff]", "", p.extract_text() or "")
            raw_pages.append(re.sub(r"\s+", "", txt))
        except Exception:
            raw_pages.append("")

    total = len(raw_pages)
    footer_prefix = args.footer or detect_common_footer(raw_pages)
    cleaned_pages = [
        strip_page_footer(t, i, total, footer_prefix)
        for i, t in enumerate(raw_pages, 1)
    ]
    full = "".join(cleaned_pages)

    sents = sentences(md)
    miss = [s for s in sents if s not in full]

    # 二次判定：检查前半句与后半句是否都在，用于识别真漏字/页脚截尾（坑 19）
    real_miss = []
    cross_miss = []
    for s in miss:
        mid = len(s) // 2
        head_ok = s[:max(6, mid)] in full
        tail_ok = s[min(len(s) - 6, mid):] in full
        if head_ok and tail_ok:
            cross_miss.append(s)
        else:
            real_miss.append(s)

    print("页数: %d" % total)
    print("句子总数: %d / 未在 PDF 中命中: %d（疑似跨页: %d / 疑似真漏字: %d）"
          % (len(sents), len(miss), len(cross_miss), len(real_miss)))
    if real_miss:
        print("--- 疑似真漏字 / 截尾（前 20 条，必须核查）---")
        for s in real_miss[:20]:
            print("  [!" + str(len(s)) + "] " + s[:90])
    if cross_miss:
        print("--- 疑似跨页切断（前 20 条）---")
        for s in cross_miss[:20]:
            print("  [" + str(len(s)) + "] " + s[:90])

    # 页码检查：页脚形如 "12/28"（通常封面页可能无页码，从第 2 页起严格查）
    bad = []
    for i, t in enumerate(raw_pages, 1):
        if ("%d/%d" % (i, total)) not in t:
            bad.append(i)
    print("页码缺失/异常页: %s" % (bad if bad else "无"))

    lens = [len(t) for t in raw_pages]
    print("每页字数: %s" % lens)
    thin = [(i + 1, n) for i, n in enumerate(lens) if n < 120]
    print("内容过少的页: %s" % (thin if thin else "无"))
    if raw_pages:
        print("首 120 字: %s" % raw_pages[0][:120])
        print("末 160 字: %s" % raw_pages[-1][-160:])

    # 页码异常（排除单页极端情况）或存在疑似真漏字时返回非 0
    return 1 if (real_miss or bad) else 0


if __name__ == "__main__":
    sys.exit(main())
