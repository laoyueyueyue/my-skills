#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""逻辑版厚度与观点承接检查：防止把逻辑版做成摘要或漏掉文字全录版中的观点/经验/观察

v3.2 升级（全观点承接 · 不做对错判断）：
  1. 保留全局字数比 ≥ 40% 与「章节厚度分布检测」（防过薄章与虎头蛇尾）；
  2. 新增「小节观点承接检查（subsection coverage）」：逐一比对文字全录版中每个
     `###` 小节（排除收尾广告归档与附录）在逻辑整理版正文中的二元字符召回率，
     拦截「逻辑版把某些看似次要的观点、看法、经验、观察悄悄丢掉」的情况：
       - < 15%：漏承接（FAIL）
       - 15%–22%：承接偏薄（WARN，须核对该节内所有观点/经验/观察是否均已归位）

用法：
    python scripts/ratio_check.py --text "<文字全录版.md>" --logic "<逻辑整理版.md>"
    python scripts/ratio_check.py --auto            # 扫 整理/*/ 全部
    python scripts/ratio_check.py --auto --root <整理目录>

退出码：0 = 全部达标；1 = 有不达标
"""
import argparse
import glob
import os
import re
import sys

MIN_RATIO = 0.40          # 逻辑版字数 / 文字全录版字数 下限
MIN_CHAP_RATIO = 0.35     # 逻辑版章数 / 文字全录版章数 下限（参考项，不单独判死）
THIN_CHAP_CHARS = 120     # 单章低于此字数记为过薄章
SUB_FAIL_RECALL = 0.15    # 小节观点承接召回率低于此值判漏承接（FAIL）
SUB_WARN_RECALL = 0.22    # 小节观点承接召回率低于此值判偏薄（WARN）


def clean_body_text(s):
    s = re.sub(r'<div class="note".*?</div>', "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"```.*?```", "", s, flags=re.S)
    s = re.sub(r"\s+", "", s)
    return s


def norm_cn_alnum(s):
    return re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)


def bigrams(s):
    if len(s) < 2:
        return set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def count_chars(path):
    """统计正文字数：去掉说明框、HTML 标签、空白、代码块围栏"""
    with open(path, encoding="utf-8") as f:
        return len(clean_body_text(f.read()))


def chapter_stats(path):
    """返回正文各 ## 章的 [(标题, 字数)]，排除导读与附录。"""
    with open(path, encoding="utf-8") as f:
        s = f.read()
    secs = re.split(r"(?=^## )", s, flags=re.M)
    out = []
    for sec in secs:
        lines = sec.splitlines()
        if not lines or not lines[0].startswith("## "):
            continue
        title = lines[0][3:].strip()
        if title.startswith("附录") or title.startswith("导读"):
            continue
        body_len = len(clean_body_text("\n".join(lines[1:])))
        out.append((title, body_len))
    return out


def check_distribution(chaps):
    """检测章节过薄或虎头蛇尾（后半部均值 < 前半部均值 40%）。"""
    warns = []
    if len(chaps) < 3:
        return warns
    thin = [(t, n) for t, n in chaps if n < THIN_CHAP_CHARS]
    if len(thin) >= 3 or (len(thin) >= 2 and len(thin) / len(chaps) >= 0.35):
        warns.append("过薄章过多：%d/%d 章不足 %d 字（%s）" % (
            len(thin), len(chaps), THIN_CHAP_CHARS,
            " / ".join(t[:10] for t, _ in thin[:4])
        ))
    if len(chaps) >= 4:
        mid = len(chaps) // 2
        first_avg = sum(n for _, n in chaps[:mid]) / mid
        second_avg = sum(n for _, n in chaps[mid:]) / (len(chaps) - mid)
        if first_avg >= 200 and second_avg < first_avg * 0.40:
            warns.append("分布失衡：后半部分章均 %d 字，仅为前半部分（%d 字）的 %.0f%%" % (
                int(second_avg), int(first_avg), 100.0 * second_avg / first_avg
            ))
    return warns


