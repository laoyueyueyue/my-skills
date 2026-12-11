#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""交付前统一自检（v3.2 全观点零筛选 · 不做对错判断版）：一条命令跑完 13 项门禁，任一项 FAIL 退出码非 0。

v3.2 升级核心
-------------
  1. `coverage` 切换为全量有效句扫描（--mode full，不再用关键词白名单挑句子），
     硬门禁收紧至 **未覆盖 ≤ 10%**，局部 30 分钟窗口预警线收紧至 **> 20%**；
  2. 新增 `retention`（正文字数保留率 = 正文纯字数 / 原稿纯字数 ≥ 75%），
     从总量上彻底堵死“文字全录版被悄悄缩写/大幅删段”；
  3. 新增 `logic_cov`（文字全录版 → 逻辑整理版逐小节观点承接检查），确保逻辑整理版
     对文字全录版中的每一个观点、看法、经验、观察做到无遗漏逻辑归纳；
  4. 扩充 `banned` 拦截词表，覆盖对错评判与质量背书词（严禁替用户判断对错）；
  5. 全面支持新命名「文字全录版（兼容全文整理版 / 历史文字筛选版）」。

用法
----
  python scripts/precheck.py "整理/2026-12-08 访谈主题"
  python scripts/precheck.py "整理/2026-11-29 直播主题" --profile finance-live
  python scripts/precheck.py --md A.md --logic B.md --raw C.md --src D.json
  python scripts/precheck.py --dir "整理/<场次>" --strict     # 把 WARN 也算 FAIL

13 项判定标准
-------------
  coverage   全量有效句未覆盖 ≤10%      FAIL 超限（另提示分时段 >20% 局部高漏）
  retention  正文字数保留率 ≥75%        FAIL 低于（防暗中删节缩写）
  ts_check   偏差 >300 秒 = 0 处        FAIL 有偏差
  logic_cov  逻辑版逐小节承接无漏节      FAIL 有漏承接(<15%) / WARN 偏薄(15–22%)
  ratio      逻辑版/文字版 ≥40%         FAIL 低于（另提示章节分布失衡）
  quote      引用占比 5%~20%            WARN 越界（--strict 下阻断）
  fact       数字核对                   WARN（需人工逐个判）
  headings   正文无多余 # / 附录无编号   FAIL 违规
  banned     无对错评判/评价词/整理者分析 FAIL 违规
  long_para  单段 ≤300 字               WARN 超长
  pdf_text   文字版 PDF 无真漏字/缺页码  FAIL 异常
  pdf_logic  逻辑版 PDF 无真漏字/缺页码  FAIL 异常
  xlsx       行数 = json 段数           FAIL 不符
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

BANNED_PATTERNS = [
    '整理者分析', '整理者按', '整理者观察', '整理者点评', '整理者认为',
    '这一段最精彩', '这段最精彩', '这个逻辑是通的', '逻辑非常严密',
    '论证不严谨', '逻辑有漏洞', '逻辑存在漏洞', '站不住脚',
    '这个判断是对的', '这个判断是错的', '这个观点是对的', '这个观点是错的',
    '明显有误', '存在偏颇', '缺乏依据', '言过其实', '一针见血', '发人深省',
]
MAX_PARA_CHARS = 300
MAX_UNCOVERED_PCT = 10.0
MIN_RETENTION_PCT = 75.0


def run(args, timeout=600):
    try:
        r = subprocess.run([PY] + args, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout)
        return r.returncode, (r.stdout or '') + (r.stderr or '')
    except subprocess.TimeoutExpired:
        return 124, 'TIMEOUT'


def is_full_text_name(base):
    return any(k in base for k in ('文字全录版', '全文整理版', '文字筛选版'))


def find_files(d):
    """从场次目录自动发现各类文件（兼容文字全录版 / 全文整理版 / 历史文字筛选版）。"""
    out = {}
    for f in sorted(glob.glob(os.path.join(d, '*.md'))):
        base = os.path.basename(f)
        if is_full_text_name(base):
            # 若新旧命名并存，优先取文字全录版
            if 'md' not in out or '文字全录版' in base:
                out['md'] = f
        elif '逻辑整理版' in base or '主播逻辑整理版' in base:
            out['logic'] = f
        elif '原稿' in base:
            out['raw'] = f
    for f in sorted(glob.glob(os.path.join(d, '*.pdf'))):
        base = os.path.basename(f)
        if is_full_text_name(base):
            if 'pdf' not in out or '文字全录版' in base:
                out['pdf'] = f
        elif '逻辑整理版' in base or '主播逻辑整理版' in base:
            out['logic_pdf'] = f
    xs = glob.glob(os.path.join(d, '*.xlsx'))
    if xs:
        out['xlsx'] = xs[0]
    tdir = os.path.join(d, '转写原文')
    txts = sorted(glob.glob(os.path.join(tdir, '*.txt'))) if os.path.isdir(tdir) else []
    jsons = sorted(glob.glob(os.path.join(tdir, '*.json'))) if os.path.isdir(tdir) else []
    txts = [x for x in txts if os.path.basename(x) != '_merged_for_precheck.txt']
    if txts:
        out['srcs'] = txts
    if jsons:
        out['jsons'] = jsons
    return out


