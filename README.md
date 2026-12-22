# xBloom AI 咖啡师 (`xbloom-barista`)

简体中文 | [English](README.en.md)

> 面向 **xBloom Studio (J15)** 手冲咖啡机的非官方、安全优先 CLI、蓝牙（BLE）仅上膛控制器、双语咖啡知识库与精选冲煮方案库、可选 MCP Server 与 Agent Skill。  
> 本项目与 xBloom 官方无隶属或背书关系。

## 核心能力

专为 **拍豆袋照片 → AI 萃取推理 → 四层硬件校验 → 本地蓝牙仅上膛 → 机身物理确认冲煮 → 品鉴反馈单变量迭代** 闭环而设计：

1. **识豆建档**：用手机拍摄咖啡豆袋照片并告知偏好风味，Agent 通过内置 Agent Skill（[SKILL.md](.agents/skills/xbloom-barista/SKILL.md)）提取产区、处理法、烘焙度、烘焙日期与风味描述，并自动计算动态养豆天数。
2. **知识库与方案检索**：结合随仓库维护的中英文双语 **咖啡知识库与精选冲煮方案库**（[`knowledge/`](knowledge/README.md)，含 10 套通用原型 + 31 套按技法/产区/冰萃/滤杯分类的精选方案，详见 [CATALOG.md](knowledge/CATALOG.md)）、免登录实时检索与导入 **2,000+ xBloom 公开官方/社区配方**（`xbar community search/show/import`），以及个人 **冲煮日志与偏好设置**（`XBAR_HOME`，支持 `preferred_ratio` / `preferred_pours`）生成定制配方。
3. **四层确定性硬件校验**：`xbar` 强制执行 L1–L4 校验，包括固件 **`float32` 研磨提交门（防静默沿用旧研磨刻度）**、离散温度域（`RT` / `40–95 °C` / `BP`，拒绝 `96`/`97`）、流速（`3.0–3.5 mL/s`）、水箱 500 mL 硬上限与独立纯 Python 线帧反解核验。
4. **蓝牙仅上膛（Arm-Only）**：`xbar brew load` 通过本地 Bluetooth LE 将配方加载到机器，**永不发送热水启动指令**；始终由你在机器前物理确认开始冲煮。
5. **品鉴单变量迭代**：喝完后用自然语言反馈口感（如“有点尖酸”或“又酸又涩”），`xbar refine` 运行确定性单变量微调规则（甚至能识别酸涩并存的通道效应），为下一杯生成可解释的精确微调方案。

## 安全边界设计

- **加载与启动严格分离**：`xbar brew load` 仅构造 `[8100, 8102, 8104, 8001/8004]`，所有出站字节帧在写入蓝牙前必须通过字节级禁令防火墙，拦截一切启动/恢复/执行操作码（`8002`、`4506`、`3500`、`4512`、`40524`）。CLI 与 `xbar-mcp` 均不暴露 `brew start`。
- **离线模拟器默认优先**：除非显式指定 `--transport ble` 或在配置中设为 `ble`，默认运行在敌意有状态固件模拟器（`sim`）上；所有 `--json` 返回均明确附带 `transport` 与 `simulated` 字段，防止 Agent 误判。
- **校验绝不静默篡改**：`xbar recipe validate` 只诊断报错；`xbar recipe normalize` 显式生成对齐 `float32` 提交门的候选配方并输出变更 diff。
- **A/B/C 三槽全量清单同步**：单槽写入易令 xBloom Studio 卡在 `RETRY` 状态；`xbar preset plan` / `xbar preset sync` 强制管理全部三槽并校验确认哈希。
- **个人数据严格分离**：豆子档案、冲煮记录、遥测与本机蓝牙地址均存放在仓库外的 `XBAR_HOME`（默认 `~/.xbloom-barista`），避免误提交隐私数据。

## 快速上手（离线模拟模式）

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 运行完整离线测试套件（单元 + Hypothesis 属性测试 + 敌意模拟器 + CLI 契约 + 配方库校验）
pytest

# 环境体检（默认中文输出，可用 --lang en 切换英文）
xbar doctor
xbar doctor --lang en --json

# 浏览内置通用原型与 31 套精选冲煮方案（支持按粉水比、段数、分类筛选）
xbar kb archetypes
xbar kb recipes --ratio 17 --pours 5
xbar kb recipes --group iced
xbar kb search "1:17 五段"

