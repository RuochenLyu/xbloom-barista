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
- **安全状态机与 BLE 会话全面加固**：
  - 防火墙新增拦截 `40524`（`CMD_BREW_RESUME`）及非出站帧方向校验；
  - 严格 `MachineInfo` 序号等待与 `slots=True` 状态机，修复 `firmware_version` 命名错位与 `no-machine-info`/`truncated-machine-info`/`busy-brewing`/`fault-active`/`low-water-mid-load` 边界拦截；
  - `plumbed` 水源超 500 mL 须配置与机器双确认；研磨回读失败自动下发 `8017` 卸除配方；`load_recipe` 直接消费已验证 `CommandPlan` 字节避免二次编码漂移；
  - `brew load --watch` 精确区分上膛状态与冲煮终态并分离日志持久化/断连告警；三槽预设部分失败显式抛出 `E_PRESET_PARTIAL_SYNC`；
  - `BleakTransport` 支持多设备消歧、GATT 特征校验、动态 MTU 核验、断连回调与 `bleak-retry-connector`。
- **L4 线帧审查、配置与存储安全**：
  - L4 独立校验补齐 `ratio_byte`、`agitate_before/after`、次段 `RPM=0`、`8104` 称重范围及 `11510` 槽位标志位（`0x10` scale / `0x02`/`0x04` grinder）；
  - 修复 `allocate_pour_volumes()` 有界分配与 `scale_recipe()` 240 mL 越界及版本不可变性；
  - 损坏/非法 `config.toml` 严格返回 `E_CONFIG`（退出码 `8`），不再静默回退 `sim`；
  - `JournalStore` 实施路径穿越防护、原子写文件、相对路径可迁移 SQLite 索引、自动修复与原子 `reindex()`。
- **知识库检索、双阶段推荐、社区转换与品鉴微调**：
  - `kb show` / `kb export` 支持所有 41 套配方 YAML `id`；新增中文咖啡分词与两阶段豆性优先推荐引擎（深烘/冰萃/xPod/低因硬隔离与防子串误匹配）；
  - 社区配方导入拒绝缺失水量/水温、超过 9 段或非 Studio 机型，透明记录全部转换说明；
  - `suggest_refinement` 支持 `channeling` 诊断、高分锁定基准、无零变化建议及免研磨 `RT`/`95°C`/`BP` 边界处理。
- **CLI、MCP、脱敏与 CI 增强**：
  - 新增 `xbar kb export`、`xbar trace sanitize`（重算有效 CRC16）、`xbar doctor --redact`、`py.typed`、`CODE_OF_CONDUCT.md` 及 MCP `kb_show`/`bean_add` 统一结构化错误封装；
  - CI 增加 macOS Runner、MCP 契约测试与独立非可编辑 Wheel 安装冒烟验证。
- 修复 `BleakTransport` 异步通知任务引用防 GC 隐患，并将 `.hypothesis/` 加入 `.gitignore`。
- 简化文档结构，统一离线模拟（`sim`）与蓝牙真机（`ble`）连接与验收说明（`docs/hardware-verification.md`）。

## [0.1.0] - 2026-12-22

### 新增
- 初始化 `xbloom-barista` 核心架构：`xbar` CLI、可选 `xbar-mcp` stdio Server、四层离线校验与 `float32` 研磨提交门、独立线帧审查与禁令防火墙、敌意固件模拟器 `SimTransport`、`ReplayTransport`、`BleakTransport`、文件优先冲煮日志与单变量品鉴微调引擎、基础咖啡知识库与 Agent Skill。
