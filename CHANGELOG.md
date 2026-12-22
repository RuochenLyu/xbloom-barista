# 变更日志 (`CHANGELOG.md`)

本文件遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范与语义化版本（Semantic Versioning）。

## [0.2.0] - 2026-12-22

### 新增
- **中英文双语架构（默认简体中文）**：新增 `i18n.py` 轻量双语引擎，支持 `--lang zh|en`、`XBAR_LANG` 与 `~/.xbloom-barista/config.toml` 的 `language` 配置项；`doctor`、`refine`、配方校验、知识库检索与文档全面提供中文默认 + 英文镜像。
- **开源冲煮方案数据体系**：新增 `knowledge/recipes/` 精选冲煮方案库（6 套经典技法/产区方案：4:6 五段式、耶加雪菲水洗、肯尼亚 SL28、巴拿马瑰夏 120 RPM、哥伦比亚粉红波旁、V60 日式急冷冰手冲），并将 `knowledge/archetypes/` 扩展至 10 套通用起点原型（新增 V60、低因豆、外置磨豆机免研磨 `8004`、官方 xPod）。
- **数据 Schema 与贡献规范**：新增 `knowledge/SCHEMA.md`、`knowledge/schemas/recipe.schema.json`（CI 防漂移校验）、`CONTRIBUTING.md`、`SECURITY.md` 与 GitHub Issue/PR 模板。
- **实时遥测监听与知识库浏览命令**：补齐 `xbar device watch`（对应真机验收 H2）、`xbar kb list`、`xbar kb recipes`、`xbar --version` 及 MCP 工具 `kb_list_recipes`。
- **Wheel 打包与架构隔离测试**：支持在非可编辑安装中内置 `knowledge/` 数据，新增静态 AST 测试强制守护协议层导入隔离不变量。

### 修复
- 将 `.hypothesis/` 加入 `.gitignore`，避免属性测试本地缓存污染工作区。
- 修正 `knowledge/devices/studio-j15.yaml` 中的双语结构并对齐 CI `ruff format --check` 与增强 lint 规则。

## [0.1.0] - 2026-12-22

### 新增
- 初始化 `xbloom-barista` 核心架构：`xbar` CLI、可选 `xbar-mcp` stdio Server、四层离线校验与 `float32` 研磨提交门、独立线帧审查与禁令防火墙、敌意固件模拟器 `SimTransport`、`ReplayTransport`、`BleakTransport`、文件优先冲煮日志与单变量品鉴微调引擎、基础咖啡知识库与 Agent Skill。
