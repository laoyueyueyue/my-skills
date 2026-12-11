#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""coverage_check.py — 全量无损覆盖率与字数保留率检查（v3.1 全观点零筛选版）

设计原则（第一准则：全观点零筛选）
----------------------------------
旧版靠 30 余个关键词白名单抽样，导致未踩中关键词的观点、隐喻、人生感悟、短句观察
全部漏检。v3.1 改为默认「全量有效句扫描（--mode full）」：
  1. 扫描原稿中所有 >= 6 字的发言句，仅剔除极窄「纯机械噪音」（孤立嗯/啊/能听到吗等）；
     凡包含任何看法、情绪、事实、比喻、暗指、经历、具体网友提问的句子，一律纳入必查池！
  2. 两级容错比对：6 字滑窗精确命中 + 段落二元字符召回率 >= 0.50，
     避免正常修 ASR 错字/加标点产生假阳性，同时精准揪出真正被漏掉的句子。
  3. 同步输出「纯字数保留率（正文纯字数 / 原稿纯字数）」与「每 30 分钟分时段未覆盖分布」，
     彻底堵死缩写偷懒与局部漏段。

用法
----
    # 默认全量无损模式（推荐，precheck 默认调用）
    python scripts/coverage_check.py --src 转写原文/interview.json --md "整理/...（文字全录版）.md"

    # 导出全部未覆盖条目以便逐条补回
    python scripts/coverage_check.py --src 转写原文/*.json --md "xxx.md" --dump _coverage_miss.txt

    # 兼容旧版关键词信号模式（仅排错对比用，不作为交付门禁）
    python scripts/coverage_check.py --mode signals --profile finance-live --src a.json --md "xxx.md"

退出码
------
0 = 全部有效句已覆盖
1 = 存在未覆盖条目，须逐条核对（凡含观点/事实/隐喻/感受必须补回正文）
"""
import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILES_DIR = os.path.normpath(os.path.join(HERE, '..', 'profiles'))

DEFAULT_PURE_NOISE = [
    '嗯', '啊', '呃', '哦', '哎', '哎呀', '嘿', '嘿嘿', '哈', '哈哈', '哈哈哈',
    '谢谢', '感谢', '辛苦', '辛苦了', '老师好', '大家好', '晚上好', '中午好', '早上好', '下午好',
    '能听见吗', '能听到吗', '听得到吗', '听得清吗', '卡了吗', '信号不好', '稍等一下', '喝口水',
    '点赞', '关注', '报个到', '打卡', '来了', '收到', '明白', '好的', '是的', '可以',
    '再见', '拜拜', '加油', '666', '欢迎来到', '下期再见',
]

DEFAULT_PROFILE = {
    'name': 'general-interview',
    'min_line_chars': 6,
    'pure_noise_tokens': DEFAULT_PURE_NOISE,
    'strong_signals': [
        '必须', '应该', '关键', '核心', '本质', '逻辑', '判断', '结论', '前提', '条件',
        '原因', '因为', '所以', '区别', '规律', '原则', '经验', '教训', '风险', '趋势',
        '为什么', '怎么看', '怎么办', '最重要', '其实', '实际上', '说白了', '归根结底',
        '不认同', '反对', '同意', '决定', '转折', '代价', '底线', '方法论',
    ],
    'weak_signals': [
        '我觉得', '我认为', '我个人', '当时', '后来', '比如', '例如', '举例',
        '数据', '比例', '价格', '成本', '收入', '利润', '增长', '下降', '变化',
    ],
    'soft_signals': [],
    'interact_signals': [],
}

TS_PREFIX_RE = re.compile(r'^\**\s*\[(\d{2}):(\d{2}):(\d{2})(?:-[\d:]+)?\]\**\s*(?:#\d+\s*)?(.*)$')


def load_profile(profile_arg):
    if not profile_arg:
        profile_arg = 'general-interview'
    if os.path.isfile(profile_arg):
        path = profile_arg
    else:
        name = profile_arg if profile_arg.endswith('.json') else profile_arg + '.json'
        path = os.path.join(PROFILES_DIR, name)
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        merged = dict(DEFAULT_PROFILE)
        merged.update(data)
        return merged
    return dict(DEFAULT_PROFILE)


def norm(s):
    """只留中日韩汉字、字母、数字，去掉标点让滑窗与二元匹配更稳。"""
    return re.sub(r'[^\u4e00-\u9fa5A-Za-z0-9]', '', s)


def clean_md_body(md_text):
    """剥离说明框、HTML 标签与附录，仅保留正文（含文末广告归档章）。"""
    s = re.sub(r'<div class="note".*?</div>', '', md_text, flags=re.S)
    s = re.sub(r'<span class="chapmeta">[^<]*</span>', '', s)
    s = re.sub(r'<[^>]+>', '', s)
    s = re.split(r'\n#+\s*附录', s)[0]
    return s


def fmt_ts(ms):
    sec = max(0, int(ms // 1000))
    return '%02d:%02d:%02d' % (sec // 3600, sec % 3600 // 60, sec % 60)


def load_items(paths):
    """返回 [(start_ms_or_None, text_line)]，多 JSON 自动累加时间偏移。"""
    items = []
    offset_ms = 0
    for path in paths:
        if path.endswith('.json'):
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            segs = d.get('segments') or d.get('utterances') or []
            dur = d.get('duration_ms')
            if dur is None:
                dur = max((int(s.get('end', 0)) for s in segs), default=0)
            for s in segs:
                t = s.get('text')
                txt = (t if isinstance(t, str) else ''.join(t or [])).strip()
                if txt:
                    st = offset_ms + int(s.get('start', 0))
                    items.append((st, txt))
            offset_ms += int(dur)
        else:
            with open(path, encoding='utf-8', errors='replace') as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line:
                        continue
                    m = TS_PREFIX_RE.match(line)
                    if m:
                        st = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) * 1000
                        txt = re.sub(r'^\[[^\]]+\]\s*', '', m.group(4)).strip()
                        if txt:
                            items.append((st, txt))
                    else:
                        items.append((None, line))
    return items


def build_pure_noise_re(tokens):
    uniq = sorted({norm(t) for t in tokens if norm(t)}, key=len, reverse=True)
    if not uniq:
        return None
    return re.compile('^(?:' + '|'.join(re.escape(t) for t in uniq) + ')+$')


def candidates_full(items, profile, min_chars_override=None):
    """全量模式：保留所有 >= min_chars 的有效发言句，仅剔除极窄纯机械噪音。"""
    min_chars = profile.get('min_line_chars', 6) if min_chars_override is None else min_chars_override
    if min_chars > 8 and min_chars_override is None:
        min_chars = 6
    noise_re = build_pure_noise_re(profile.get('pure_noise_tokens') or DEFAULT_PURE_NOISE)

    keep, skipped_short, skipped_noise = [], 0, 0
    for ts_ms, line in items:
        s = norm(line)
        if len(s) < min_chars:
            skipped_short += 1
            continue
        if noise_re and noise_re.match(s):
            skipped_noise += 1
            continue
        keep.append((ts_ms, line))
    return keep, skipped_short, skipped_noise


def candidates_signals(items, profile, min_chars_override=None):
    """兼容旧版关键词信号模式（仅作辅助对比）。"""
    min_chars = profile.get('min_line_chars', 8) if min_chars_override is None else min_chars_override
    strong = profile.get('strong_signals', [])
    weak = profile.get('weak_signals', [])
    soft = profile.get('soft_signals', [])
    interact = profile.get('interact_signals', [])
    is_interview = profile.get('name') == 'general-interview'

    keep, skipped_interact, skipped_soft = [], 0, 0
    for ts_ms, line in items:
        if len(norm(line)) < min_chars:
            continue
        if any(k in line for k in interact):
            skipped_interact += 1
            continue
        has_digit = bool(re.search(r'\d', line))
        if any(k in line for k in soft) and not has_digit:
            skipped_soft += 1
            continue
        has_question = ('？' in line or '?' in line) if is_interview else False
        if any(k in line for k in strong) or has_digit or has_question or any(k in line for k in weak):
            keep.append((ts_ms, line))
    return keep, skipped_interact, skipped_soft


def check(srcs, md_path, profile, mode='full', window=6, show=30, quiet=False,
          min_chars=None, window_min=30, dump_path=None):
    items = load_items(srcs)
    with open(md_path, encoding='utf-8') as f:
        body = f.read()

    body_clean = clean_md_body(body)
    bt = norm(body_clean)
    raw_pure_chars = sum(len(norm(line)) for _, line in items)
    md_pure_chars = len(bt)
    retention_pct = 100.0 * md_pure_chars / max(1, raw_pure_chars)

    grams = {bt[i:i + window] for i in range(max(0, len(bt) - window + 1))}
    md_paras = [norm(x) for x in body_clean.splitlines() if len(norm(x)) >= 6]
    md_para_bgs = [{x[i:i + 2] for i in range(len(x) - 1)} for x in md_paras]

    if mode == 'signals':
        cand, skip_a, skip_b = candidates_signals(items, profile, min_chars_override=min_chars)
    else:
        cand, skip_a, skip_b = candidates_full(items, profile, min_chars_override=min_chars)

    miss = []
    buckets = {}
    win_ms = max(1, int(window_min * 60_000))

    for ts_ms, line in cand:
        s = norm(line)
        eff_w = min(window, max(4, len(s)))
        if eff_w == window:
            g = {s[i:i + window] for i in range(max(1, len(s) - window + 1))}
            hit = bool(g & grams)
        else:
            hit = s in bt

        # 二级容错：防止修 ASR 错字导致假阳性（段落二元字符召回 >= 0.50）
        if not hit and len(s) >= 6:
            s_bg = {s[i:i + 2] for i in range(len(s) - 1)}
            if s_bg:
                hit = any(len(s_bg & bg) / len(s_bg) >= 0.50 for bg in md_para_bgs)

        if ts_ms is not None:
            b = ts_ms // win_ms
            if b not in buckets:
                buckets[b] = [0, 0]
            buckets[b][0] += 1
            if not hit:
                buckets[b][1] += 1
        if not hit:
            miss.append((ts_ms, line))

    pct = 100.0 * len(miss) / max(1, len(cand))
    hot_thresh = 20.0 if mode == 'full' else 35.0
    hot_windows = []
    for b in sorted(buckets):
        tot, ms_n = buckets[b]
        if tot >= 5:
            wpct = 100.0 * ms_n / tot
            if wpct > hot_thresh:
                hot_windows.append((b, tot, ms_n, wpct))

    if dump_path:
        with open(dump_path, 'w', encoding='utf-8') as df:
            df.write('# 未覆盖有效句清单（共 %d/%d 条，%.1f%%）\n' % (len(miss), len(cand), pct))
            for i, (ts_ms, line) in enumerate(miss, 1):
                prefix = '[%s] ' % fmt_ts(ts_ms) if ts_ms is not None else ''
                df.write('%3d. %s%s\n' % (i, prefix, line))

    if not quiet:
        print('=' * 68)
        print('正文：%s  [mode=%s / profile=%s]' % (
            os.path.basename(md_path), mode, profile.get('name', 'custom')))
        if mode == 'full':
            print('素材：%d 个文件 / 原稿 %d 行 → 全量有效句 %d 条（仅跳过短碎片 %d、纯机械噪音 %d）'
                  % (len(srcs), len(items), len(cand), skip_a, skip_b))
        else:
            print('素材：%d 个文件 / 信号候选句 %d 条（已跳过互动 %d、短安抚 %d）'
                  % (len(srcs), len(cand), skip_a, skip_b))
        print('字数保留率：%.1f%%（正文纯字数 %d / 原稿纯字数 %d）'
              % (retention_pct, md_pure_chars, raw_pure_chars))
        print('未覆盖 %d 条（%.1f%%）—— 全观点零筛选：逐条核对，凡含观点/事实/隐喻/感受必须补回'
              % (len(miss), pct))
        if buckets:
            print('分时段未覆盖分布（每 %d 分钟，局部预警线 >%.0f%%）：' % (window_min, hot_thresh))
            for b in sorted(buckets):
                tot, ms_n = buckets[b]
                wpct = 100.0 * ms_n / max(1, tot)
                flag = '  ← 局部漏段风险' if (tot >= 5 and wpct > hot_thresh) else ''
                print('  %s–%s  未覆盖 %3d/%3d (%3.0f%%)%s' % (
                    fmt_ts(b * win_ms), fmt_ts((b + 1) * win_ms), ms_n, tot, wpct, flag))
        print('-' * 68)
        for i, (ts_ms, line) in enumerate(miss[:show], 1):
            prefix = '[%s] ' % fmt_ts(ts_ms) if ts_ms is not None else ''
            print('%2d. %s%s' % (i, prefix, line[:90]))
        if len(miss) > show:
            print('… 其余 %d 条用 --show 调大或 --dump 导出全量查看' % (len(miss) - show))
        print()
    return len(miss), len(cand), miss, hot_windows, retention_pct


def find_full_text_md(d):
    """优先找文字全录版/全文整理版，向后兼容旧版文字筛选版。"""
    for pat in ('*文字全录版*.md', '*全文整理版*.md', '*文字筛选版*.md'):
        mds = glob.glob(os.path.join(d, pat))
        if mds:
            return mds[0]
    return None


def auto_pairs(root):
    """整理/<日期 标题>/ 与 转写原文/<日期>_* 配对。"""
    pairs = []
    for d in sorted(glob.glob(os.path.join(root, '整理', '*'))):
        if not os.path.isdir(d):
            continue
        date = os.path.basename(d)[:10]
        md = find_full_text_md(d)
        if not md:
            continue
        srcs = sorted(glob.glob(os.path.join(d, '转写原文', '*.json')))
        if not srcs:
            srcs = sorted(glob.glob(os.path.join(root, '转写原文', date + '_*', '*.json')))
        if not srcs:
            srcs = sorted(glob.glob(os.path.join(root, '转写原文', date + '_*', '*.txt')))
        if srcs:
            pairs.append((srcs, md))
    return pairs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', nargs='+', help='转写原文（推荐 .json 以启用分时段统计，也支持 .txt/.md）')
    ap.add_argument('--md', help='正文 markdown（文字全录版，兼容旧版文字筛选版）')
    ap.add_argument('--mode', choices=['full', 'signals'], default='full',
                    help='检查模式：full=全量有效句扫描（默认，零筛选）；signals=旧版关键词模式')
    ap.add_argument('--profile', default='general-interview',
                    help='场景词表名称或 JSON 路径（默认 general-interview，可选 finance-live）')
    ap.add_argument('--min-chars', type=int, default=None, help='覆盖最短有效句字数（full 模式默认 6）')
    ap.add_argument('--window-min', type=int, default=30, help='分时段统计窗口分钟数（默认 30）')
    ap.add_argument('--auto', action='store_true', help='批量扫描 整理/ + 转写原文/')
    ap.add_argument('--root', default='.', help='项目根（--auto 用）')
    ap.add_argument('--show', type=int, default=30, help='终端最多列几条')
    ap.add_argument('--dump', default=None, help='将全部未覆盖条目写入指定文件便于逐条补全')
    a = ap.parse_args()

    profile = load_profile(a.profile)

    if a.auto:
        pairs = auto_pairs(a.root)
        if not pairs:
            sys.exit('没找到可配对的目录')
        total = 0
        for srcs, md in pairs:
            n, c, _, _, _ = check(srcs, md, profile, mode=a.mode, show=a.show,
                                  min_chars=a.min_chars, window_min=a.window_min)
            total += n
        print('=' * 68)
        print('合计未覆盖 %d 条。全观点零筛选原则下，必须逐条核对后再决定是否可交付。' % total)
        sys.exit(1 if total else 0)

    if not a.src or not a.md:
        ap.error('要么 --auto，要么同时给 --src 与 --md')
    n, c, _, _, _ = check(a.src, a.md, profile, mode=a.mode, show=a.show,
                          min_chars=a.min_chars, window_min=a.window_min,
                          dump_path=a.dump)
    sys.exit(1 if n else 0)


if __name__ == '__main__':
    main()
