# -*- coding: utf-8 -*-
"""Markdown -> PDF（A4，中文排版，封面 + 目录 + 页脚页码）。

链路：markdown -> HTML(模板) -> Edge headless (CDP Page.printToPDF) -> PDF
目录页码用两遍渲染：第一遍只排目录占位，从 PDF 里反查每章所在页，第二遍回填。

用法：
  python md2pdf.py in.md out.pdf --title "标题" --subtitle "副标题" \
      --meta "来源：..." --meta "时长：..." --footer "页脚左文本"
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import markdown
from pypdf import PdfReader

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

CSS = r"""
@page { size: A4; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body {
  margin: 0;
  font-family: "Times New Roman", "SimSun", serif;
  font-size: 10.8pt;
  line-height: 1.78;
  color: #1a1a1a;
}
.cover { page-break-after: always; height: 247mm; position: relative; }
.cover-inner { padding-top: 62mm; }
.cover .kicker {
  font-family: "Microsoft YaHei", sans-serif;
  font-size: 9.5pt; letter-spacing: .32em; color: #8a6a3a;
  margin-bottom: 10mm;
}
.cover h1 {
  font-family: "Microsoft YaHei", sans-serif;
  font-size: 30pt; font-weight: 700; line-height: 1.34;
  margin: 0 0 6mm 0; color: #14110c; letter-spacing: .01em;
}
.cover .sub {
  font-family: "Microsoft YaHei", sans-serif;
  font-size: 13pt; color: #4a4a4a; line-height: 1.6;
  margin: 0 0 14mm 0; padding-bottom: 8mm;
  border-bottom: 1.2pt solid #c8b48c;
}
.cover .meta { font-family: "Microsoft YaHei", sans-serif; font-size: 9.6pt; color: #5c5c5c; line-height: 2.0; }
.cover .meta b { color: #2c2c2c; font-weight: 600; display: inline-block; min-width: 17mm; }
.cover .rule { position: absolute; left: 0; bottom: 0; width: 46mm; height: 3pt; background: #8a6a3a; }

.toc { page-break-after: always; }
.toc h2 {
  font-family: "Microsoft YaHei", sans-serif; font-size: 15pt; font-weight: 700;
  margin: 0 0 5.2mm 0; padding-bottom: 2.6mm; border-bottom: .8pt solid #d8d8d8; color: #14110c;
}
.toc ol { list-style: none; margin: 0; padding: 0; counter-reset: toc; }
.toc li { font-family: "Microsoft YaHei", sans-serif; font-size: 9.6pt; margin: 0 0 0.65mm 0; line-height: 1.36; }
.toc li.lv1 { font-weight: 600; color: #1a1a1a; margin-top: 1.0mm; margin-bottom: 1.0mm; font-size: 9.5pt; }
.toc li.lv2 { padding-left: 6.5mm; color: #4a4a4a; font-size: 8.9pt; }
.toc li.lv3 { padding-left: 13mm; color: #6a6a6a; font-size: 8.9pt; }
.toc .dots { border-bottom: .6pt dotted #bbb; flex: 1; margin: 0 2.2mm 1.1mm 2.2mm; }
.toc a { display: flex; align-items: baseline; text-decoration: none; color: inherit; }
.toc .pg { font-variant-numeric: tabular-nums; color: #666; font-size: 9.2pt; min-width: 6mm; text-align: right; }

h1, h2, h3, h4 { font-family: "Microsoft YaHei", "SimHei", sans-serif; color: #14110c; page-break-after: avoid; }
h1 {
  font-size: 17pt; font-weight: 700; margin: 0 0 7mm 0; padding-bottom: 3.4mm;
  border-bottom: 1.6pt solid #8a6a3a; page-break-before: always;
}
h1:first-of-type { page-break-before: auto; }
h2 { font-size: 12.6pt; font-weight: 700; margin: 7.5mm 0 3mm 0; }
h3 { font-size: 11pt; font-weight: 700; margin: 5.5mm 0 2.2mm 0; color: #2b2b2b; }
h4 { font-size: 10.4pt; font-weight: 700; margin: 4mm 0 1.6mm 0; color: #454545; }
p { margin: 0 0 2.6mm 0; text-align: justify; text-justify: inter-ideograph; }
p.indent { text-indent: 2em; }
blockquote {
  margin: 3mm 0 3mm 0; padding: 2mm 0 2mm 4.5mm;
  border-left: 2.4pt solid #c8b48c; background: #faf7f1;
  font-size: 10.2pt; color: #33302a;
}
blockquote p { margin: 0 0 1.6mm 0; text-align: left; }
blockquote p:last-child { margin-bottom: 0; }
ul, ol { margin: 0 0 2.8mm 0; padding-left: 7.5mm; }
li { margin: 0 0 1.4mm 0; text-align: justify; }
strong { font-weight: 700; color: #000; }
hr { border: none; border-top: .7pt solid #dcdcdc; margin: 6mm 0; }
table { border-collapse: collapse; width: 100%; margin: 3mm 0 4mm 0; font-size: 9.2pt;
        font-family: "Microsoft YaHei", sans-serif; page-break-inside: avoid; }
th, td { border: .6pt solid #c9c9c9; padding: 1.5mm 2.2mm; text-align: left; vertical-align: top; }
tr { page-break-inside: avoid; }
thead { display: table-header-group; }
th { background: #f2ece1; font-weight: 700; }
tr:nth-child(even) td { background: #fbfaf7; }
code { font-family: Consolas, monospace; font-size: 9.4pt; background: #f3f3f3; padding: 0 .6mm; }
.ts { font-family: Consolas, "Microsoft YaHei", monospace; font-size: 8.6pt; color: #8a6a3a;
      background: #f6f1e7; padding: .2mm 1.1mm; border-radius: 1mm; margin-right: 1.4mm; white-space: nowrap; }
.note {
  font-family: "Microsoft YaHei", sans-serif; font-size: 8.8pt; color: #6b6b6b;
  background: #f7f7f7; border: .6pt solid #e2e2e2; padding: 2.6mm 3.4mm; margin: 3.5mm 0 4mm 0;
  line-height: 1.65; page-break-inside: avoid;
}
.note b { color: #3a3a3a; }
.chapmeta { font-family: "Microsoft YaHei", sans-serif; font-size: 8.8pt; color: #8a8a8a;
            margin: -4mm 0 5mm 0; letter-spacing: .04em; }
.editor { font-size: 9.4pt; color: #5a5a5a; }
.pb { page-break-before: always; height: 0; margin: 0; }
"""

HTML_TPL = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{title}</title>
<style>{css}</style></head><body>
<div class="cover"><div class="cover-inner">
  <div class="kicker">{kicker}</div>
  <h1>{title}</h1>
  <div class="sub">{subtitle}</div>
  <div class="meta">{meta}</div>
</div><div class="rule"></div></div>
<div class="toc"><h2>目　录</h2><ol>{toc}</ol></div>
{body}
</body></html>
"""


def slugify(s):
    return "h" + re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]", "", s)[:24]


def md_to_html(md_text):
    return markdown.markdown(
        md_text,
        extensions=["tables", "sane_lists", "attr_list", "md_in_html"],
        output_format="html5",
    )


def build_toc(md_text, page_map=None):
    """扫描 markdown 的 h1/h2/h3 生成目录条目。page_map: 标题 -> 页码字符串"""
    items = []
    in_code = False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"^(#{2,3})\s+(.*)$", line)
        if not m:
            continue
        lvl = len(m.group(1)) - 1
        text = re.sub(r"\s*[#*`]+\s*$", "", m.group(2)).strip()
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        pg = "–" if page_map is None else str(page_map.get(text, "–"))
        items.append(
            '<li class="lv%d"><a href="#%s"><span class="t">%s</span>'
            '<span class="dots"></span><span class="pg">%s</span></a></li>'
            % (lvl, slugify(text), text, pg)
        )
    return "\n".join(items)


def add_ids(html):
    """给 h2/h3 加 id，锚点可用"""
    def repl(m):
        lvl, attrs, text = m.group(1), m.group(2), m.group(3)
        plain = re.sub(r"<[^>]+>", "", text)
        return '<h%s%s id="%s">%s</h%s>' % (lvl, attrs, slugify(plain), text, lvl)
    return re.sub(r"<h([23])([^>]*)>(.*?)</h\1>", repl, html, flags=re.S)


def fix_blocks(md_text):
    """紧贴段落行首的列表项不会被 markdown 识别，补空行。

    形如「**时间推演**：\\n- 一\\n- 二」会被压成一整段，列表项变成普通文本。
    """
    def is_item(s):
        return bool(re.match(r"^\s*[-*+]\s+\S", s) or re.match(r"^\s*\d+\.\s+\S", s))

    out = []
    for line in md_text.splitlines():
        if is_item(line) and out and out[-1].strip() and not is_item(out[-1]) \
                and not out[-1].lstrip().startswith(">"):
            out.append("")
        out.append(line)
    return "\n".join(out)


def render_html(md_path, title, subtitle, kicker, meta_lines, page_map):
    md_text = open(md_path, encoding="utf-8").read()
    # 文档首行的 h1 与封面标题重复，剥掉；note 块内的 markdown 需要 markdown="1"
    md_text = re.sub(r"\A\s*#\s+.*?\n", "", md_text, count=1)
    md_text = md_text.replace('<div class="note">', '<div class="note" markdown="1">')
    md_text = fix_blocks(md_text)
    body = add_ids(md_to_html(md_text))
    meta = "<br>".join(
        "<b>%s</b>%s" % (k.split("：", 1)[0] + "：", k.split("：", 1)[1]) if "：" in k else k
        for k in meta_lines
    )
    return HTML_TPL.format(
        title=title, subtitle=subtitle, kicker=kicker, meta=meta,
        css=CSS, toc=build_toc(md_text, page_map), body=body,
    )


class CDP:
    def __init__(self, port=9347):
        self.port = port
        self.proc = subprocess.Popen(
            [EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
             "--no-default-browser-check", "--hide-scrollbars",
             "--remote-debugging-port=%d" % port,
             "--user-data-dir=%s" % os.path.join(tempfile.gettempdir(), "edge_pdf_prof"),
             "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.ws = None
        self._id = 0
        for _ in range(100):
            try:
                data = json.load(urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % port, timeout=1))
                page = [t for t in data if t["type"] == "page"]
                if page:
                    import websocket
                    self.ws = websocket.create_connection(
                        page[0]["webSocketDebuggerUrl"], timeout=120,
                        max_size=200 * 1024 * 1024)
                    break
            except Exception:
                time.sleep(0.25)
        if not self.ws:
            raise RuntimeError("无法连接 Edge CDP")

    def send(self, method, params=None, wait=True):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not wait:
            return None
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s -> %s" % (method, msg["error"]))
                return msg.get("result", {})

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            pass


FOOTER = """<div style="width:100%;font-family:'Microsoft YaHei',sans-serif;font-size:7.6pt;
color:#8c8c8c;padding:0 12mm;display:flex;align-items:center;justify-content:space-between;">
<span style="letter-spacing:.02em;">{left}</span>
<span><span class="pageNumber" style="font-size:9pt;color:#5a5a5a;"></span>
<span style="margin:0 1mm;">/</span><span class="totalPages"></span></span></div>"""


def print_pdf(cdp, html_path, out_path, footer_left):
    cdp.send("Page.enable")
    # 等待 load 事件
    cdp.send("Page.navigate", {"url": "file:///" + html_path.replace("\\", "/")})
    for _ in range(200):
        try:
            r = cdp.send("Runtime.evaluate",
                         {"expression": "document.fonts.status + '|' + document.readyState",
                          "returnByValue": True})
            v = r["result"]["value"]
            if v.startswith("loaded|complete"):
                break
        except Exception:
            pass
        time.sleep(0.1)
    time.sleep(0.4)
    res = cdp.send("Page.printToPDF", {
        "landscape": False,
        "printBackground": True,
        "paperWidth": 8.27, "paperHeight": 11.69,
        "marginTop": 0.86, "marginBottom": 0.78,
        "marginLeft": 0.86, "marginRight": 0.86,
        "displayHeaderFooter": True,
        "headerTemplate": "<div></div>",
        "footerTemplate": FOOTER.format(left=footer_left),
        "preferCSSPageSize": False,
        "transferMode": "ReturnAsBase64",
    })
    pdf = base64.b64decode(res["data"])
    with open(out_path, "wb") as f:
        f.write(pdf)
    return len(pdf)


def page_of_headings(pdf_path, headings):
    """按标题文本反查页码（1 起），并跳过目录页。

    目录页本身含有全部标题文字，若从头搜会把所有标题都定位到目录页。目录页的
    特征是：以「目录」开头、通篇是标题条目、几乎没有句号；正文页句子密集。
    因此先定位目录页，再向后找第一页「句号数 >= 3」的页作为正文起点。
    """
    reader = PdfReader(pdf_path)
    texts = []
    for p in reader.pages:
        try:
            texts.append(re.sub(r"\s+", "", p.extract_text() or ""))
        except Exception:
            texts.append("")

    start = 0
    for i, t in enumerate(texts):
        if t.startswith("目录"):
            for j in range(i, len(texts)):
                if texts[j].count("。") >= 3:
                    start = j
                    break
            break

    out = {}
    for h in headings:
        key = re.sub(r"\s+", "", h)
        for i, t in enumerate(texts[start:], start + 1):
            if key and key in t:
                out[h] = i
                break
    return out, len(texts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("out")
    ap.add_argument("--title", required=True)
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--kicker", default="")
    ap.add_argument("--meta", action="append", default=[])
    ap.add_argument("--footer", default="")
    ap.add_argument("--tmpdir", default=None)
    args = ap.parse_args()

    work = args.tmpdir or tempfile.mkdtemp(prefix="md2pdf_")
    os.makedirs(work, exist_ok=True)
    html1 = os.path.join(work, "pass1.html")
    html2 = os.path.join(work, "pass2.html")
    pdf1 = os.path.join(work, "pass1.pdf")

    with open(html1, "w", encoding="utf-8") as f:
        f.write(render_html(args.md, args.title, args.subtitle, args.kicker,
                            args.meta, None))

    cdp = CDP()
    try:
        print("  第一遍排版（目录页码占位）...", flush=True)
        print_pdf(cdp, html1, pdf1, args.footer)
        md_text = open(args.md, encoding="utf-8").read()
        heads = []
        for line in md_text.splitlines():
            m = re.match(r"^(#{2,3})\s+(.*)$", line)
            if m:
                heads.append(re.sub(r"\s*[#*`]+\s*$", "", m.group(2)).strip())
        pmap, npages = page_of_headings(pdf1, heads)
        miss = [h for h in heads if h not in pmap]
        print("  第一遍 %d 页，标题定位 %d/%d%s" % (
            npages, len(pmap), len(heads),
            ("，未定位：" + "；".join(miss[:5])) if miss else ""), flush=True)

        with open(html2, "w", encoding="utf-8") as f:
            f.write(render_html(args.md, args.title, args.subtitle, args.kicker,
                                args.meta, pmap))
        print("  第二遍排版（回填目录页码）...", flush=True)
        n = print_pdf(cdp, html2, args.out, args.footer)
        print("  [ok] %s  (%d 页, %.1f KB)" % (
            args.out, len(PdfReader(args.out).pages), n / 1024.0), flush=True)
    finally:
        cdp.close()


if __name__ == "__main__":
    main()
