# -*- coding: utf-8 -*-
"""反向核查：正文里出现的数字，原稿里有没有。

背景（2026-11-28）：
    coverage_check 查的是「原稿讲过的，正文有没有」。
    它查不出反方向的问题——「正文写了，原稿根本没讲」。
    11-27 那期我在补内容时把 11-22、11-28 的数字和页码混了进去
    （360 亿、2400 亿、25 个交易日、五点起床、203 页），所有既有脚本都没报。

做法：
    抽出正文里的数字（含量词、百分号），逐个回原稿找。
    找不到的只是线索，必须人工看上下文：
    ASR 可能写成「三点三」「95几」，正文写成 3.3 / 95%，属于正常差异。

用法：
    python fact_check.py --md "<正文.md>" --raw "<原稿-带时间戳.md>"
    python fact_check.py --md "<逻辑版.md>" --raw "<原稿.md>"

退出码：0 = 全部能找到；1 = 有待人工确认的数字
"""
import argparse
import io
import re
import sys

# 正文里的数字写法与原稿 ASR 写法常有差异，这些不算问题
ALWAYS_OK = set("""0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20
2024 2025 2026 2027 24 25 26 27
100 1000 3600""".split())

NUM = re.compile(r'\d[\d,]*(?:\.\d+)?%?')


def norm(s):
    s = re.sub(r'<div class="note".*?</div>', '', s, flags=re.S)  # 说明框是整理者写的，先去
    s = re.sub(r'<span class="chapmeta">[^<]*</span>', '', s)   # 章节区间不是正文数字
    s = re.sub(r'<[^>]+>', '', s)                 # 去 HTML 标签（时间戳、页码 span）
    s = re.sub(r'```.*?```', '', s, flags=re.S)   # 去代码块
    s = re.sub(r'\d{1,2}:\d{2}:\d{2}', '', s)     # 时间
    s = s.replace('，', ',').replace('．', '.').replace('％', '%')
    return s


UNIT = r'(?:亿|万亿|万|千|页|倍|家|条|人|年|天|次|点|个|块|分|秒|月|日|万亿)'


def raw_digits(s):
    return re.sub(r'[\s,，]', '', s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", required=True)
    ap.add_argument("--raw", required=True)
    args = ap.parse_args()

    md = norm(io.open(args.md, encoding="utf-8").read())
    raw = raw_digits(io.open(args.raw, encoding="utf-8").read())

    # 去掉附录部分，附录里的数字多为整理者统计
    body = re.split(r'\n#+\s*附录', md)[0]

    misses = []
    seen = set()
    for m in NUM.finditer(body):
        tok = m.group(0)
        # 带量词一起探测：「360 亿」裸数字在原稿别处也有，量词能把串期拎出来
        um = re.match(r'\s*' + UNIT, body[m.end(): m.end() + 3])
        whole = tok + (um.group(0) if um else '')
        # 正文的「36 年」和原稿去空格后的「36年」要对齐，否则全是假阳性
        probe = raw_digits(whole)
        if probe in seen:
            continue
        seen.add(probe)
        core = tok.replace(',', '')
        if core in ALWAYS_OK or core.rstrip('%') in ALWAYS_OK and not um:
            continue
        if probe in raw:
            continue
        if '.' in probe and probe.split('.')[0] in raw and not um:
            continue
        ctx = body[max(0, m.start() - 14): m.end() + 14].replace('\n', ' ')
        misses.append((whole, ctx))

    print("正文数字 {} 个，原稿找不到 {} 个（需人工看）".format(len(seen), len(misses)))
    for tok, ctx in misses:
        print("  {:<12} …{}…".format(tok, ctx))
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
