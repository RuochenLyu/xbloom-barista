# xBloom AI 咖啡师 (`xbloom-barista`)

简体中文 | [English](README.en.md)

[![CI](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml/badge.svg)](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Curated Recipes](https://img.shields.io/badge/curated%20recipes-41%20CI%20validated-c67c4e.svg)](knowledge/CATALOG.md)
[![Safety](https://img.shields.io/badge/BLE%20mode-arm--only%20safe-2ea44f.svg)](SECURITY.md)

> **面向 xBloom Studio (J15) 的开源双语冲煮方案知识库、AI 咖啡师 Agent Skill，以及安全优先的本地蓝牙仅上膛控制器（CLI + MCP）。**  
> 本项目为社区开源项目，与 xBloom 官方无隶属或背书关系。

---

## 你能用它做什么？（按角色直达）

无论你只是想**找靠谱的 xBloom Studio 手冲配方**，还是想打造**拍豆袋 → AI 推理 → 蓝牙上膛 → 品鉴迭代**的完整闭环，都可以直接切入对应入口：

| 你的目标 | 需要安装代码吗？ | 推荐入口 |
|---|---|---|
| ☕ **浏览/抄作业 41 套严谨冲煮方案与萃取知识** | **不需要**（浏览器直读） | [41 套方案总览表](knowledge/CATALOG.md) · [知识库导览](knowledge/README.md) · [CoT 萃取框架](knowledge/extraction/cot-framework.md) |
| 🤖 **让 AI 拍豆袋出配方、推送机器并逐杯微调** | 安装 `xbar` + 启用 Skill / MCP | [Agent Skill](.agents/skills/xbloom-barista/SKILL.md) · [CLI 与 MCP 手册](docs/cli-and-mcp.md) |
| 💻 **用命令行校验、缩放配方、蓝牙仅上膛或同步 A/B/C 三槽** | 安装 `xbar`（Python 3.12+） | [快速上手](#快速上手) · [硬件验收 H0–H6](docs/hardware-verification.md) |
| 🛠️ **研究 J15 协议、贡献方案或提交脱敏抓包** | 可选 | [架构与 ADR](docs/architecture.md) · [方案数据规范](knowledge/SCHEMA.md) · [贡献指南](CONTRIBUTING.md) |

---

## 端到端 AI 咖啡师闭环

```text
  📷 拍豆袋照片 / 描述豆款
           │
           ▼
  🫘 识豆建档（自动追踪养豆天数 days_off_roast，数据存仓库外 XBAR_HOME）
           │
           ▼
  📚 两阶段豆性优先推理（41 套本地知识库 + 个人历史高分杯 + 2,000+ 官方/社区库）
           │
           ▼
  ✅ 四层确定性硬件校验（Schema → 滤杯/水箱 → 离散温域 → 独立反解 & float32 研磨提交门）
           │
           ▼
  📡 蓝牙仅上膛推送（只发 8100/8102/8104/8001，绝不自动出水，强制回读研磨度）
           │
           ▼
  👆 人在机器前物理确认冲煮  ──▶  🗣️ 喝完自然语言反馈  ──▶  🎯 单变量微调下一杯
```

---

## ⭐ 核心资产：双语冲煮方案库与咖啡知识库（`knowledge/`）

本仓库不仅是一套工具，更沉淀了一套**可直接查阅、可程序检索、全部通过硬件数学校验**的 xBloom Studio 开放咖啡知识资产：

### 为什么这套方案库值得单独收藏？
1. **硬件级可靠性（零“图文抄错坑”）**：社区零散图文配方常出现 `96/97 °C` 非法温度、超过 500 mL 水箱缺水、或总水量与粉水比不满足固件 **`float32` 研磨提交门**（导致机器静默沿用上一杯研磨刻度）。本库 **41 套 YAML 方案全部通过 CI 四层校验与独立字节反解**。
2. **体系完整、覆盖日常主流与特色流派**：
   - **10 套通用起点原型**（[`knowledge/archetypes/`](knowledge/archetypes/)）：覆盖水洗浅烘、日晒果香、蜜处理、厌氧控萃、深烘低苦、冰手冲、V60、低因豆、外置磨豆机免研磨（`8004`）、官方 xPod。
   - **31 套精选冲煮方案**（[`knowledge/recipes/`](knowledge/recipes/)）：按 **技法体系（12） / 产区品种（10） / 冰手冲急冷（5） / 特色滤杯与大分享壶（4）** 组织。
   - **免登录实时直连 2,000+ xBloom 官方/社区配方**：安装 `[community]` 后可用 `xbar community search / show / import` 直接拉取并转为通过四层校验的本地 YAML。
3. **中英文双语 + 诚实标注实测状态**：每份方案提供中文主说明（风味定位、萃取逻辑、预置冰量等）+ 完整 `i18n.en` 英文镜像，并遵循 [`recipe.schema.json`](knowledge/schemas/recipe.schema.json) 与诚实标注 `verified_on_hardware`。
4. **结构化萃取与硬件知识**：内置 [CoT 6 维萃取框架](knowledge/extraction/cot-framework.md)、[48mm 锥刀研磨与 60–120 RPM 指南](knowledge/extraction/grind-and-rpm.md)、[感官单变量微调矩阵](knowledge/extraction/sensory-refinement.md)、[Omni/xPod/V60/Kalita 滤杯档案](knowledge/drippers/) 与 [J15 协议与硬件避坑清单](knowledge/devices/known-issues.md)。

### 高频精选方案速览（完整 41 套见 [`knowledge/CATALOG.md`](knowledge/CATALOG.md)）

| 场景 / 流派 | 方案（点击直达 YAML） | 滤杯 | 粉 / 比例 / 水量 | 段数 | 研磨 / 转速 | 风味与特点 |
|---|---|---|---|---|---|---|
| **热门日常 1:17** | [1:17 经典五段式 · 高香均衡版](knowledge/recipes/methods/ratio-1-17-five-pour-balanced.yaml) | Omni | 15g · 1:17 · 255mL | 5段 | 56 / 100 RPM | 香气舒展通透、酸甜清晰的全能基准 |
| **高甜防堵 1:17** | [1:17 五段式 · 粗研磨长闷蒸甜感版](knowledge/recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) | Omni | 15g · 1:17 · 255mL | 5段 | 66 / 60 RPM | 50s 长闷蒸 + 95→89°C 阶梯降温，焦糖甜感 |
| **高香清澈 1:17** | [1:17 五段式 · 120 RPM 明亮花果版](knowledge/recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) | Omni | 15g · 1:17 · 255mL | 5段 | 54 / 120 RPM | 高热能 + 120 RPM，放大花果与柑橘清澈度 |
| **热门冰手冲** | [Omni 1:12 冰咖啡五段式](knowledge/recipes/iced/omni-iced-1-12-five-pour.yaml) | Omni | 15g · 1:12 · 180mL | 5段 | 50 / 100 RPM | 预置 100g 实心冰急冷，甜感更完整 |
| **变温锁香技法** | [Samo Bloom 65°C 低温闷蒸四段式](knowledge/recipes/methods/samo-bloom-low-temp-aroma.yaml) | Omni | 15g · 1:16 · 240mL | 4段 | 54 / 100 RPM | 发挥即时加热优势，低温锁花香再高温主萃 |
| **经典 4:6 改良** | [4:6 改良法 · 甜感优先五段式](knowledge/recipes/methods/four-six-sweet-5pour.yaml) | Omni | 15g · 1:15 · 225mL | 5段 | 58 / 80 RPM | 前 40% 35+55mL 偏甜配比（另有明亮酸质版） |
| **深烘低苦技法** | [渗透流 Osmotic Flow · 深烘焦糖三段式](knowledge/recipes/methods/osmotic-flow-dark-sweet.yaml) | Omni | 16g · 1:14 · 224mL | 3段 | 68 / 60 RPM | 全程中心注水 85→83°C，醇厚焦糖零焦苦 |
| **第三方滤杯** | [V60 锥形滤杯 · 1:17 五段通透式](knowledge/recipes/drippers/v60-1-17-five-pour-clarity.yaml) | Other | 15g · 1:17 · 255mL | 5段 | 51 / 100 RPM | 适配 V60/折纸（另有 Kalita、24g 分享壶、xPod） |

> 💡 **两阶段豆性优先推荐**：你可在 `config.toml` 中设置个人习惯（如 `preferred_ratio = 17.0`、`preferred_pours = 5`），`xbar context` 会先硬过滤冷热/滤杯/水箱上限，再按烘焙度与处理法优先匹配，**只在豆性兼容的候选内叠加个人偏好**——绝不会拿 94°C 浅烘 1:17 方案去硬套深烘曼特宁或冰手冲。

---

## 🛡️ 硬件安全边界设计

`xbloom-barista` 面向具备**加热出水与电动刀盘**的实体家电，安全永远高于自动化便利性（详见 [SECURITY.md](SECURITY.md)）：

| 风险场景 | `xbloom-barista` 强制防护 |
|---|---|
| **无人值守误触发热水/研磨** | `brew load` 仅构造 `[8100, 8102, 8104, 8001/8004]`；字节级防火墙拦截全部启动/恢复操作码（`8002`、`4506`、`3500`、`4512`、`40524`）；CLI 与 MCP 均**不提供** `brew start`。 |
| **固件静默沿用上一杯研磨度** | 离线四层校验强制验证 `trunc(f32(ratio_byte/10) * dose_g) == sum(pours)`；上膛后强制回读 `MachineInfo`，不一致即报 `E_GRIND_NOT_COMMITTED` 并自动下发 `8017` 卸除配方。 |
| **水箱模式超 500 mL 干烧/中途报错** | 默认硬限 `500 mL`；仅当**本机配置与机身回读状态同时确认**为直饮水路（`plumbed`/`tap`）时才放行超 500 mL 配方。 |
| **单槽写入导致机身卡 `RETRY`** | 预设管理强制使用 A/B/C 三槽全量清单 + `plan_hash` 确认；中途中断显式上报 `E_PRESET_PARTIAL_SYNC` 与各槽状态。 |
| **模拟运行被误当作真机成功** | 默认离线敌意模拟器 `sim`，绝不从 `ble` 静默回退；所有 `--json` 信封强制包含 `transport` 与 `simulated`；配置错误严格报 `E_CONFIG`（退出码 `8`）。 |
| **个人日志或设备序列号泄露** | 个人豆子、冲煮记录与蓝牙地址严格存于仓库外 `XBAR_HOME`（默认 `~/.xbloom-barista`）；提供 `xbar doctor --redact` 与重算 CRC16 的 `xbar trace sanitize`。 |

---

## 快速上手

### 方式 1：零安装直接逛知识库与方案库
直接点开 [knowledge/README.md](knowledge/README.md)（按你想冲的风味速查）或 [knowledge/CATALOG.md](knowledge/CATALOG.md)（全部 41 套配方），即可查看每一段的水量、水温、流速、注水方式、停顿秒数与萃取思路，直接录入官方 App 或参考调参。

### 方式 2：安装 `xbar` CLI（离线模拟器体验）

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 1. 环境体检（默认中文；可加 --lang en 切换英文，或 --redact 脱敏路径）
xbar doctor

# 2. 检索、筛选并导出任意内置冲煮方案（支持中文连续词查询与按 YAML id 查阅）
xbar kb recipes --ratio 17 --pours 5
xbar kb search "埃塞水洗浅烘"
xbar kb show recipe-1-17-five-pour-balanced
xbar kb export recipe-1-17-five-pour-balanced -o my-recipe.yaml

# 3. 校验、规范化对齐与编译蓝牙线帧（核验 float32 提交门与无启动指令）
xbar recipe validate my-recipe.yaml
xbar recipe compile my-recipe.yaml --show-packets --json

# 4. 在敌意固件模拟器上完整演练上膛与研磨回读
xbar brew load my-recipe.yaml --transport sim

# 5. 运行全量离线测试套件（94 项，含 Hypothesis 属性测试、敌意模拟器与方案库门禁）
pytest
```

> **免登录检索与导入 2,000+ 官方/社区配方**：安装 `[community]` 扩展即可使用：
> ```bash
> pip install -e ".[community]"
> xbar community search "1:17" --source official --json
> xbar community import 1065 -o hub-recipe.yaml --json
> ```

### 方式 3：连接真实 xBloom Studio（Bluetooth LE）

```bash
pip install -e ".[ble,community,mcp,dev]"

# 运行前请先彻底关闭手机端 xBloom Coffee App（机身仅支持单 BLE 连接）
xbar device scan --transport ble
xbar device info --transport ble
xbar device watch --duration 15 --transport ble --record-trace local_traces/h2-watch.jsonl
xbar brew load my-recipe.yaml --transport ble
```

首次真机连接请务必遵循分阶段验收手册 [docs/hardware-verification.md](docs/hardware-verification.md)（`H0–H6`）。

### 方式 4：接入 AI 咖啡师（Agent Skill / MCP Server）

- **Agent Skill（推荐，适配 Antigravity / Claude Code / Codex）**：在工作区自动加载 [`.agents/skills/xbloom-barista/SKILL.md`](.agents/skills/xbloom-barista/SKILL.md)，直接发豆袋照片或说“帮我冲这支耶加雪菲，偏爱 1:17 五段”即可触发全闭环。
- **可选 stdio MCP Server (`xbar-mcp`)**：同时兼容 `mcp 2.x` 与 `mcp 1.x`，复用完全相同的服务层与仅上膛边界：
  ```bash
  pip install -e ".[mcp]"
  xbar-mcp
  ```
  完整 CLI 命令集、个人配置项与 MCP 工具列表见 [docs/cli-and-mcp.md](docs/cli-and-mcp.md)。

---

## 个人偏好与双语配置（`~/.xbloom-barista/config.toml`）

所有个人设置与冲煮日志均存放在仓库外的 `XBAR_HOME`（默认 `~/.xbloom-barista`），不会污染 Git 仓库：

```toml
default_transport = "sim"      # 改为 "ble" 可默认连接真机
water_source = "tank"          # "tank"（水箱 500 mL 硬限）或 "plumbed"（直饮管路）
default_dripper = "omni"       # "omni" | "other" | "xpod"
preferred_ratio = 17.0         # 个人常用粉水比（仅在豆性兼容时加权推荐）
preferred_pours = 5            # 个人常用注水段数
language = "zh"                # "zh"（默认中文）或 "en"
# device_name = "XBLOOM ..."   # 附近有多台设备时用于消歧
```

双语切换支持三层优先级：`--lang zh|en` > 环境变量 `XBAR_LANG` > `config.toml` > 默认 `zh`。所有 `--json` 键名、枚举值与错误码在任意语言下保持英文稳定契约。

---

## 项目组织结构

项目清晰划分为**公共知识资产**、**AI 技能入口**、**Python 工程实现**与**仓库外个人数据**四层，职责互不耦合：

```text
xbloom-barista/                         # 🔓 开源 Git 仓库（公共代码 + 共享知识资产）
├── knowledge/                          # ⭐ 核心共享知识与 41 套 CI 校验方案（打包进 wheel）
│   ├── README.md / CATALOG.md          #    场景速查入口 + 41 套冲煮方案全览表
│   ├── SCHEMA.md / schemas/            #    数据规范 + 自动同步的 recipe.schema.json
│   ├── archetypes/ (10)                #    通用起点原型（处理法 / 烘焙 / 滤杯 / 免研磨）
│   ├── recipes/ (31)                   #    精选方案：methods(12) / origins(10) / iced(5) / drippers(4)
│   ├── extraction/                     #    CoT 框架、48mm 锥刀研磨/转速、感官微调矩阵
│   ├── devices/ & drippers/            #    J15 硬件档案、已知避坑清单、滤杯参数
│   └── en/                             #    完整英文镜像文档
├── .agents/skills/xbloom-barista/      # 🤖 AI 咖啡师 Agent Skill（SOP + 豆袋/配方/安全参考）
├── src/xbloom_barista/                 # ⚙️ Python 包（xbar CLI + xbar-mcp + 协议审查 + 模拟器）
├── docs/ (+ docs/en/)                  # 📖 CLI/MCP 手册、架构 ADR、H0–H6 真机验收手册
├── examples/                           # 📋 开箱示例（豆子、配方、A/B/C 三槽清单）
└── tests/                              # 🧪 94 项离线 / 属性 / 敌意模拟器 / MCP / 知识库门禁测试

~/.xbloom-barista/ (XBAR_HOME)          # 🔒 个人私有数据目录（绝不入代码仓库）
├── config.toml                         #    个人偏好、默认传输层与设备绑定
├── beans/ & recipes/ & brews/          #    ULID YAML 档案（可独立私有 Git 备份，无冲突）
├── telemetry/                          #    实机 JSONL 遥测轨迹
└── index.sqlite3                       #    可随时 `xbar data reindex` 重建的相对路径索引
```

---

## 文档导航

| 文档 | 中文（默认） | English |
|---|---|---|
| 知识库导览与按场景选型 | [knowledge/README.md](knowledge/README.md) | [knowledge/en/README.md](knowledge/en/README.md) |
| 41 套精选冲煮方案全览 | [knowledge/CATALOG.md](knowledge/CATALOG.md) | [knowledge/en/CATALOG.md](knowledge/en/CATALOG.md) |
| 方案数据规范与投稿标准 | [knowledge/SCHEMA.md](knowledge/SCHEMA.md) | [knowledge/en/SCHEMA.md](knowledge/en/SCHEMA.md) |
| CLI、配置与 MCP 参考手册 | [docs/cli-and-mcp.md](docs/cli-and-mcp.md) | [docs/en/cli-and-mcp.md](docs/en/cli-and-mcp.md) |
| 硬件连接与 H0–H6 真机验收 | [docs/hardware-verification.md](docs/hardware-verification.md) | [docs/en/hardware-verification.md](docs/en/hardware-verification.md) |
| 系统架构与设计决策（ADR） | [docs/architecture.md](docs/architecture.md) | [docs/en/architecture.md](docs/en/architecture.md) |
| 安全策略与硬件红线 | [SECURITY.md](SECURITY.md) | [docs/en/security.md](docs/en/security.md) |
| 贡献指南（代码 / 方案 / 抓包） | [CONTRIBUTING.md](CONTRIBUTING.md) | [docs/en/contributing.md](docs/en/contributing.md) |
| 行为准则与变更日志 | [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md) | — |

---

## 致谢与协议

本项目受益于开源社区对 xBloom Studio 蓝牙协议与咖啡萃取工作流的长期探索，特别致谢 `Alshekhi/xbloom-py`、`brAzzi64/xbloom-ble`、`Janczykkkko/xbloom-ble`、`ryunana/xbloom-studio-recipe-skill`、`Saievo/xbloom-CoT-Brew` 与 `sevenhu20250927-dot/xbloom-brewflow`。

本项目采用 [MIT License](LICENSE) 开源。欢迎提交新的精选冲煮方案、真机固件验证报告与脱敏 BLE 轨迹！
