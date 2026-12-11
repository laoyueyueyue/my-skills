# -*- coding: utf-8 -*-
"""把本地同步包按目录结构上传到飞书云空间（自建应用 tenant_access_token）。

先读 .workbuddy/feishu.json：
    {"app_id": "cli_xxx", "app_secret": "xxx", "folder_token": "fldcnXXXX"}

用法：
    python feishu_sync.py --dry-run          # 只打印计划，不写入
    python feishu_sync.py                    # 按计划上传
    python feishu_sync.py --local 同步到飞书/2026

行为：
  - 递归遍历本地目录，远端缺的文件夹自动创建，已存在的复用；
  - 同名文件默认跳过（--overwrite 则先删后传）；
  - 只增不删，远端多余文件不动。

坑：
  - 系统有 http_proxy 环境变量，飞书是国内服务，走代理会挂 → trust_env=False；
  - upload_all 单文件上限 20MB；
  - 应用必须先被加为该文件夹的协作者，否则上传会报 permission denied。
"""
import argparse
import json
import mimetypes
import os
import sys
import time

import requests

BASE = "https://open.feishu.cn/open-apis"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONF = os.path.join(HERE, ".workbuddy", "feishu.json")


def load_conf(path):
    if not os.path.exists(path):
        sys.exit("缺少配置文件：%s\n"
                 "内容形如 {\"app_id\":\"cli_xxx\",\"app_secret\":\"xxx\",\"folder_token\":\"fldcnXXXX\"}"
                 % path)
    c = json.load(open(path, encoding="utf-8"))
    for k in ("app_id", "app_secret", "folder_token"):
        if not c.get(k):
            sys.exit("配置缺少字段：%s" % k)
    # 从「复制链接」粘过来的 token 常带 ?from=from_copylink 之类后缀，剥掉
    c["folder_token"] = c["folder_token"].split("?")[0].strip().rstrip("/")
    return c


class Feishu:
    def __init__(self, app_id, app_secret):
        self.s = requests.Session()
        self.s.trust_env = False          # 绕开系统代理，飞书走直连
        self.s.timeout = (10, 120)
        self.s.headers["Connection"] = "close"  # 避免长连接被飞书网关重置 (WinError 10054)
        d = self._req("POST", BASE + "/auth/v3/tenant_access_token/internal",
                      json={"app_id": app_id, "app_secret": app_secret})
        if d.get("code") != 0:
            sys.exit("取 token 失败：%s" % d)
        self.token = d["tenant_access_token"]
        self.s.headers["Authorization"] = "Bearer " + self.token
        self.expire_at = time.time() + d.get("expire", 7200) - 120

    def _req(self, method, url, **kwargs):
        last_err = None
        for attempt in range(1, 5):
            try:
                return self.s.request(method, url, **kwargs).json()
            except requests.exceptions.RequestException as e:
                last_err = e
                if attempt < 4:
                    time.sleep(1.2 * attempt)
        raise last_err

    def _renew(self, conf):
        if time.time() > self.expire_at:
            self.__init__(conf["app_id"], conf["app_secret"])

    def list_files(self, folder_token):
        """返回 {name: {token, type}}，一次取满（归档场景文件很少）"""
        out, page = {}, None
        while True:
            params = {"folder_token": folder_token, "page_size": 200}
            if page:
                params["page_token"] = page
            d = self._req("GET", BASE + "/drive/v1/files", params=params)
            if d.get("code") != 0:
                raise RuntimeError("列文件失败：%s" % d)
            for f in d["data"].get("files", []):
                out[f["name"]] = {"token": f["token"], "type": f["type"]}
            if not d["data"].get("has_more"):
                break
            page = d["data"].get("next_page_token")
        return out

    def mkdir(self, name, parent):
        d = self._req("POST", BASE + "/drive/v1/files/create_folder",
                      json={"name": name, "folder_token": parent})
        if d.get("code") != 0:
            raise RuntimeError("建文件夹失败 %s：%s" % (name, d))
        return d["data"]["token"]

    def remove(self, token, typ="file"):
        d = self._req("DELETE", BASE + "/drive/v1/files/%s" % token,
                      params={"type": typ})
        if d.get("code") != 0:
            raise RuntimeError("删除失败 %s：%s" % (token, d))

    def upload(self, path, parent):
        name = os.path.basename(path)
        size = os.path.getsize(path)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        last_err = None
        for attempt in range(1, 5):
            try:
                with open(path, "rb") as fh:
                    d = self.s.post(
                        BASE + "/drive/v1/files/upload_all",
                        data={"file_name": name, "parent_type": "explorer",
                              "parent_node": parent, "size": str(size)},
                        files={"file": (name, fh, mime)},
                    ).json()
                if d.get("code") != 0:
                    raise RuntimeError("上传失败 %s：%s" % (name, d))
                return d["data"]["file_token"]
            except requests.exceptions.RequestException as e:
                last_err = e
                if attempt < 4:
                    time.sleep(1.5 * attempt)
        raise last_err


