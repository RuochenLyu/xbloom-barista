# Changelog

遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与语义化版本规范。

## [0.3.0] - 2026-12-23

### Added
- **可选遥控开冲与后台监听**：在仓外 `config.toml` 显式设置 `allow_remote_start = true`（默认 `false`）后，支持 `xbar brew start` / MCP `brew_start` 发送 `8002`、后台监听、15 分钟防重复、`brew stop` 急停信号，以及电脑重启中断识别与 `brew result --confirm-finished` 结单。
- **1:1 手冲结果卡（SVG/PNG）**：冲煮完成后自动生成 1080×1080 极简结果卡（支持 `xbar journal card` 与 `--lang en`），按真实遥测绘制注水节奏条与尾段滴滤线，诚实区分中断/热水/模拟状态。
- **3 步 AI 咖啡师闭环**：`xbar context` 支持 `--goal` / `--dose` / `--iced` 直接输出已校验 `plan.recipe_path`（默认精简输出，`--verbose` 展开），兼容常见豆袋字段别名；`SKILL.md` 明确静默等待与克制微调边界。
- **方案库扩充至 60 套（10 原型 + 50 精选）**：全量补齐双语 `method_name`，新增经典流派、冠军思路适配与高频日常方案（Hoffmann 五脉冲 & 大杯冰冲、Hedrick 1-2-1、Rao 22g 两段、April 12g 小杯、彭近洋 2025 高低温三段、Wölfl 2024 恒温后重四段、杜嘉宁 2019 免闷蒸快冲、粕谷哲降温思路、Disuanco 轻旁路与松屋式浓缩手动兑水、深烘低苦冰三段、1:16 三/五段、1:15 三段、厌氧水洗控温、巴西中深烘、中美洲水洗、Omni 1:11 冰四段）。

### Fixed & Verified
- 在真实 **xBloom Studio J15 (`V12.0D.500`)** 上完成连接、推送、手动开始、一键开冲、遥测监听与结果卡实测（`brew stop` 40519 与三槽预设仍待实机验证）。
- 修复冷唤醒过渡态误拒、精确计算实际冲煮时长并剔除尾部等待帧、优化中文卡片换行排版。

## [0.2.0] - 2026-12-22

### Added
- 中英文双语架构（默认 `zh`，支持 `--lang en` / `XBAR_LANG` / `config.toml`）与双语文档镜像。
- 精选冲煮方案库扩展至 41 套（10 原型 + 31 精选）及 `knowledge/CATALOG.md`、`knowledge/schemas/recipe.schema.json`。
- 免登录实时检索与导入 2,000+ 官方/社区配方（`xbar community search/show/import`），新增 `xbar device watch`、`xbar kb export`、`xbar trace sanitize`、`xbar doctor --redact` 及 `mcp 2.x` 兼容。

### Fixed
- 加固 BLE 防火墙（永久拦截 `40524`）、`MachineInfo` 回读与 `8017` 自动卸除、水箱 500 mL 双确认、三槽部分失败上报与严格 `E_CONFIG` 报错。
- 补齐 L4 独立反解检查、有界缩放、`JournalStore` 原子写入与相对路径可重建 SQLite 索引、两阶段豆性优先推荐与单变量微调引擎。

## [0.1.0] - 2026-12-22

### Added
- 初始版本：`xbar` CLI、`xbar-mcp` stdio Server、四层离线硬件校验与 `float32` 提交门、独立线帧审查与防火墙、`SimTransport`/`ReplayTransport`/`BleakTransport`、文件优先冲煮日志、基础咖啡知识库与 Agent Skill。
