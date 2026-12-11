# B 站取源、风控排查与多场合并规范

> 仅当素材来源为 **B 站视频 / 直播回放** 时阅读本文件。本地视频、已有字幕或非 B 站来源跳过本文件。

---

## 一、多数据源隔离规范（不同主讲人线路不混用）

建议在本地工作区维护一份自己的数据源对照表（**勿将具体搬运号或个人追更清单提交到公开仓库**），严格区分不同主讲人线路：

| 线路 | UP 主 / 搬运号 | mid | 说明 |
|---|---|---|---|
| `<主讲人 A（主线）>` | `<主线账号名>` | `<UP 主 mid>` | 优先检索此号确认更新 |
| `<主讲人 A（备用）>` | `<备用账号名>` | `<UP 主 mid>` | 主线缺失时补充核查 |
| `<主讲人 B>` | `<独立账号名>` | `<UP 主 mid>` | 独立线路，切勿与主讲人 A 混用 |

**铁律**：每次整理前**单独调用 API 核实 UP 主名字、mid、BV 号、分 P 数与总时长**，绝不凭上一场的记忆沿用。

---

## 二、Cookie 风控排查与最小更新法

| 接口 | 需要登录 | 过期后表现 |
|---|---|---|
| `x/web-interface/view`（单个 BV） | 否 | 正常，仍可查时长与分 P |
| `x/space/wbi/arc/search`（投稿列表） | **是** | 412 → 352 → -799 |
| `x/polymer/web-dynamic/v1/feed/space`（动态） | 是 | 返回风控 HTML |
| `x/polymer/web-space/seasons_series_list`（合集） | 否 | 仅含合集内老视频，不能用来判断当日更新 |

**一键诊断**（出现 412 后立刻停手，不要反复重试，越试风控窗口越长）：
```bash
curl -s --noproxy '*' -A "$UA" -e "https://www.bilibili.com" \
  -b _tmp/bili_cookie.txt "https://api.bilibili.com/x/web-interface/nav"
# 若返回 isLogin:false → 立即让用户更新 SESSDATA
```

**更新 Cookie 最小做法**（Netscape 格式单行写入 `_tmp/bili_cookie.txt`）：
```text
.bilibili.com	TRUE	/	FALSE	0	SESSDATA	<粘贴值>
```

---

## 三、查分 P、防漏抓与音轨下载

1. **防搬运号补 P 铁律（不抓当天）**：
   - 搬运号常在发布后陆续追加分 P（曾有 2P 变 4P 少抓 33 分钟的事故）。
   - **至少等最后一场结束后 90 分钟或隔天再抓**；若末 P 时长 `≥ 29 分钟` 要高度警惕还会补 P。
   - 交付前再查一次 API 核对 `duration` 与 `len(pages)`。
2. **先查分 P 再下载音轨**（yt-dlp 默认只下 P1）：
   ```bash
   curl -s --noproxy '*' -A "Mozilla/5.0 ... Chrome/126" -e "https://www.bilibili.com" \
     "https://api.bilibili.com/x/web-interface/view?bvid=<BV>" | python -c "
   import json,sys
   d=json.load(sys.stdin)['data']
   print('UP:', d['owner']['name'], d['owner']['mid'], '| 总时长:', d['duration'], '| 分P数:', len(d['pages']))
   for p in d['pages']: print('  P%d'%p['page'], p['part'], p['duration'], '秒')
   "
   ```
   ```bash
   # 下载 190k 音频（30280）并转 16k 单声道 WAV；多 P 时逐 P 指定 ?p=2 ...
   python -m yt_dlp --proxy "" -f 30280 -o "src_audio.%(ext)s" "https://www.bilibili.com/video/<BV>/"
   ffmpeg -y -i src_audio.m4a -ar 16000 -ac 1 -c:a pcm_s16le asr16k.wav
   ```
3. **批量处理用 Python，不用 bash 字符串切片**：m4a 直接 `ffmpeg -f concat` 易因编码不一致失败，务必先把每个分片单独转为 `16k mono wav` 后再拼接，或分别转写后用合并脚本对齐时间轴。

---

## 四、一天一份合并铁律

- **同一天不论播几场、断档几次，最终只合并成一份**（目录与 PDF 名仅含日期，不加「上午/晚间」）；跨零点播次归入开播那一天。
- **合并操作规范**：
  1. 后续场次的所有 `<span class="ts">` 与 `<span class="chapmeta">` 统一加上前序累计秒数偏移；
  2. 场间插入：`（── 断档 ── 上一部分下播，此处中断 X 小时，下一部分重新开播）`；
  3. **分场标识禁止使用 `# 第一部分`（避免文内出现一级标题导致 `md2pdf` 目录吞章）**，改用加粗分隔提示或纳入 `## ` 二级章编号连续重排；
  4. 文首说明框写清各场时段、合并时间轴、断档多久；
  5. 附录只保留一份，把后续场次独有数字补进同一张数字台账；
  6. 原稿 `.md` 与 `.xlsx` 段数必须严格等于各段 json `segments` 之和。
