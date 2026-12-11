#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ts_check.py — 核对正文时间戳是否与转写原稿一致（支持说话人前缀剥离 + 模糊回退匹配）

为什么需要它
------------
防止写稿时按整场比例「估」时间戳。
v2 升级：
  1. 自动剥离访谈体/多人连麦的说话人加粗前缀（如 `**主持人**：`），避免指纹污染；
  2. 两级匹配：先做前 10 字精确子串匹配，未命中时回退到前 28 字滑窗 + 二元字符相似度，
     减少因合理清理口癖（嗯/啊/就是说）造成的假阳性，同时依然拦截 >5 分钟的真偏差。

用法
----
    python scripts/ts_check.py --md "整理/xxx/xxx（文字全录版）.md" \
                               --raw "整理/xxx/xxx 原稿-带时间戳.md"

判读
----
- 偏差 ≤ 60 秒：正常（说话停顿）
- 偏差 1–5 分钟：可能是引了后文句子，可接受但需核
- 偏差 > 5 分钟：**错标，必须修**
- 「未找到」：正文大幅改写，需人工核
"""
import argparse
import re
import sys

SPEAKER_PREFIX_RE = re.compile(r'^\s*\*\*[^*\n]{1,18}\*\*\s*[：:]\s*')


def load_raw(path):
    """兼容三种原稿行格式：[00:12:34-00:12:40] #123 句子 / [00:12:34] 句子 / **[00:12:34]** 句子"""
    items = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            m = re.match(
                r'\**\s*\[(\d{2}):(\d{2}):(\d{2})(?:-[\d:]+)?\]\**\s*(?:#\d+\s*)?(.*)',
                line.strip()
            )
            if m:
                t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
                rest = re.sub(r'^\[[^\]]{1,18}\]\s*', '', m.group(4))
                items.append((t, re.sub(r'[^\u4e00-\u9fa5A-Za-z0-9]', '', rest)))
    return items


def bigrams(s):
    if len(s) < 2:
        return set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def fuzzy_find(probe, t, raw):
    """两级模糊回退：6 字子串命中 或 二元字符覆盖率 ≥ 0.48。"""
    if len(probe) < 8:
        return None
    sub6 = [probe[i:i + 6] for i in range(0, min(len(probe) - 5, 20), 2)]
    p_bg = bigrams(probe[:24])
    if not p_bg:
        return None

    scored = []
    for rt, txt in raw:
        if len(txt) < 6:
            continue
        gram_hits = sum(1 for g in sub6 if g in txt)
        if gram_hits >= 1:
            t_bg = bigrams(txt)
            cov = len(p_bg & t_bg) / max(1, len(p_bg))
            if gram_hits >= 2 or cov >= 0.42:
                scored.append((cov + 0.1 * gram_hits, abs(rt - t), rt))
                continue
        if len(txt) >= 8:
            t_bg = bigrams(txt)
            cov = len(p_bg & t_bg) / max(1, len(p_bg))
            if cov >= 0.50:
                scored.append((cov, abs(rt - t), rt))

    if not scored:
        return None
    max_score = max(x[0] for x in scored)
    top = [x for x in scored if x[0] >= max_score - 0.08]
    best = min(top, key=lambda x: x[1])
    return best[2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--md', required=True)
    ap.add_argument('--raw', required=True)
    ap.add_argument('--tol', type=int, default=300, help='容忍偏差秒数，超出即报')
    ap.add_argument('--no-fuzzy', action='store_true', help='关闭模糊回退，仅做严格前 10 字匹配')
    a = ap.parse_args()

    raw = load_raw(a.raw)
    if not raw:
        sys.exit('原稿解析失败，检查格式')
    with open(a.md, encoding='utf-8') as f:
        body = f.read()

    hits = []
    exact_n = 0
    fuzzy_n = 0
    for m in re.finditer(r'<span class="ts">\[(\d{2}):(\d{2}):(\d{2})\]</span>', body):
        t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        tail = body[m.end():m.end() + 300]
        tail = tail.split('\n', 1)[0]
        tail = re.sub(r'<[^>]+>', '', tail)
        tail = SPEAKER_PREFIX_RE.sub('', tail)
        cn = re.findall(r'[\u4e00-\u9fa5]', tail)
        if len(cn) < 8:
            continue
        fp = ''.join(cn[:10])
        cands = [rt for rt, txt in raw if fp in txt or fp[:8] in txt]
        if cands:
            exact_n += 1
            best = cands[0] if len(cands) == 1 else min(cands, key=lambda x: abs(x - t))
            hits.append((t, best - t, fp, 'exact'))
        elif not a.no_fuzzy:
            probe = ''.join(cn[:28])
            f_rt = fuzzy_find(probe, t, raw)
            if f_rt is not None:
                fuzzy_n += 1
                hits.append((t, f_rt - t, fp, 'fuzzy'))
            else:
                hits.append((t, None, fp, 'miss'))
        else:
            hits.append((t, None, fp, 'miss'))

    bad = [h for h in hits if h[1] is not None and abs(h[1]) > a.tol]
    miss = [h for h in hits if h[1] is None]
    print('共 %d 个时间戳 | 偏差 >%d 秒：%d 个 | 未找到：%d 个（精确 %d / 模糊 %d）'
          % (len(hits), a.tol, len(bad), len(miss), exact_n, fuzzy_n))
    if bad:
        print('\n--- 偏差过大（需修）---')
        for t, d, fp, mode in bad:
            print('  正文 %02d:%02d:%02d  实际 %s  偏差 %+d 分  [%s] %s'
                  % (t // 3600, t % 3600 // 60, t % 60,
                     '%02d:%02d:%02d' % ((t + d) // 3600, (t + d) % 3600 // 60, (t + d) % 60),
                     d // 60, mode, fp))
    if miss:
        print('\n--- 未在原稿找到（正文可能改写过）---')
        for t, d, fp, _ in miss[:12]:
            print('  正文 %02d:%02d:%02d  %s' % (t // 3600, t % 3600 // 60, t % 60, fp))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
