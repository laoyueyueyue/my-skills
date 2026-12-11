# Notion 知识库归档同步规范

> 适用场景：通过已挂载的 **`notion_notion` MCP Server**，将整理成品同步到 Notion 知识库，便于手机/电脑快读、跨期检索、划线批注与按主讲人/主题筛选。
> 本地 `<本地归档根目录>/` 保存完整离线归档包（双 PDF + Excel + 原稿 + 转写原文），Notion 负责高频阅读与检索层。

---

## 一、Notion 数据库结构：《视频与访谈整理总库》

建议在 Notion 工作区维护一个统一数据库（首次使用时创建，后续把 `database_id` / `data_source_id` 记录到本文件下方配置区，避免重复建库）：

| 字段名 | 类型 | 示例 / 说明 |
|---|---|---|
| `标题` | `TITLE` | `2026-12-08 一句话问题-关键内容`（与本地目录名一致） |
| `日期` | `DATE` | `2026-12-08` |
| `主讲人` | `SELECT` | `主讲人 A` / `主讲人 B` / `人物专访` / `播客对谈` … |
| `整理模式` | `SELECT` | `模式 A · 直播` / `模式 B · 访谈` |
| `主题标签` | `MULTI_SELECT` | `宏观` / `行业研究` / `商业复盘` / `人生经验` / `方法论` … |
| `一句话要点` | `RICH_TEXT` | 2–4 个核心判断（带数字），列表视图一眼看清 |
| `原片链接` | `URL` | B 站 / YouTube / 播客原视频链接 |
| `时长与分P` | `RICH_TEXT` | 如 `158 分（2场 / 6P）` |
| `质检状态` | `SELECT` | `✅ 13项全绿` / `⚠ 有待核项` |
| `本地路径` | `RICH_TEXT` | `<本地归档根目录>/<主讲人>/YYYY-MM-DD ...` |

### 目标库配置（本地配置，勿提交至公开仓库）
- **Workspace**：`<你的 Notion Workspace>`
- **Database ID**：`<YOUR_NOTION_DATABASE_ID>`（写入本地 `notion.json` 或环境变量 `NOTION_DATABASE_ID`）
- **Data Source（MCP 可选）**：`collection://<YOUR_COLLECTION_UUID>`

---

## 二、分层页面布局（避免几万字单页卡顿）

每条数据库记录采用「主页面 + 子页面」两层结构：

1. **主页面（最高频阅读层）**：
   - 顶部 Callout 元数据卡：片源、BV/视频号、各分 P 时段表、原片链接、本地归档目录路径。
   - **1 分钟速览导读**（一句话核心 + 核心结论表 + 关键数字 + 分时段议题导航）。
   - **完整「逻辑整理版」正文**（按推理/议题重组、5%–20% 原话锚点、数字台账、未决口子）。
2. **子页面（挂在主页面下）：`文字全录版（原序无删减清稿）`**
   - 单独页面存放完整无删减原序清稿，既不拖慢主页面加载速度，又可被 Notion 全局搜索（`Ctrl+K`）精准命中每一句原话（脚本同时向后兼容历史 `文字筛选版`）。
   - 同步前将 HTML 标签（`<span class="ts">[HH:MM:SS]</span>`、`<span class="chapmeta">...</span>`、`<div class="note">`）转换为干净的 Notion Markdown（如 `` `[HH:MM:SS]` ``、斜体时间段、Callout 块），避免裸 HTML 标签影响阅读。

---

## 三、通过本地脚本 `scripts/notion_sync.py` 同步（推荐，最稳定）

直连 Notion 官方 REST API（`https://api.notion.com/v1`），不受对话模型或 MCP 嵌套参数限制，自动按 85 block 分批写入万字长文，并支持 `--overwrite` 防重覆盖。

### 一次性配置（只需做一次）
1. 打开 https://www.notion.so/profile/integrations → 点 **New integration**，类型选 **Internal**，关联你的目标 Notion Workspace，保存后复制 **Internal Integration Secret**（形如 `ntn_xxx`）。
2. 打开你的 Notion 数据库《视频与访谈整理总库》 → 右上角 `...` → **Connections** → 勾选刚才新建的 Integration。
3. 将 Token 与 `database_id` 写入本地配置文件（如 `<本地归档根目录>/.workbuddy/notion.json`，可通过 `--conf` 或环境变量 `NOTION_CONF` 指定）：
   ```json
   {
     "token": "ntn_你的IntegrationToken",
     "database_id": "<你的DatabaseID或数据库链接>"
   }
   ```

### 同步命令
```bash
python scripts/notion_sync.py "<场次目录>" --conf "<path/to/notion.json>" --dry-run
python scripts/notion_sync.py "<场次目录>" --conf "<path/to/notion.json>"
python scripts/notion_sync.py "<场次目录>" --conf "<path/to/notion.json>" --overwrite
```

- **代理说明**：Notion 为海外服务，脚本默认沿用系统代理；如需直连可加 `--no-proxy`。
- **回传验证**：脚本执行完毕会直接打印创建/更新后的主页面 URL 与子页面 URL。
