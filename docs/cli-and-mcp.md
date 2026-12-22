# CLI、个人配置与 MCP 参考手册 (`cli-and-mcp.md`)

简体中文 | [English](en/cli-and-mcp.md)

本手册汇总 `xbar` CLI 全部子命令、`~/.xbloom-barista/config.toml` 配置项与可选 stdio MCP Server（`xbar-mcp`）的工具契约。

---

## 一、`xbar` 命令总览

所有命令均支持 `--json`（标准输出返回唯一 `schema_version: "1.0"` JSON 信封，带明确退出码）与 `--lang zh|en`（默认简体中文）。

### 1. 环境诊断与 AI 上下文
| 命令 | 说明 |
|---|---|
| `xbar doctor [--redact] [--json]` | 检查 Python、可写目录、可选扩展（`bleak`/`aiohttp`/`mcp`）与待真机验收项；`--redact` 脱敏本机路径方便分享排障 |
| `xbar context [--bean <id>] [--iced] [--json]` | 一次性聚合豆子信息、动态养豆天数、历史记录、高分相似杯、两阶段推荐方案与硬件约束 |
| `xbar refine <brew_id> [--json]` | 基于品鉴反馈运行确定性单变量微调引擎（含通道效应识别、高分锁定基准与免研磨温域保护） |

### 2. 知识库与 2,000+ 官方/社区配方
| 命令 | 说明 |
|---|---|
| `xbar kb list [--category ...]` | 列出双语知识库目录（`devices` / `drippers` / `extraction` / `archetypes` / `recipes`） |
| `xbar kb archetypes` | 查看 10 套通用起点原型配方 |
| `xbar kb recipes [--group] [--dripper] [--ratio] [--pours] [--tag]` | 按分组（`methods`/`origins`/`iced`/`drippers`）、滤杯、粉水比、段数或标签筛选 31 套精选方案 |
| `xbar kb search "<关键词>"` | 中英双语及中文连续词检索（如 `xbar kb search "埃塞水洗浅烘"`） |
| `xbar kb show <id>` | 查阅完整知识文档或配方 YAML（支持相对路径 ID、文件名或 YAML `id`） |
| `xbar kb export <id> [-o file.yaml]` | 导出任意内置原型或精选方案为本地 YAML 以便定制微调 |
| `xbar community search "<词>" [--source official\|community]` | 免登录实时检索 xBloom 公开配方库（需安装 `[community]`） |
| `xbar community show <hub_id>` | 查看公开配方库原始完整分段参数 |
| `xbar community import <hub_id> [-o file.yaml]` | 将公开配方转换为严格校验通过的 `xbar` YAML（拒绝缺失水量/水温或 >9 段，透明输出转换说明） |

### 3. 配方校验、编译与运算（纯离线）
| 命令 | 说明 |
|---|---|
| `xbar recipe validate <file\|->` | 执行 L1–L4 校验与 `float32` 研磨提交门检查（永不静默篡改原配方；支持 `-` 从 stdin 读取） |
| `xbar recipe normalize <file\|-> [-o out.yaml]` | 显式生成对齐 `float32` 提交门的配方并输出调整 diff |
| `xbar recipe compile <file\|-> --show-packets` | 编译出站蓝牙线帧、独立反解验证并确认 `contains_start_opcode: false` |
| `xbar recipe scale <file\|-> --dose N --ratio R [-o out.yaml]` | 有界缩放粉量/粉水比（不突破 240 mL 单段上限）并派生不可变子版本 `id` / `parent_id` |
| `xbar recipe diff <old.yaml> <new.yaml>` | 输出两份配方的结构化参数差异 |
| `xbar recipe schema` | 导出机器可读 JSON Schema（与 `knowledge/schemas/recipe.schema.json` 保持一致） |

