# Changelog

遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与语义化版本规范。

## [Unreleased]

### Added
- **大模型优先咖啡师决策引擎（LLM-first Barista）**：
  - 新增 `xbar context --menu`（MCP `get_brew_context(menu=True)`）：仅按物理兼容性过滤，向大模型完整展示全部兼容流派（如 Omni 44 套热/冰方案），并聚合参数级同批历史 `cups`、可靠基线 `baseline.brew`、同名跨批次 `other_batches`、含未打分原话的跨豆 `taste_notes` 与 `recent_brews`，严格封顶 `<= 10 KiB` 最终 JSON 输出。
  - 新增 `xbar brew plan --request -`（MCP `brew_plan`）与统一 `--request` / `--plan` 执行入口：支持 `base + set`（含单段 `at` 覆写、整温平移 `temp_shift` 与非 15g 基底防误冲保护）及完整自创 `recipe`，冻结 24 小时有效、防篡改的不可变 `plan_id`。
  - 新增外科手术式 `±2 mL` float32 提交门求解器（超差或双显式冲突不静默改写，报 `E_RECIPE_INCONSISTENT` 并附可编译 `keep_pours`/`keep_ratio` 修复建议）与 6 项前哨软护栏（`E_NEEDS_REASON`），以及 `intent: explore` 结构新颖度校验。
- **Pro / 预制（Auto）模式全自动切换**：新增 `xbar device mode pro|auto`（`11511`，已在 J15 `V12.0D.500` 实机验证）及 `config.toml` 的 `auto_switch_pro` / `post_brew_mode` 配置，冲前自动切 Pro、冲完自动切回预制或原模式，同时显著缩短启动握手耗时。
- **内联结果卡、单 PNG 缓存与连续冲煮体验**：新增 `xbar journal card --embed-html`（零外链轻量 HTML 对话内联展示）、`xbar data clean` 与 `max_cached_cards` 自动清理、冲完低水量提示 `water_enough_at_end`，以及连续冲煮阻塞项合并上报。

### Changed & Removed
- **彻底剥离 Python 咖啡语义硬编码**：移除旧版两阶段关键词打分器（`recommend_recipes`、`build_agent_context`、`brew start --bean-file`）、硬编码调参处方（`xbar refine` / MCP `suggest_refinement`）、死字段 `RecipeSuitability`、以及中英文处理法/产区/风味同义词映射表；知识库检索改为无词表中文二字分词，豆档去重改为纯文本 `name + roaster[+ roast_date]` 匹配并支持 `fork: true` 与 `W_BEAN_PROCESS_DIFFERS` 提示，结果卡原样展示豆袋产地与处理法、仅按封闭 `RoastLevel` 枚举定色并修复免闷蒸首段标签。

### Fixed & Hardened
- **防重、冰门禁与并发写加固**：`physical_recipe_hash` 仅针对蓝牙动作（不受改名、改备注或改杯底冰量影响），`--no-log` 增补短期设备锁防重账本，`--again` 严禁绕过未决 `unknown` 杯；冰手冲确认统一收口为 `brew start --ice-ready` 顶层参数；新增跨进程单杯文件锁（`brew_record_lock`）与 `save_brew_preserving_tasting()`，避免后台收尾与品鉴反馈并发丢更新，并支持多行反馈幂等追加与只传 `--overall` 保留既有缺陷。
- **跨杯水量隔离与隐私保护**：隔离跨杯 `40523` 出水量峰值，防止前杯 IDLE 残留污染下一杯中止记录；`journal feedback` 不再回显设备序列号；修复 `SKILL.md` 缺陷枚举 `weak` → `watery`。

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