def walk(local):
    """按目录顺序产出 (相对路径, 类型, 绝对路径)，先目录后文件"""
    for root, dirs, files in os.walk(local):
        dirs.sort()
        for d in dirs:
            yield os.path.relpath(os.path.join(root, d), local), "dir", None
        for f in sorted(files):
            if f.startswith(".") or f.startswith("~$"):
                continue
            yield os.path.relpath(os.path.join(root, f), local), "file", \
                os.path.join(root, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", default=os.path.join(HERE, "同步到飞书"),
                    help="本地根目录，默认 同步到飞书/")
    ap.add_argument("--conf", default=CONF)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--overwrite", action="store_true", help="同名文件先删后传")
    ap.add_argument("--only", default=None, help="只同步名字含该关键字的子目录")
    args = ap.parse_args()

    conf = load_conf(args.conf)
    if not os.path.isdir(args.local):
        sys.exit("本地目录不存在：%s" % args.local)

    fs = None if args.dry_run else Feishu(conf["app_id"], conf["app_secret"])
    if not args.dry_run:
        print("已连接，根文件夹 token=%s" % conf["folder_token"])

    # 远端目录缓存：相对路径 -> folder_token
    cache = {"": conf["folder_token"]}
    remote_cache = {}
    plan_dirs, plan_files = [], []

    for rel, kind, full in walk(args.local):
        if args.only and args.only not in rel:
            continue
        if kind == "dir":
            plan_dirs.append(rel)
        else:
            plan_files.append(rel)

    print("\n计划：%d 个文件夹 / %d 个文件" % (len(plan_dirs), len(plan_files)))

    def ensure_dir(rel):
        if rel in cache:
            return cache[rel]
        parent_rel = os.path.dirname(rel)
        parent = ensure_dir(parent_rel) if parent_rel else conf["folder_token"]
        name = os.path.basename(rel)
        if parent not in remote_cache:
            remote_cache[parent] = fs.list_files(parent)
        existing = remote_cache[parent].get(name)
        if existing and existing["type"] == "folder":
            cache[rel] = existing["token"]
            print("  复用目录  %s" % rel)
        else:
            cache[rel] = fs.mkdir(name, parent)
            remote_cache[parent][name] = {"token": cache[rel], "type": "folder"}
            print("  新建目录  %s" % rel)
        return cache[rel]

    done = skipped = 0
    for rel in plan_dirs:
        if args.dry_run:
            print("  [dir ] %s" % rel)
            continue
        ensure_dir(rel)

    for rel in plan_files:
        full = os.path.join(args.local, rel)
        size = os.path.getsize(full)
        if args.dry_run:
            print("  [file] %s  (%.1f KB)" % (rel, size / 1024))
            continue
        parent_rel = os.path.dirname(rel)
        parent = ensure_dir(parent_rel) if parent_rel else conf["folder_token"]
        name = os.path.basename(rel)
        if parent not in remote_cache:
            remote_cache[parent] = fs.list_files(parent)
        existing = remote_cache[parent].get(name)
        if existing and existing["type"] == "file":
            if not args.overwrite:
                print("  跳过      %s（已存在）" % rel)
                skipped += 1
                continue
            fs.remove(existing["token"], "file")
            print("  覆盖      %s" % rel)
        else:
            print("  上传      %s  (%.1f KB)" % (rel, size / 1024))
        tok = fs.upload(full, parent)
        remote_cache[parent][name] = {"token": tok, "type": "file"}
        done += 1

    if args.dry_run:
        print("\n[dry-run] 未写入任何内容")
    else:
        print("\n完成：上传 %d，跳过 %d" % (done, skipped))


if __name__ == "__main__":
    main()
