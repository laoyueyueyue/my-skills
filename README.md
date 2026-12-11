# my-skills

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)

> **English Overview** | [中文文档](#中文文档)
>
> **my-skills** is an open-source collection of reusable AI agent skills, structured prompt specifications, and Python automation/quality-assurance scripts.
>
> - **live-transcript-notes-v2 (`v3.2.0`)**: A lossless long-form video, interview, and livestream transcript processing toolkit. It produces dual PDF outputs (verbatim transcript & logically structured notes) plus an annotatable Excel workbook, backed by 13 automated hard-gate QA validation scripts and optional Notion / Feishu cloud sync scripts (all credentials are loaded externally via `--conf` or environment variables).
>
> Licensed under the [MIT License](./LICENSE).

---

<a id="中文文档"></a>

## 中文文档

个人 AI Agent Skills 集合仓库，持续沉淀可复用的自动化工作流、提示词规范与配套质检脚本。

## Skills 目录

| Skill | 当前版本 | 简介 | 入口文档 |
|---|---|---|---|
| **live-transcript-notes-v2** | `v3.2.0` | 长视频 / 访谈 / 直播口语素材无损收集与逻辑归纳工具集：产出「文字全录版」「逻辑整理版」双 PDF 与可批注 Excel，内置 13 项硬门禁质检脚本及 Notion / 飞书同步脚本（全观点零筛选、不做对错判断）。 | [SKILL.md](./live-transcript-notes-v2/SKILL.md) |

## 目录结构

```text
my-skills/
├── README.md
├── .gitignore
└── live-transcript-notes-v2/
    ├── SKILL.md           # 核心规则、流程与命令入口
    ├── knowledge/         # 专名术语表
    ├── profiles/          # 场景配置（直播 / 通用访谈）
    ├── references/        # 细则规范、同步文档与版本变更史
    └── scripts/           # 切块、质检门禁、PDF/Excel 导出与云端同步脚本
```

## 本地配置说明

涉及外部服务同步（如 Notion、飞书）的脚本不会在仓库中存放真实凭证，请在本地工作区自行创建对应配置并通过 `--conf` 参数或环境变量指定：

- **Notion 同步**：参考 [sync-notion.md](./live-transcript-notes-v2/references/sync-notion.md)，通过 `--conf` 或环境变量 `NOTION_CONF` / `NOTION_DATABASE_ID` 配置。
- **飞书同步**：参考 [sync-feishu.md](./live-transcript-notes-v2/references/sync-feishu.md)，通过 `--conf` 指定本地 `feishu.json`。

## License

This project is licensed under the [MIT License](./LICENSE).
