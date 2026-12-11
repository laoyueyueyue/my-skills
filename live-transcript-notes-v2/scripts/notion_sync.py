#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""notion_sync.py — 通过 Notion 官方 REST API 将整理成品同步至《视频与访谈整理总库》

结构设计（与 references/sync-notion.md 一致）：
  - 在目标 Database 下新建（或 --overwrite 更新）主页面：
      * 填满数据库属性（标题 / 日期 / 主讲人 / 整理模式 / 主题标签 / 一句话要点 / 原片链接 / 时长与分P / 质检状态 / 本地路径）
      * 页面正文：顶部元数据 Callout + 目录 + 完整「逻辑整理版」（含 1 分钟速览导读）
  - 在主页面下挂载子页面「文字全录版（原序无删减清稿）」：
      * 目录 + 完整「文字全录版」（兼容历史「文字筛选版」，自动把 <span class="ts"> / chapmeta / note 转为 Notion 原生块）

凭证配置（默认读环境变量 NOTION_CONF，否则读 <skill目录>/.workbuddy/notion.json，亦可用 --conf 指定）：
  {
    "token": "ntn_xxxxxxxxxxxxxxxx",
    "database_id": "<YOUR_NOTION_DATABASE_ID>"
  }

用法：
  python scripts/notion_sync.py "<场次目录>" --conf "<path/to/notion.json>" --dry-run
  python scripts/notion_sync.py "<场次目录>" --conf "<path/to/notion.json>"
  python scripts/notion_sync.py "<场次目录>" --speaker "主讲人" --tags "宏观,访谈" --overwrite
