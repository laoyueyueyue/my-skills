# -*- coding: utf-8 -*-
"""把 md 按打印样式渲染成 HTML 并截图，用于目视检查排版（不替代 PDF 分页）。"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import md2pdf  # noqa: E402

EDGE = md2pdf.EDGE


def shot(md, out, title, subtitle, kicker, meta, clips, fake_pages=False):
    pmap = None
    if fake_pages:
        heads = [re.sub(r"\s*[#*`]+\s*$", "", m.group(2)).strip()
                 for m in (re.match(r"^(#{2,3})\s+(.*)$", l)
                           for l in open(md, encoding="utf-8").read().splitlines()) if m]
        pmap = {h: "12" for h in heads}
    html = md2pdf.render_html(md, title, subtitle, kicker, meta, pmap)
    # 屏幕渲染时把内容宽度压到 A4 内容宽度，便于判断行宽与断行
    html = html.replace(
        "</style>",
        "body{width:630px;margin:0 auto;background:#fff;} .cover{height:900px;} "
        ".toc h2{margin-top:0}\n</style>")
    tmp = os.path.join(tempfile.mkdtemp(prefix="shot_"), "p.html")
    open(tmp, "w", encoding="utf-8").write(html)

    port = 9351
    prof = os.path.join(tempfile.gettempdir(), "edge_shot_prof")
    proc = subprocess.Popen(
        [EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
         "--hide-scrollbars", "--force-device-scale-factor=2",
         "--remote-debugging-port=%d" % port, "--user-data-dir=" + prof,
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    for _ in range(100):
        try:
            data = json.load(urllib.request.urlopen(
                "http://127.0.0.1:%d/json/list" % port, timeout=1))
            page = [t for t in data if t["type"] == "page"]
            if page:
                import websocket
                ws = websocket.create_connection(
                    page[0]["webSocketDebuggerUrl"], timeout=120,
                    max_size=200 * 1024 * 1024)
                break
        except Exception:
            time.sleep(0.25)

    _id = [0]

    def send(method, params=None):
        _id[0] += 1
        mid = _id[0]
        ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    try:
        send("Page.enable")
        send("Emulation.setEmulatedMedia", {"media": "print"})
        send("Emulation.setDeviceMetricsOverride",
             {"width": 794, "height": 1123, "deviceScaleFactor": 2, "mobile": False})
        send("Page.navigate", {"url": "file:///" + tmp.replace("\\", "/")})
        for _ in range(100):
            r = send("Runtime.evaluate",
                     {"expression": "document.fonts.status+'|'+document.readyState",
                      "returnByValue": True})
            if r["result"]["value"].startswith("loaded|complete"):
                break
            time.sleep(0.1)
        time.sleep(0.6)
        for i, (y, h) in enumerate(clips, 1):
            res = send("Page.captureScreenshot", {
                "format": "png", "captureBeyondViewport": True,
                "clip": {"x": 0, "y": y, "width": 794, "height": h, "scale": 1},
            })
            p = out.replace(".png", "_%d.png" % i)
            open(p, "wb").write(base64.b64decode(res["data"]))
            print("  ->", p)
    finally:
        try:
            ws.close()
        except Exception:
            pass
        proc.terminate()


if __name__ == "__main__":
    shot(
        sys.argv[1], sys.argv[2],
        sys.argv[3], sys.argv[4], sys.argv[5],
        ["来源：BV1XXXXXXXXXX（示例来源）", "主播：示例主讲人",
         "时长：2 小时 30 分", "转写：ASR 示例，960 段"],
        [(0, 1180), (1180, 1120), (2300, 1120)],
    )
