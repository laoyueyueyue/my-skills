# -*- coding: utf-8 -*-
"""逻辑版引用密度检查：防止把逻辑版写成「摘录」

背景（2026-11-28）：
    用户问「27、28 的逻辑版有特别多原文引用，是整理的问题还是直播结构的问题」。
    实测：基准范本引用占 8%、每章 1.5 处；
         11-27 占 36%、每章 8.9 处；11-28 占 62%、每章 19.1 处。
    结论是整理的问题——逻辑版的功能是「转述 + 重组」，不是「摘录」。

阈值：
    引用字数 / 总字数  ≤ 20%
    每章引用块数        ≤ 3

用法：
    python quote_check.py --md "<逻辑版.md>"
    python quote_check.py --md "<逻辑版.md>" --show 10
    python quote_check.py --auto --root <整理目录>

退出码：0 = 达标；1 = 超标
"""
import argparse
import glob
import os
import re
import sys

MAX_RATIO = 0.20
MAX_PER_CHAP = 3


def analyze(path, show=0):
    with open(path, encoding="utf-8") as f:
        s = f.read()

    total = len(re.sub(r"\s", "", s))
    if not total:
        return None

    # 引用块：以 > 开头的连续行
    quote_lines = re.findall(r"^>\s*(.*)$", s, re.M)
    qchars = sum(len(re.sub(r"\s", "", q)) for q in quote_lines)
    ratio = qchars / total

    # 按 ## 切章（排除附录），统计每章引用
    sections = re.split(r"(?=^## )", s, flags=re.M)
    per_chap = []
    for sec in sections:
        head = sec.split("\n")[0].strip()
        if not head.startswith("## ") or "附录" in head:
            continue
        n = len(re.findall(r"^>", sec, re.M))
        per_chap.append((head[3:], n, len(re.sub(r"\s", "", sec))))

    over = [(t, n) for t, n, _ in per_chap if n > MAX_PER_CHAP]
    return {
        "path": path,
        "total": total,
        "quotes": len(quote_lines),
        "qchars": qchars,
        "ratio": ratio,
        "per_chap": per_chap,
        "over": over,
        "ok": ratio <= MAX_RATIO and not over,
    }


def print_result(r, show=0):
    name = os.path.basename(os.path.dirname(r["path"]))
    flag = "OK  " if r["ok"] else "FAIL"
    print("  [%s] %s" % (flag, name[:26]))
    print("        总字 %d / 引用 %d 块 %d 字" % (r["total"], r["quotes"], r["qchars"]))
    print("        引用占比 %.0f%%（上限 %.0f%%）%s" % (
        r["ratio"] * 100, MAX_RATIO * 100,
        "" if r["ratio"] <= MAX_RATIO else "  ← 引用太多，要改成转述"))
    if r["over"]:
        print("        引用超标的章（上限 %d 处）：" % MAX_PER_CHAP)
        for t, n in r["over"][:show or 20]:
            print("          %-40s %2d 处" % (t[:38], n))
    print("        每章引用：" + " / ".join("%s:%d" % (t[:8], n) for t, n, _ in r["per_chap"][:12]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", help="逻辑整理版 .md")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--root", default=None)
    ap.add_argument("--show", type=int, default=0)
    args = ap.parse_args()

    print("=" * 60)
    print("逻辑版引用密度检查（占比 ≤ %.0f%%，每章 ≤ %d 处）" % (MAX_RATIO * 100, MAX_PER_CHAP))
    print("=" * 60)

    if args.md:
        r = analyze(args.md, args.show)
        if not r:
            print("文件为空")
            return 2
        print_result(r, args.show)
        return 0 if r["ok"] else 1

    if not args.auto:
        ap.print_help()
        return 2

    root = args.root
    if not root:
        here = os.path.dirname(os.path.abspath(__file__))
        for up in range(6):
            cand = os.path.normpath(os.path.join(here, *([".."] * up), "整理"))
            if os.path.isdir(cand):
                root = cand
                break
    if not root or not os.path.isdir(root):
        print("找不到整理目录，请用 --root 指定")
        return 2

    results = []
    for d in sorted(os.path.isdir(x) and x for x in glob.glob(os.path.join(root, "*"))):
        if not d:
            continue
        fs = glob.glob(os.path.join(d, "*逻辑整理版*.md"))
        if fs:
            r = analyze(fs[0], args.show)
            if r:
                results.append(r)

    for r in results:
        print_result(r, args.show)

    bad = [r for r in results if not r["ok"]]
    print("\n共 %d 期，达标 %d，超标 %d" % (len(results), len(results) - len(bad), len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