def inspect_markdown(paths):
    """内置结构与红线检查：正文多余 #、附录带编号、禁用词、>300 字超长段。"""
    heading_issues = []
    banned_issues = []
    long_paras = []

    for label, path in paths:
        if not path or not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()

        in_code = False
        in_note = False
        seen_non_empty = False
        for lineno, raw_line in enumerate(lines, 1):
            s = raw_line.strip()
            if s.startswith('```'):
                in_code = not in_code
                continue
            if in_code:
                continue
            if '<div class="note"' in s:
                in_note = True
            if in_note:
                if '</div>' in s:
                    in_note = False
                continue

            if s.startswith('# ') and seen_non_empty:
                heading_issues.append('%s:%d 出现正文一级标题: %s' % (label, lineno, s[:30]))
            if s:
                seen_non_empty = True
            if re.match(r'^##\s+[一二三四五六七八九十百]+、\s*附录', s):
                heading_issues.append('%s:%d 附录带中文编号: %s' % (label, lineno, s[:30]))

            for pat in BANNED_PATTERNS:
                if pat in s:
                    banned_issues.append('%s:%d 命中「%s」' % (label, lineno, pat))

            if not s or s[0] in ('#', '|', '>', '-', '*', '<') or re.match(r'^\d+\.\s', s):
                continue
            plain = re.sub(r'<span class="ts">.*?</span>', '', s)
            plain = re.sub(r'<[^>]+>', '', plain)
            plain = re.sub(r'\s+', '', plain)
            if len(plain) > MAX_PARA_CHARS:
                long_paras.append('%s:%d (%d字) %s…' % (label, lineno, len(plain), plain[:18]))

    return heading_issues, banned_issues, long_paras