### 4. 设备状态、仅上膛冲煮与 A/B/C 三槽预设
| 命令 | 说明 |
|---|---|
| `xbar device scan [--transport sim\|ble]` | 扫描附近 xBloom Studio 蓝牙设备 |
| `xbar device info / status [--transport sim\|ble]` | 执行 `8100` 握手并读取固件版本、模式（`pro`/`auto`）、水量、水源与当前研磨刻度 |
| `xbar device watch --duration N [--record-trace file.jsonl]` | 只读监听实时电子秤/旋钮事件并可选录制 JSONL 轨迹 |
| `xbar brew plan <file\|->` | 离线预演仅上膛指令计划（`[8100, 8102, 8104, 8001/8004]`） |
| `xbar brew load <file\|-> [--transport sim\|ble] [--auto-switch-pro] [--watch N]` | **仅上膛加载配方**（永不发送启动指令），强制回读研磨度（异常自动发 `8017` 卸除），可选持续监听冲煮完成并记录日志 |
| `xbar brew cancel [--transport sim\|ble]` | 已上膛时发 `8017` 卸除配方，冲煮中发 `40519` 停止 |
| `xbar preset plan <slots.yaml>` | 校验 A/B/C 三槽清单并生成确认哈希 `plan_hash` |
| `xbar preset sync <slots.yaml> --confirm <hash> [--transport sim\|ble]` | 全量同步 A/B/C 三槽预设（防止单槽写入卡 `RETRY`） |
| `xbar preset list` | 查看本地最近一次已确认的三槽同步快照 |

### 5. 豆子档案、冲煮日志与轨迹脱敏
| 命令 | 说明 |
|---|---|
| `xbar bean add <file\|->` / `list` / `show <id>` | 管理位于 `XBAR_HOME/beans/` 的咖啡豆档案 |
| `xbar journal list [--bean <id>] [--include-simulated]` / `show <id>` | 查看冲煮记录（默认排除模拟记录） |
| `xbar journal feedback <brew_id> --notes "..." [--overall 1..5] [--defect ...]` | 录入结构化品鉴评价与原始自然语言反馈 |
| `xbar trace sanitize <raw.jsonl> -o <clean.jsonl>` | 脱敏真实抓包中的序列号与固件标识，同时重算有效 CRC16 供 `replay` 离线回归 |
| `xbar data init` / `xbar data reindex` | 初始化 `XBAR_HOME` 或从规范 YAML 原子重建相对路径 SQLite 索引 |

---

## 二、个人配置文件（`~/.xbloom-barista/config.toml`）

```toml
# 传输与设备连接
default_transport = "sim"          # "sim" | "ble" | "replay"（非法值严格报 E_CONFIG）
# device_address = "UUID-HERE"     # 可选：指定固定 BLE UUID/MAC
# device_name = "XBLOOM Studio"    # 可选：多台设备同场时优先匹配名称
command_timeout_s = 3.0

# 冲煮硬件与个人偏好
water_source = "tank"              # "tank"（500 mL 硬限）| "plumbed"（需机身同时确认直饮水路）
default_dripper = "omni"           # "omni" | "other" | "xpod"
preferred_ratio = 17.0             # 个人偏爱粉水比（仅在豆性兼容候选内加权）
preferred_pours = 5                # 个人偏爱注水段数

# 语言
language = "zh"                    # "zh"（默认）| "en"
```

常用环境变量：
- `XBAR_HOME`：覆盖个人数据目录（默认 `~/.xbloom-barista`）
- `XB_TRANSPORT` / `XBAR_TRANSPORT`：覆盖默认传输层（`sim` / `ble` / `replay`）
- `XBAR_LANG`：覆盖输出语言（`zh` / `en`）

---

## 三、可选 stdio MCP Server (`xbar-mcp`)

`xbar-mcp` 同时兼容 **`mcp 2.x`（`MCPServer`）** 与 **`mcp 1.x`（`FastMCP`）**，所有工具统一返回结构化 JSON（失败时返回 `{"ok": false, "error": {"code": ..., "message": ..., "hint": ...}}`），并**刻意不注册** `brew_start` 或裸蓝牙写入工具。

### 已注册工具列表
- 环境与设备：`doctor`、`device_status`、`brew_load`（严格仅上膛）
- 配方校验：`recipe_validate`、`recipe_normalize`
- 知识库与社区：`kb_search`、`kb_show`、`kb_list_recipes`、`community_search`、`community_get_recipe`
- 豆子与品鉴闭环：`bean_add`、`get_brew_context`、`journal_feedback`、`suggest_refinement`

### MCP 客户端配置示例

```json
{
  "mcpServers": {
    "xbloom-barista": {
      "command": "/path/to/xbloom-barista/.venv/bin/xbar-mcp",
      "env": {
        "XBAR_LANG": "zh"
      }
    }
  }
}
```
