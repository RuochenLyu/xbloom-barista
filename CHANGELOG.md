# 变更日志 (`CHANGELOG.md`)

本文件遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范与语义化版本（Semantic Versioning）。

## [0.2.0] - 2026-12-22

### 新增
- **中英文双语架构（默认简体中文）**：新增 `i18n.py` 轻量双语引擎，支持 `--lang zh|en`、`XBAR_LANG` 与 `~/.xbloom-barista/config.toml` 的 `language` 配置项；`doctor`、`refine`、配方校验、知识库检索与文档全面提供中文默认 + 英文镜像。
- **大规模开源冲煮方案库（41 套 CI 校验方案）**：
  - 将 `knowledge/recipes/` 按 `methods/`（12 套）、`origins/`（10 套）、`iced/`（5 套）、`drippers/`（4 套）系统归档至 **31 套精选方案**，覆盖 1:17 五段式（均衡/粗磨甜感/120 RPM 清澈/V60/埃塞日晒/巴拿马瑰夏）、热门 1:12 & 1:10 冰咖啡五段式、Samo Bloom 低温闷蒸、4:6 酸/甜变体、1:18 北欧六段、1:14 快速二段、渗透流、18g 碳酸浸渍与 24g 双人分享壶；
  - `knowledge/archetypes/` 扩展至 **10 套通用起点原型**（新增 V60、低因豆、外置磨豆机免研磨 `8004`、官方 xPod）；
  - 新增双语总览索引 `knowledge/CATALOG.md` 与基于真实 xBloom Studio 官方统计更新的 CoT 选型矩阵。
- **实时社区配方导入与个人偏好推荐**：修复 `xbar community search` 上游接口兼容性，新增 `xbar community show` / `xbar community import`（免登录导入 xBloom 2,000+ 官方/社区配方并自动转换校验）与 `config.toml` 的 `preferred_ratio` / `preferred_pours` 偏好加权推荐。
- **数据 Schema 与开源治理规范**：新增 `knowledge/SCHEMA.md`、`knowledge/schemas/recipe.schema.json`（CI 防漂移校验）、`CONTRIBUTING.md`、`SECURITY.md`、`docs/hardware-verification.md` 与 GitHub Issue/PR 模板。
- **实时遥测监听与筛选命令**：补齐 `xbar device watch`（对应 H2 验收）、`xbar kb list`、`xbar kb recipes --group/--ratio/--pours/--dripper/--tag`、`xbar --version` 及 MCP `kb_list_recipes` / `community_search` / `community_get_recipe`。
- **Wheel 打包与架构隔离测试**：支持非可编辑安装内置 `knowledge/` 数据，新增静态 AST 测试强制守护协议层导入隔离不变量。

### 修复
- 修复 `BleakTransport` 异步通知任务引用防 GC 隐患，并将 `.hypothesis/` 加入 `.gitignore`。
- 简化文档结构，统一离线模拟（`sim`）与蓝牙真机（`ble`）连接与验收说明（`docs/hardware-verification.md`）。

## [0.1.0] - 2026-12-22

### 新增
- 初始化 `xbloom-barista` 核心架构：`xbar` CLI、可选 `xbar-mcp` stdio Server、四层离线校验与 `float32` 研磨提交门、独立线帧审查与禁令防火墙、敌意固件模拟器 `SimTransport`、`ReplayTransport`、`BleakTransport`、文件优先冲煮日志与单变量品鉴微调引擎、基础咖啡知识库与 Agent Skill。