"""
import argparse
import glob
import json
import os
import re
import sys
import time

import requests

API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONF = os.environ.get("NOTION_CONF", os.path.join(HERE, ".workbuddy", "notion.json"))
DEFAULT_DB_ID = os.environ.get("NOTION_DATABASE_ID", "")
MAX_TEXT_LEN = 1850
MAX_BATCH_BLOCKS = 85

INLINE_RE = re.compile(
    r"(\*\*[^*\n]+?\*\*|`[^`\n]+?`|\[[^\]]+?\]\(https?://[^)]+?\))"
)


def load_conf(path):
    if not os.path.exists(path):
        sys.exit(
            "缺少 Notion 配置文件：%s\n"
            "请创建该文件（或通过 --conf / 环境变量 NOTION_CONF 指定），内容形如：\n"
            '{"token": "ntn_你的IntegrationToken", "database_id": "<你的DatabaseID>"}'
            % path
        )
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    if not c.get("token"):
        sys.exit("配置缺少字段：token")
    db = (c.get("database_id") or DEFAULT_DB_ID).strip()
    if not db:
        sys.exit("配置缺少字段：database_id（请在 notion.json 中配置或设置环境变量 NOTION_DATABASE_ID）")
    # 兼容直接粘贴数据库 URL
    m = re.search(r"([0-9a-fA-F]{32})", db.replace("-", ""))
    if m:
        raw = m.group(1).lower()
        db = "%s-%s-%s-%s-%s" % (raw[:8], raw[8:12], raw[12:16], raw[16:20], raw[20:])
    c["database_id"] = db
    return c


def parse_rich_text(text, italic=False, color="default"):
    """将含 **加粗**、`行内代码`、[链接](url) 的文本转为 Notion rich_text 数组。"""
    if not text:
        return []
    out = []

    def push(content, bold=False, code=False, link=None):
        if not content:
            return
        for i in range(0, len(content), MAX_TEXT_LEN):
            chunk = content[i:i + MAX_TEXT_LEN]
            obj = {
                "type": "text",
                "text": {"content": chunk},
                "annotations": {
                    "bold": bold,
                    "italic": italic,
                    "code": code,
                    "color": color,
                },
            }
            if link:
                obj["text"]["link"] = {"url": link}
            out.append(obj)

    pos = 0
    for m in INLINE_RE.finditer(text):
        if m.start() > pos:
            push(text[pos:m.start()])
        tok = m.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            push(tok[2:-2], bold=True)
        elif tok.startswith("`") and tok.endswith("`"):
            push(tok[1:-1], code=True)
        elif tok.startswith("["):
            lm = re.match(r"^\[([^\]]+)\]\((https?://[^)]+)\)$", tok)
            if lm:
                push(lm.group(1), link=lm.group(2))
            else:
                push(tok)
        pos = m.end()
    if pos < len(text):
        push(text[pos:])
    return out


def make_paragraph(text, italic=False, color="default"):
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": parse_rich_text(text, italic=italic, color=color)},
    }


def make_callout(text, icon="📌", color="gray_background"):
    return {
        "object": "block",
        "type": "callout",
        "callout": {
            "rich_text": parse_rich_text(text),
            "icon": {"type": "emoji", "emoji": icon},
            "color": color,
        },
    }


def make_table(rows):
    """将 Markdown 表格行列表转为 Notion table block。"""
    if not rows:
        return None
    width = max(len(r) for r in rows)
    children = []
    for r in rows:
        padded = r + [""] * (width - len(r))
        cells = [parse_rich_text(c.strip()) or [{"type": "text", "text": {"content": ""}}]
                 for c in padded[:width]]
        children.append({
            "object": "block",
            "type": "table_row",
            "table_row": {"cells": cells},
        })
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": True,
            "has_row_header": False,
            "children": children,
        },
    }


def md_to_blocks(md_text):
    """将 skill 产出的 Markdown 转为 Notion API Block 列表。"""
    # 剥掉首行 H1（页面标题在 properties 中）
    s = re.sub(r"\A\s*#\s+.*?\n+", "", md_text, count=1)
    # 预提取 <div class="note">...</div> 为特殊占位块
    notes = {}

    def _keep_note(m):
        key = "@@NOTE_%d@@" % len(notes)
        inner = m.group(1).strip()
        inner = re.sub(r"<br\s*/?>\s*", "\n", inner)
        inner = re.sub(r"<b>(.*?)</b>", r"**\1**", inner)
        inner = re.sub(r"<[^>]+>", "", inner)
        notes[key] = inner.strip()
        return "\n" + key + "\n"

    s = re.sub(r'<div class="note"[^>]*>(.*?)</div>', _keep_note, s, flags=re.S)
    # 行内时间戳转换为行内代码标签
    s = re.sub(r'<span class="ts">(\[[^\]]+\])</span>\s*', r"`\1` ", s)

    blocks = []
    lines = s.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line:
            continue

        # 占位说明框 -> Callout
        if line in notes:
            blocks.append(make_callout(notes[line], icon="📌", color="gray_background"))
            continue

        # 章节时间元信息
        cm = re.match(r'^<span class="chapmeta">(.*?)</span>$', line)
        if cm:
            blocks.append(make_paragraph("时间范围：" + cm.group(1).strip(), italic=True, color="gray"))
            continue

        # 分隔线
        if line in ("---", "***", "___"):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
            continue

        # 代码块
        if line.startswith("```"):
            lang = line[3:].strip() or "plain text"
            code_lines = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            blocks.append({
                "object": "block",
                "type": "code",
                "code": {
                    "rich_text": parse_rich_text("\n".join(code_lines)),
                    "language": lang if lang in ("python", "bash", "json", "markdown") else "plain text",
                },
            })
            continue

        # 表格
        if line.startswith("|") and line.endswith("|"):
            tbl_lines = [line]
            while i < len(lines) and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                tbl_lines.append(lines[i].strip())
                i += 1
            parsed_rows = []
            for tl in tbl_lines:
                cells = [c.strip() for c in tl.strip("|").split("|")]
                # 跳过 --- 分隔行
                if all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in cells if c):
                    continue
                parsed_rows.append(cells)
            # Notion 单张表建议 ≤ 90 行；超长时拆分
            for start in range(0, len(parsed_rows), 80):
                chunk = parsed_rows[start:start + 80]
                if start > 0 and parsed_rows:
                    chunk = [parsed_rows[0]] + chunk
                tb = make_table(chunk)
                if tb:
                    blocks.append(tb)
            continue

        # 标题
        hm = re.match(r"^(#{1,4})\s+(.*)$", line)
        if hm:
            lvl = min(3, len(hm.group(1)))
            htype = "heading_%d" % lvl
            blocks.append({
                "object": "block",
                "type": htype,
                htype: {"rich_text": parse_rich_text(hm.group(2).strip())},
            })
            continue

        # 引用块
        if line.startswith(">"):
            q_lines = [re.sub(r"^>\s*", "", line)]
            while i < len(lines) and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s*", "", lines[i].strip()))
                i += 1
            blocks.append({
                "object": "block",
                "type": "quote",
                "quote": {"rich_text": parse_rich_text("\n".join(q_lines))},
            })
            continue

        # 无序列表
        bm = re.match(r"^[-*+]\s+(.*)$", line)
        if bm:
            blocks.append({
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": parse_rich_text(bm.group(1).strip())},
            })
            continue

        # 有序列表
        nm = re.match(r"^\d+\.\s+(.*)$", line)
        if nm:
            blocks.append({
                "object": "block",
                "type": "numbered_list_item",
                "numbered_list_item": {"rich_text": parse_rich_text(nm.group(1).strip())},
            })
            continue

        # 普通段落（去除残余 HTML 标签）
        clean_line = re.sub(r"</?(?:div|span)[^>]*>", "", line)
        blocks.append(make_paragraph(clean_line))

    return blocks


class NotionClient:
    def __init__(self, token, no_proxy=False):
        self.s = requests.Session()
        if no_proxy:
            self.s.trust_env = False
        self.s.headers.update({
            "Authorization": "Bearer " + token,
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })

    def req(self, method, path, payload=None):
        url = API_BASE + path
        last_err = None
        for attempt in range(1, 4):
            try:
                r = self.s.request(method, url, json=payload, timeout=(15, 90))
                if r.status_code in (429, 502, 503, 504):
                    time.sleep(2 * attempt)
                    continue
                data = r.json()
                if r.status_code >= 400:
                    raise RuntimeError("Notion API %d: %s" % (r.status_code, data.get("message", data)))
                return data
            except requests.exceptions.RequestException as e:
                last_err = e
                if attempt < 3:
                    time.sleep(1.5 * attempt)
        raise last_err

    def query_by_title(self, db_id, title):
        d = self.req("POST", "/databases/%s/query" % db_id, {
            "filter": {"property": "标题", "title": {"equals": title}},
            "page_size": 5,
        })
        return d.get("results", [])

    def create_page(self, parent, properties, icon="📊", children=None):
        body = {
            "parent": parent,
            "icon": {"type": "emoji", "emoji": icon},
            "properties": properties,
        }
        if children:
            body["children"] = children[:MAX_BATCH_BLOCKS]
        page = self.req("POST", "/pages", body)
        if children and len(children) > MAX_BATCH_BLOCKS:
            self.append_blocks(page["id"], children[MAX_BATCH_BLOCKS:])
        return page

    def append_blocks(self, block_id, blocks):
        for i in range(0, len(blocks), MAX_BATCH_BLOCKS):
            batch = blocks[i:i + MAX_BATCH_BLOCKS]
            self.req("PATCH", "/blocks/%s/children" % block_id, {"children": batch})

    def list_children(self, block_id):
        out, cursor = [], None
        while True:
            q = "?page_size=100" + ("&start_cursor=" + cursor if cursor else "")
            d = self.req("GET", "/blocks/%s/children%s" % (block_id, q))
            out.extend(d.get("results", []))
            if not d.get("has_more"):
                break
            cursor = d.get("next_cursor")
        return out

    def archive_block(self, block_id):
        self.req("DELETE", "/blocks/%s" % block_id)

    def update_properties(self, page_id, properties):
        return self.req("PATCH", "/pages/%s" % page_id, {"properties": properties})


def discover_session(sess_dir):
    sess_dir = os.path.abspath(sess_dir)
    info = {
        "dir": sess_dir,
        "text_md": None,
        "logic_md": None,
        "jsons": [],
        "bvs": [],
        "date": None,
        "title": os.path.basename(sess_dir),
        "speaker": os.path.basename(os.path.dirname(sess_dir)),
        "duration_min": 0,
        "n_parts": 0,
        "n_segments": 0,
        "summary": "",
    }
    for f in sorted(glob.glob(os.path.join(sess_dir, "*.md"))):
        base = os.path.basename(f)
        if any(k in base for k in ("文字全录版", "全文整理版", "文字筛选版")):
            if not info["text_md"] or "文字全录版" in base:
                info["text_md"] = f
                info["title"] = re.sub(r"（(?:文字全录版|全文整理版|文字筛选版)）\.md$", "", base)
        elif "逻辑整理版" in base or "主播逻辑整理版" in base:
            info["logic_md"] = f

    m_date = re.match(r"^(\d{4}-\d{2}-\d{2})", info["title"])
    if m_date:
        info["date"] = m_date.group(1)

    tdir = os.path.join(sess_dir, "转写原文")
    if os.path.isdir(tdir):
        info["jsons"] = sorted(glob.glob(os.path.join(tdir, "*.json")))
        info["n_parts"] = len(info["jsons"])
        tot_ms = 0
        for j in info["jsons"]:
            for bv in re.findall(r"BV[0-9A-Za-z]{10}", os.path.basename(j)):
                if bv not in info["bvs"]:
                    info["bvs"].append(bv)
            with open(j, encoding="utf-8") as fh:
                dj = json.load(fh)
            tot_ms += int(dj.get("duration_ms", 0))
            info["n_segments"] += int(dj.get("n_segments", len(dj.get("segments", []))))
        info["duration_min"] = int(round(tot_ms / 60000.0))

    if info["logic_md"]:
        txt = open(info["logic_md"], encoding="utf-8").read()
        sm = re.search(r"\*\*一句话核心\*\*[：:]\s*(.+)", txt)
        if sm:
            info["summary"] = sm.group(1).strip()
    return info


def main():
    ap = argparse.ArgumentParser(description="将整理成品同步到 Notion《视频与访谈整理总库》")
    ap.add_argument("session_dir", help="场次目录路径")
    ap.add_argument("--conf", default=DEFAULT_CONF, help="notion.json 路径")
    ap.add_argument("--speaker", default=None, help="主讲人（默认取上级目录名）")
    ap.add_argument("--mode", default="模式 A · 直播", help="整理模式（模式 A · 直播 / 模式 B · 访谈）")
    ap.add_argument("--tags", default="A股,港股,宏观,方法论,人生经验", help="逗号分隔主题标签")
    ap.add_argument("--status", default="13项全绿", help="质检状态（13项全绿 / 12项全绿 / 11项全绿 / 有待核项 / 整理中）")
    ap.add_argument("--url", default=None, help="原片链接（默认取首个 BV 链接）")
    ap.add_argument("--summary", default=None, help="一句话要点")
    ap.add_argument("--overwrite", action="store_true", help="若库中已有同标题记录则覆盖更新")
    ap.add_argument("--dry-run", action="store_true", help="仅解析并打印同步计划，不调 API")
    ap.add_argument("--no-proxy", action="store_true", help="绕开系统代理直连 Notion")
    a = ap.parse_args()

    info = discover_session(a.session_dir)
    if not info["logic_md"] or not info["text_md"]:
        sys.exit("目录中缺少文字全录版（或文字筛选版）或逻辑整理版 .md：%s" % a.session_dir)

    speaker = a.speaker or info["speaker"]
    tags = [t.strip() for t in a.tags.split(",") if t.strip()]
    url = a.url or ("https://www.bilibili.com/video/%s/" % info["bvs"][0] if info["bvs"] else None)
    summary = a.summary or info["summary"] or info["title"]
    dur_str = "%d 分（%d 场 / %dP）" % (info["duration_min"], max(1, len(info["bvs"])), info["n_parts"])

    logic_blocks = md_to_blocks(open(info["logic_md"], encoding="utf-8").read())
    text_blocks = md_to_blocks(open(info["text_md"], encoding="utf-8").read())

    bv_links = " ＋ ".join("[%s](https://www.bilibili.com/video/%s/)" % (b, b) for b in info["bvs"]) or "本地/字幕来源"
    meta_text = (
        "**场次来源**：%s（共 %s，转写 %d 段）\n"
        "**本地归档**：`%s`"
        % (bv_links, dur_str, info["n_segments"], info["dir"])
    )
    main_blocks = [
        make_callout(meta_text, icon="📺", color="blue_background"),
        {"object": "block", "type": "table_of_contents", "table_of_contents": {"color": "default"}},
    ] + logic_blocks
    sub_blocks = [
        {"object": "block", "type": "table_of_contents", "table_of_contents": {"color": "default"}},
    ] + text_blocks

    if a.dry_run:
        print("[dry-run] 标题: %s" % info["title"])
        print("          日期: %s | 主讲人: %s | 模式: %s" % (info["date"], speaker, a.mode))
        print("          标签: %s | 时长: %s | 原片: %s" % (tags, dur_str, url))
        print("          主页面 blocks: %d | 子页面(文字全录版) blocks: %d" % (len(main_blocks), len(sub_blocks)))
        return 0

    conf = load_conf(a.conf)
    nc = NotionClient(conf["token"], no_proxy=a.no_proxy)

    props = {
        "标题": {"title": [{"text": {"content": info["title"]}}]},
        "主讲人": {"select": {"name": speaker}},
        "整理模式": {"select": {"name": a.mode}},
        "主题标签": {"multi_select": [{"name": t} for t in tags]},
        "一句话要点": {"rich_text": [{"text": {"content": summary[:1800]}}]},
        "时长与分P": {"rich_text": [{"text": {"content": dur_str}}]},
        "质检状态": {"select": {"name": a.status}},
        "本地路径": {"rich_text": [{"text": {"content": info["dir"]}}]},
    }
    if info["date"]:
        props["日期"] = {"date": {"start": info["date"]}}
    if url:
        props["原片链接"] = {"url": url}

    existing = nc.query_by_title(conf["database_id"], info["title"])
    if existing and not a.overwrite:
        print("[skip] Notion 库中已存在同标题记录：%s" % existing[0]["url"])
        print("       如需覆盖请加 --overwrite")
        return 0

    if existing and a.overwrite:
        main_page = nc.update_properties(existing[0]["id"], props)
        print("[update] 复用并更新主页面：%s" % main_page["url"])
        for ch in nc.list_children(main_page["id"]):
            nc.archive_block(ch["id"])
        nc.append_blocks(main_page["id"], main_blocks)
    else:
        main_page = nc.create_page(
            parent={"database_id": conf["database_id"]},
            properties=props,
            icon="📊",
            children=main_blocks,
        )
        print("[ok] 主页面已创建：%s（%d blocks）" % (main_page["url"], len(main_blocks)))

    sub_page = nc.create_page(
        parent={"page_id": main_page["id"]},
        properties={"title": {"title": [{"text": {"content": "文字全录版（原序无删减清稿）"}}]}},
        icon="📄",
        children=sub_blocks,
    )
    print("[ok] 子页面已创建：%s（%d blocks）" % (sub_page["url"], len(sub_blocks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