def check_one_pdf(item_name, md_path, pdf_path, add, notes):
    rc, out = run([os.path.join(HERE, 'check_pdf.py'), md_path, pdf_path])
    m = re.search(r'未在 PDF 中命中: (\d+)', out)
    m_real = re.search(r'疑似真漏字: (\d+)', out)
    m_bad = re.search(r'页码缺失/异常页: (.+)', out)
    if not m:
        add(item_name, 'WARN', '解析失败', '无真漏字/无缺页码')
        return
    miss = int(m.group(1))
    real_miss = int(m_real.group(1)) if m_real else miss
    bad_pages = (m_bad.group(1).strip() if m_bad else '无')
    has_bad_pages = (bad_pages != '无')

    if real_miss > 0 or has_bad_pages:
        detail = '真漏字 %d / 缺页码 %s' % (real_miss, bad_pages)
        add(item_name, 'FAIL', detail, '无真漏字/无缺页码')
        notes.append('%s 发现异常（%s）—— 必须核对 PDF 并重出' % (item_name, detail))
    elif miss > 0:
        add(item_name, 'WARN', '跨页未命中 %d 条（真漏字 0）' % miss, '确认均为跨页')
        notes.append('%s 有 %d 条跨页未命中（疑似真漏字 0）—— 快速复核即可' % (item_name, miss))
    else:
        add(item_name, 'PASS', '0 未命中 / 页码连续', '无真漏字/无缺页码')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('target', nargs='?', help='场次目录')
    ap.add_argument('--dir', dest='dir', help='场次目录')
    ap.add_argument('--md', help='文字全录版 .md（兼容旧版文字筛选版）')
    ap.add_argument('--logic', help='逻辑整理版 .md')
    ap.add_argument('--raw', help='原稿-带时间戳 .md')
    ap.add_argument('--src', action='append', default=[])
    ap.add_argument('--pdf', help='文字全录版 PDF')
    ap.add_argument('--logic-pdf', dest='logic_pdf', help='逻辑整理版 PDF')
    ap.add_argument('--xlsx')
    ap.add_argument('--profile', default='general-interview',
                    help='coverage_check 场景配置（默认 general-interview，可选 finance-live）')
    ap.add_argument('--max-miss', type=float, default=MAX_UNCOVERED_PCT,
                    help='全量有效句未覆盖率上限（默认 10%%）')
    ap.add_argument('--min-retention', type=float, default=MIN_RETENTION_PCT,
                    help='正文字数保留率下限（默认 75%%）')
    ap.add_argument('--skip', action='append', default=[])
    ap.add_argument('--strict', action='store_true')
    a = ap.parse_args()

    d = a.dir or a.target
    f = find_files(d) if d else {}
    md = a.md or f.get('md')
    logic = a.logic or f.get('logic')
    raw = a.raw or f.get('raw')
    pdf = a.pdf or f.get('pdf')
    logic_pdf = a.logic_pdf or f.get('logic_pdf')
    xlsx = a.xlsx or f.get('xlsx')
    jsons = f.get('jsons') or []
    srcs = a.src or jsons or f.get('srcs') or ([raw] if raw else [])

    if not md:
        print('❌ 找不到文字全录版（或文字筛选版）md，请用 --md 指定')
        return 2

    name = os.path.basename(os.path.dirname(os.path.abspath(md)))
    rows = []
    notes = []

    def add(item, status, detail, why=''):
        rows.append((item, status, detail, why))

    # 1 & 2. coverage（全量有效句覆盖率） + retention（正文字数保留率）
    if 'coverage' not in a.skip and srcs:
        cmd = [os.path.join(HERE, 'coverage_check.py'),
               '--mode', 'full', '--profile', a.profile, '--md', md, '--show', '0', '--src'] + list(srcs)
        rc, out = run(cmd)
        m = re.search(r'未覆盖 (\d+) 条（([\d.]+)%）', out)
        m_ret = re.search(r'字数保留率：([\d.]+)%（正文纯字数 (\d+) / 原稿纯字数 (\d+)）', out)
        if m:
            n, pct = int(m.group(1)), float(m.group(2))
            hot = re.findall(r'^\s*(\d{2}:\d{2}:\d{2}–\d{2}:\d{2}:\d{2}.*局部漏段风险)', out, re.M)
            status = 'PASS' if pct <= a.max_miss else 'FAIL'
            detail = '%.1f%%（%d 条未覆盖）' % (pct, n)
            if hot:
                detail += ' ⚠局部高漏'
                notes.append('coverage 发现局部漏段风险（>20%%）：%s' % '；'.join(h.strip() for h in hot[:3]))
            add('coverage', status, detail, '≤%.0f%%' % a.max_miss)
            if n:
                notes.append('coverage 有 %d 条全量有效句未覆盖 —— 必须用 --dump 导出逐条核查，凡含观点/事实/隐喻/感受一律补回正文' % n)
        else:
            add('coverage', 'FAIL', '解析失败', '≤%.0f%%' % a.max_miss)
            notes.append('coverage 输出异常:\n' + out[-500:])

        if 'retention' not in a.skip:
            if m_ret:
                rpct = float(m_ret.group(1))
                m_c, r_c = int(m_ret.group(2)), int(m_ret.group(3))
                r_status = 'PASS' if rpct >= a.min_retention else 'FAIL'
                add('retention', r_status, '%.1f%%（%d/%d 字）' % (rpct, m_c, r_c), '≥%.0f%%' % a.min_retention)
                if r_status == 'FAIL':
                    notes.append('retention 正文字数保留率仅 %.1f%%（低于 %.0f%%），存在明显删节或缩写 —— 必须对照原稿补全' % (rpct, a.min_retention))
            else:
                add('retention', 'FAIL', '解析失败', '≥%.0f%%' % a.min_retention)
    else:
        add('coverage', 'SKIP', '无素材或已跳过', '≤%.0f%%' % a.max_miss)
        if 'retention' not in a.skip:
            add('retention', 'SKIP', '无素材或已跳过', '≥%.0f%%' % a.min_retention)

    # 3. ts_check
    if 'ts' not in a.skip and raw:
        rc, out = run([os.path.join(HERE, 'ts_check.py'), '--md', md, '--raw', raw])
        m = re.search(r'偏差 >300 秒：(\d+) 个', out)
        m2 = re.search(r'共 (\d+) 个时间戳', out)
        if m:
            bad = int(m.group(1))
            total = int(m2.group(1)) if m2 else 0
            add('ts_check', 'PASS' if bad == 0 else 'FAIL',
                '%d 处偏差 / %d 个时间戳' % (bad, total), '=0')
            if bad:
                notes.append('ts_check 有 %d 处偏差 —— 逐个核实并修正时间戳' % bad)
        else:
            add('ts_check', 'FAIL', '解析失败（可能是原稿格式）', '=0')
            notes.append('ts_check 输出异常:\n' + out[-400:])
    else:
        add('ts_check', 'SKIP', '无原稿或已跳过', '=0')

    # 4 & 5. logic_cov（逻辑版逐小节观点承接） + ratio（逻辑版字数比与章节分布）
    if 'ratio' not in a.skip and logic:
        rc, out = run([os.path.join(HERE, 'ratio_check.py'), '--text', md, '--logic', logic])
        # 4. logic_cov
        if 'logic_cov' not in a.skip:
            ms = re.search(r'小节承接：共 (\d+) 节 \| 漏承接\(<15%\) (\d+) 节 \| 偏薄\(15–22%\) (\d+) 节', out)
            if ms:
                tot_s, miss_s, thin_s = int(ms.group(1)), int(ms.group(2)), int(ms.group(3))
                if miss_s > 0:
                    add('logic_cov', 'FAIL', '%d/%d 节漏承接（偏薄 %d 节）' % (miss_s, tot_s, thin_s), '漏承接=0')
                    for line_m in re.findall(r'漏承接小节：(.+)', out):
                        notes.append('logic_cov 逻辑版漏承接小节：%s —— 必须把该节观点/经验/观察补进逻辑整理版' % line_m.strip())
                elif thin_s > 0:
                    add('logic_cov', 'WARN', '0 漏 / %d 节偏薄（共 %d 节）' % (thin_s, tot_s), '漏承接=0')
                    for line_t in re.findall(r'偏薄承接小节：(.+)', out):
                        notes.append('logic_cov 逻辑版偏薄承接小节：%s —— 核对该节所有观点/看法/经验/观察是否均已归纳' % line_t.strip())
                else:
                    add('logic_cov', 'PASS', '%d/%d 节全部承接' % (tot_s, tot_s), '漏承接=0')
            else:
                add('logic_cov', 'WARN', '解析失败', '漏承接=0')

        # 5. ratio
        m = re.search(r'字数比 (\d+)%', out)
        if m:
            v = int(m.group(1))
            dist = re.findall(r'分布警告：(.+)', out)
            detail = '%d%%' % v + (' ⚠分布不均' if dist else '')
            add('ratio', 'PASS' if v >= 40 else 'FAIL', detail, '≥40%')
            for dw in dist:
                notes.append('ratio 分布警告：%s' % dw.strip())
        else:
            add('ratio', 'FAIL', '解析失败', '≥40%')
    else:
        if 'logic_cov' not in a.skip:
            add('logic_cov', 'SKIP', '无逻辑版或已跳过', '漏承接=0')
        add('ratio', 'SKIP', '无逻辑版或已跳过', '≥40%')

    # 5. quote
    if 'quote' not in a.skip and logic:
        rc, out = run([os.path.join(HERE, 'quote_check.py'), '--md', logic])
        m = re.search(r'引用占比 (\d+)%', out)
        if m:
            v = int(m.group(1))
            add('quote', 'PASS' if 5 <= v <= 20 else 'WARN', '%d%%' % v, '5–20%')
            if not (5 <= v <= 20):
                notes.append('quote 引用占比 %d%% 超出 5–20%% 区间 —— 需改写转述或补锚点' % v)
        else:
            add('quote', 'WARN', '解析失败', '5–20%')
    else:
        add('quote', 'SKIP', '无逻辑版或已跳过', '5–20%')

    # 6. fact
    if 'fact' not in a.skip and raw:
        rc, out = run([os.path.join(HERE, 'fact_check.py'), '--md', md, '--raw', raw])
        m = re.search(r'原稿找不到 (\d+) 个', out)
        if m:
            n = int(m.group(1))
            add('fact', 'PASS' if n == 0 else 'WARN', '%d 个待核' % n, '需人工逐个判')
            if n:
                notes.append('fact 有 %d 个数字原稿找不到 —— 逐个确认是不是自己算的/补的单位' % n)
        else:
            add('fact', 'WARN', '解析失败', '需人工逐个判')
    else:
        add('fact', 'SKIP', '无原稿或已跳过', '需人工逐个判')

    # 7. 正文结构与红线检查（headings / banned / long_para）
    h_issues, b_issues, l_paras = inspect_markdown([('文字全录版', md), ('逻辑整理版', logic)])
    if 'headings' not in a.skip:
        add('headings', 'PASS' if not h_issues else 'FAIL',
            '正常' if not h_issues else '%d 处违规' % len(h_issues), '正文无# / 附录无编号')
        for x in h_issues[:5]:
            notes.append('headings 违规：%s' % x)
    if 'banned' not in a.skip:
        add('banned', 'PASS' if not b_issues else 'FAIL',
            '0 处' if not b_issues else '%d 处禁用词' % len(b_issues), '=0')
        for x in b_issues[:5]:
            notes.append('banned 违规：%s' % x)
    if 'long_para' not in a.skip:
        add('long_para', 'PASS' if not l_paras else 'WARN',
            '0 段超长' if not l_paras else '%d 段 >%d 字' % (len(l_paras), MAX_PARA_CHARS),
            '≤%d 字' % MAX_PARA_CHARS)
        if l_paras:
            notes.append('long_para 有 %d 段超过 %d 字（防页脚截尾，建议拆分）：%s'
                         % (len(l_paras), MAX_PARA_CHARS, '；'.join(l_paras[:3])))

    # 8. 双 PDF 校验（文字全录版 + 逻辑整理版）
    if 'pdf' not in a.skip and pdf:
        check_one_pdf('pdf_text', md, pdf, add, notes)
    else:
        add('pdf_text', 'SKIP', '无文字版 PDF 或已跳过', '无真漏字/无缺页码')

    if 'pdf' not in a.skip and logic and logic_pdf:
        check_one_pdf('pdf_logic', logic, logic_pdf, add, notes)
    else:
        add('pdf_logic', 'SKIP', '无逻辑版 PDF 或已跳过', '无真漏字/无缺页码')

    # 9. xlsx 段数与章节覆盖
    if 'xlsx' not in a.skip and xlsx and jsons:
        try:
            import openpyxl
            ws = openpyxl.load_workbook(xlsx)['原稿']
            rows_n = ws.max_row - 1
            seg = 0
            for j in jsons:
                with open(j, encoding='utf-8') as fh:
                    d_json = json.load(fh)
                    seg += d_json.get('n_segments', len(d_json.get('segments', [])))
            empt = sum(1 for r in ws.iter_rows(min_row=2, values_only=True) if not r[5])
            if rows_n != seg:
                add('xlsx', 'FAIL', '%d 行 / json %d 段（行数不符）' % (rows_n, seg), '行数=段数')
            elif rows_n > 0 and empt == rows_n:
                add('xlsx', 'FAIL', '%d 行 / 全部空章节（检查 --topic）' % rows_n, '行数=段数')
            elif rows_n > 0 and empt / rows_n > 0.15:
                add('xlsx', 'WARN', '%d 行 = %d 段 / 空章节 %d (%.0f%%)' % (
                    rows_n, seg, empt, 100.0 * empt / rows_n), '行数=段数')
                notes.append('xlsx 有 %d 行（%.0f%%）无章节归属 —— 全观点零筛选原则下需核查是否漏段或 chapmeta 时间范围未包全'
                             % (empt, 100.0 * empt / rows_n))
            else:
                add('xlsx', 'PASS', '%d 行 = %d 段 / 空章节 %d' % (rows_n, seg, empt), '行数=段数')
        except Exception as e:
            add('xlsx', 'WARN', '读取失败: %s' % e, '行数=段数')
    else:
        add('xlsx', 'SKIP', '无 xlsx/json 或已跳过', '行数=段数')

    # 输出汇总表
    print('=' * 72)
    print('交付前自检（v3.2 全观点零筛选 · 13 项门禁）— %s  [profile=%s]' % (name, a.profile))
    print('=' * 72)
    for item, status, detail, why in rows:
        icon = {'PASS': '✓', 'FAIL': '✗', 'WARN': '!', 'SKIP': '·'}[status]
        print('  %s %-10s %-36s 标准 %s' % (icon, item, detail, why))
    fails = [r for r in rows if r[1] == 'FAIL']
    warns = [r for r in rows if r[1] == 'WARN']
    print('-' * 72)
    if fails:
        print('结论：✗ 不可交付（%d 项 FAIL）' % len(fails))
    elif warns and a.strict:
        print('结论：✗ strict 模式，%d 项 WARN 视为不通过' % len(warns))
    elif warns:
        print('结论：✓ 可交付（%d 项 WARN 需在交付说明里写清）' % len(warns))
    else:
        print('结论：✓ 可交付')
    if notes:
        print('\n交付说明里必须写清：')
        for i, s in enumerate(notes, 1):
            print('  %d. %s' % (i, s))
    print('=' * 72)

    return 1 if (fails or (a.strict and warns)) else 0


if __name__ == '__main__':
    sys.exit(main())