# 联网免登录检索并导入 xBloom 官方/社区 2,000+ 配方（需先安装 `pip install -e ".[community]"`）
xbar community search "1:17" --source official --json
xbar community import 1065 -o candidate.yaml --json

# 校验与编译配方（核验蓝牙线帧与 float32 研磨提交门）
xbar recipe validate examples/recipes/ethiopia-washed-v1.yaml
xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json

# 推送至敌意固件模拟器验证完整上膛与回读流程
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport sim
```

## 连接 xBloom Studio（Bluetooth LE）

```bash
pip install -e ".[ble,community,dev]"
xbar doctor
xbar device scan --transport ble
xbar device info --transport ble
xbar device watch --duration 15 --transport ble --record-trace local_traces/h2-watch.jsonl
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble
```

完整分阶段真机验收手册（`H0–H6`）及 macOS 蓝牙权限说明见 [docs/hardware-verification.md](docs/hardware-verification.md)。

## 语言配置（中英文双语，默认中文）

所有文档、知识库、冲煮方案元数据与 CLI 人类可读输出均默认**简体中文（`zh`）**，支持无缝切换为英文（`en`）：

- 单次命令：`xbar --lang en doctor` 或 `xbar kb recipes --lang en`
- 环境变量：`export XBAR_LANG=en`
- 个人配置：在 `~/.xbloom-barista/config.toml` 中设置 `language = "en"`（默认 `"zh"`）

> 机器可读 JSON 字段名、枚举值与错误码（如 `state: "ARMED"`、`E_GRIND_COMMIT_GATE`）在所有语言下保持稳定英文标识符，确保脚本与 Agent 零破坏兼容。

## 仓库架构

```text
xbloom-barista/
├── src/xbloom_barista/     # 领域模型、i18n、四层校验器、xbloom-py 适配层、独立线帧审查器、
│                           # Transport(sim/replay/bleak)、会话状态机、服务层、日志、CLI、MCP
├── knowledge/              # Git 维护的双语设备事实、滤杯档案、CoT 指南、通用原型与精选冲煮方案
│   ├── CATALOG.md          # 全量 41 套冲煮方案总览索引
│   ├── schemas/            # 自动导出的标准 recipe.schema.json
│   ├── archetypes/         # 10 套通用手冲起点原型（CI L1–L4 校验）
│   ├── recipes/            # 31 套精选冲煮方案（methods / origins / iced / drippers）
│   └── en/                 # 英文镜像文档
├── .agents/skills/         # 统一 Agent Skill（支持 Antigravity / Claude Code / Codex）
├── examples/               # 示例豆子、示例配方与 A/B/C 三槽清单
├── docs/                   # 架构决策记录（ADR）、硬件验收手册及英文镜像 (docs/en/)
└── tests/                  # 单元测试、Hypothesis 属性测试、敌意模拟器、架构隔离与配方库门禁测试
```

## 可选 MCP Server

```bash
pip install -e ".[mcp]"
xbar-mcp
```

`xbar-mcp` 通过 stdio 复用相同的 `services/` 业务层，且**绝不**注册 `brew_start` 或裸蓝牙写入工具。

## 文档索引

- 架构与核心设计决策（ADR）：[docs/architecture.md](docs/architecture.md) | [English](docs/en/architecture.md)
- 硬件连接与 H0–H6 分阶段验收：[docs/hardware-verification.md](docs/hardware-verification.md) | [English](docs/en/hardware-verification.md)
- 精选冲煮方案总览（41 套）：[knowledge/CATALOG.md](knowledge/CATALOG.md) | [English](knowledge/en/CATALOG.md)
- 知识库与冲煮方案数据规范：[knowledge/SCHEMA.md](knowledge/SCHEMA.md) | [English](knowledge/en/SCHEMA.md)
- 贡献指南（代码与冲煮方案投稿）：[CONTRIBUTING.md](CONTRIBUTING.md) | [English](docs/en/contributing.md)
- 安全策略与硬件边界：[SECURITY.md](SECURITY.md) | [English](docs/en/security.md)
- 版本变更日志：[CHANGELOG.md](CHANGELOG.md)

## 致谢

本项目受益于开源社区对 xBloom Studio 协议与咖啡萃取经验的长期积累，包括 `Alshekhi/xbloom-py`、`brAzzi64/xbloom-ble`、`Janczykkkko/xbloom-ble`、`ryunana/xbloom-studio-recipe-skill`、`Saievo/xbloom-CoT-Brew` 与 `sevenhu20250927-dot/xbloom-brewflow`（MIT 协议）。