def check_subsection_coverage(text_md, logic_md):
    """逐节核对文字全录版的每个 ### 小节是否被逻辑整理版正文承接。"""
    with open(text_md, encoding="utf-8") as f:
        t_raw = f.read()
    with open(logic_md, encoding="utf-8") as f:
        l_raw = f.read()

    t_main = re.split(r"\n#+\s*附录", t_raw)[0]
    l_main = re.split(r"\n#+\s*附录", l_raw)[0]
    l_bg = bigrams(norm_cn_alnum(clean_body_text(l_main)))

    # 跟踪当前所属 ## 大章，跳过纯文末广告归档章
    total_subs = 0
    missed = []   # recall < SUB_FAIL_RECALL
    thin = []     # SUB_FAIL_RECALL <= recall < SUB_WARN_RECALL

    cur_h2 = ""
    parts = re.split(r"(?=^#{2,3} )", t_main, flags=re.M)
    for part in parts:
        lines = part.splitlines()
        if not lines:
            continue
        head = lines[0].strip()
        if head.startswith("## "):
            cur_h2 = head[3:].strip()
            continue
        if not head.startswith("### "):
            continue
        title = head[4:].strip()
        if any(k in cur_h2 for k in ("广告词", "收尾归档", "下单口令")) or any(k in title for k in ("广告词", "下单口令")):
            continue
        body = norm_cn_alnum(clean_body_text("\n".join(lines[1:])))
        if len(body) < 30:
            continue
        total_subs += 1
        bg = bigrams(body)
        recall = len(bg & l_bg) / max(1, len(bg))
        if recall < SUB_FAIL_RECALL:
            missed.append((title, recall, len(body)))
        elif recall < SUB_WARN_RECALL:
            thin.append((title, recall, len(body)))

    return total_subs, missed, thin


def check(text_md, logic_md, quiet=False):
    if not (os.path.exists(text_md) and os.path.exists(logic_md)):
        print("  [skip] 文件缺失：%s" % os.path.basename(text_md))
        return None

    tw = count_chars(text_md)
    lw = count_chars(logic_md)
    tchaps = chapter_stats(text_md)
    lchaps = chapter_stats(logic_md)
    tc, lc = len(tchaps), len(lchaps)
    ratio = lw / tw if tw else 0
    crate = lc / tc if tc else 0
    dist_warns = check_distribution(lchaps)
    total_subs, sub_missed, sub_thin = check_subsection_coverage(text_md, logic_md)

    ok = (ratio >= MIN_RATIO) and (len(sub_missed) == 0)
    flag = "OK  " if ok else "FAIL"
    if not quiet or not ok or dist_warns or sub_thin:
        print("  [%s] %s" % (flag, os.path.basename(os.path.dirname(logic_md))[:26]))
        print("        文字版 %d 字 / %d 章" % (tw, tc))
        print("        逻辑版 %d 字 / %d 章" % (lw, lc))
        print("        字数比 %.0f%%（下限 %.0f%%）%s" % (
            ratio * 100, MIN_RATIO * 100,
            "" if ratio >= MIN_RATIO else "  ← 逻辑版被压成摘要了"))
        print("        小节承接：共 %d 节 | 漏承接(<15%%) %d 节 | 偏薄(15–22%%) %d 节" % (
            total_subs, len(sub_missed), len(sub_thin)))
        for t, r, n in sub_missed:
            print("        漏承接小节：%.0f%% (%d字) %s" % (r * 100, n, t))
        for t, r, n in sub_thin:
            print("        偏薄承接小节：%.0f%% (%d字) %s" % (r * 100, n, t))
        if crate < MIN_CHAP_RATIO and tc > 0:
            print("        章数比 %.0f%%（参考下限 %.0f%%）← 章数也偏少" % (
                crate * 100, MIN_CHAP_RATIO * 100))
        for w in dist_warns:
            print("        分布警告：%s" % w)
    return ok


def find_pair(d):
    """在一个整理目录里找文字全录版（兼容旧版文字筛选版）/ 逻辑整理版的 md"""
    t = []
    for pat in ("*文字全录版*.md", "*全文整理版*.md", "*文字筛选版*.md"):
        t = glob.glob(os.path.join(d, pat))
        if t:
            break
    l = glob.glob(os.path.join(d, "*逻辑整理版*.md"))
    return (t[0] if t else None), (l[0] if l else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", help="文字全录版 .md（兼容旧版文字筛选版）")
    ap.add_argument("--logic", help="逻辑整理版 .md")
    ap.add_argument("--auto", action="store_true", help="扫 整理/*/ 全部")
    ap.add_argument("--root", default=None, help="整理目录根（默认自动找）")
    args = ap.parse_args()

    print("=" * 64)
    print("逻辑版厚度与小节观点承接检查（字数比 ≥%.0f%% + 逐节承接检测）" % (MIN_RATIO * 100))
    print("=" * 64)

    if args.text and args.logic:
        r = check(args.text, args.logic)
        return 0 if r is not False else 1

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

    dirs = sorted(d for d in glob.glob(os.path.join(root, "*")) if os.path.isdir(d))
    results = []
    for d in dirs:
        t, l = find_pair(d)
        if t and l:
            r = check(t, l, quiet=True)
            if r is not None:
                results.append((os.path.basename(d), r))

    print()
    bad = [n for n, r in results if not r]
    print("共 %d 期，达标 %d 期，不达标 %d 期" % (len(results), len(results) - len(bad), len(bad)))
    if bad:
        print("\n不达标的：")
        for n in bad:
            print("  -", n)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
