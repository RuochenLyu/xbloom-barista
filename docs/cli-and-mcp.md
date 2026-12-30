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
| `xbar context [--menu] [--dripper ...] [--no-grinder] [--bean <id>] [--bean-file <file\|->] [--verbose] [--json]` | 一步去重建档并聚合上下文；加 `--menu` 返回大模型咖啡师全量无偏置菜单、参数级同批/跨批历史、基线与跨豆喝感原话（不加 `--menu` 兼容旧版规则推荐） |
| `xbar refine <brew_id> [--json]` | 基于品鉴反馈运行确定性单变量微调引擎（含通道效应识别、高分锁定基准与免研磨温域保护） |

### 2. 知识库与 2,000+ 官方/社区配方
| 命令 | 说明 |
|---|---|
| `xbar kb list [--category ...]` | 列出双语知识库目录（`devices` / `drippers` / `extraction` / `archetypes` / `recipes`） |
| `xbar kb archetypes` | 查看 10 套通用起点原型配方 |
| `xbar kb recipes [--group] [--dripper] [--ratio] [--pours] [--tag]` | 按分组（`methods`/`origins`/`iced`/`drippers`）、滤杯、粉水比、段数或标签筛选 50 套精选方案 |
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
| `xbar device mode <pro\|auto> [--transport sim\|ble]` | 通过 `11511` 切换 Pro 模式或预制（Auto）模式（等同机身中间旋钮按三下，V12.0D.500 实机已验证） |
| `xbar device watch --duration N [--record-trace file.jsonl]` | 只读监听实时电子秤/旋钮事件并可选录制 JSONL 轨迹 |
| `xbar brew plan [<file\|->] [--request <file\|->] [--water-source tank\|plumbed]` | 离线预演仅上膛指令计划，或通过 `--request` 预演大模型决策（含 ±2 mL 提交门对齐与 `E_NEEDS_REASON` 软护栏）并冻结 24h 不可变 `plan_id` |
| `xbar brew load [<file\|->] [--request <file\|->] [--plan <id>] [--transport sim\|ble] [--auto-switch-pro] [--post-brew-mode ...] [--watch N]` | **仅上膛加载配方**（永不发送启动指令），支持直接配方、`--request` 或冻结 `--plan` |
| `xbar brew start [<file\|->] [--request <file\|->] [--plan <id>] [--bean-file <file\|->] [--ice-ready] [--auto-switch-pro] [--post-brew-mode ...] [--card-copy "..."] [--background/--foreground] [--again]` | **可选远程自动开冲（`8002`）**：需开启 `allow_remote_start = true`；支持 `--request` / `--plan` / 配方 / 旧版 `--bean-file`，统一物理参数防重与冰确认门禁，冲完自动出卡并按 `post_brew_mode` 切回预制/原模式 |
| `xbar brew result <brew_id> [--wait N] [--confirm-finished] [--card/--no-card]` | 查询精简冲煮进度或获取最终 `BrewSummary`、文字卡、`water_enough_at_end` 与 1080×1080 高清 PNG 分享卡（默认不保留重复 SVG）；`--confirm-finished` 用于在电脑重启中断后按用户目视确认结单 |
| `xbar brew stop` / `xbar brew cancel` | 已上膛时卸除配方，冲煮中发送停止指令（**冲煮中途停止尚未实机验证**，紧急情况请直接断电） |
| `xbar preset plan <slots.yaml>` | 校验 A/B/C 三槽清单并生成确认哈希 `plan_hash` |
| `xbar preset sync <slots.yaml> --confirm <hash> [--transport sim\|ble]` | 依次写入 A/B/C 全部三槽预设并追踪部分失败（**尚未实机验证**） |
| `xbar preset list` | 查看本地最近一次已确认的三槽同步快照 |

### 5. 豆子档案、冲煮日志与轨迹脱敏
| 命令 | 说明 |
|---|---|
| `xbar bean add <file\|->` / `list` / `show <id>` | 管理位于 `XBAR_HOME/beans/` 的咖啡豆档案 |
| `xbar journal list [--bean <id>] [--include-simulated]` / `show <id>` | 查看冲煮记录（默认排除模拟记录） |
| `xbar journal card <brew_id> [-o out.png\|.svg\|.html] [--png/--no-png] [--keep-svg] [--embed-html] [--card-copy "..."]` | 为指定冲煮生成或重新渲染 1080×1080 极简手冲结果卡（默认单 PNG；`--embed-html` 输出零外链轻量内联 HTML；支持清理缓存后无损重绘） |
| `xbar journal feedback <brew_id> --notes "..." [--overall 1..5] [--defect ...]` | 录入结构化品鉴评价与原始自然语言反馈 |
| `xbar trace sanitize <raw.jsonl> -o <clean.jsonl>` | 脱敏真实抓包中的序列号与固件标识，同时重算有效 CRC16 供 `replay` 离线回归 |
| `xbar data init` / `xbar data reindex` / `xbar data clean [--keep-cards N] [--prune-telemetry-days N]` | 初始化 `XBAR_HOME`、重建相对路径 SQLite 索引，或清理重复 SVG / 过期卡片缓存 / 可选旧遥测 |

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
preferred_ratio = 17.0             # 个人偏爱粉水比（作为偏好参考传给 AI；旧版规则模式在豆性兼容候选内加权）
preferred_pours = 5                # 个人偏爱注水段数（作为偏好参考传给 AI）

# 远程自动开冲与模式自动化（开源默认关闭；仅个人本机知情后按需开启）
allow_remote_start = false         # 设为 true 后方可使用 `xbar brew start` / MCP `brew_start`
auto_switch_pro = false            # 设为 true 后，冲煮前若处于预制（Auto）模式会自动切到 Pro 模式
post_brew_mode = "keep"            # 冲煮完成后自动切换模式："keep" | "restore" | "auto"（切回预制）| "pro"

# 缓存与语言
max_cached_cards = 30              # 最多自动缓存最近 N 张结果卡 PNG（0 表示不自动裁剪；历史记录仍可随时重绘）
language = "zh"                    # "zh"（默认）| "en"
```

常用环境变量：
- `XBAR_HOME`：覆盖个人数据目录（默认 `~/.xbloom-barista`）
- `XB_TRANSPORT` / `XBAR_TRANSPORT`：覆盖默认传输层（`sim` / `ble` / `replay`）
- `XBAR_LANG`：覆盖输出语言（`zh` / `en`）

---

## 三、可选 stdio MCP Server (`xbar-mcp`)

`xbar-mcp` 同时兼容 **`mcp 2.x`（`MCPServer`）** 与 **`mcp 1.x`（`FastMCP`）**，所有工具统一返回结构化 JSON（失败时同时返回 `error` 与 `errors[]`），**永不注册**裸蓝牙写入工具；`brew_load` 严格仅上膛，`brew_start` 受 `allow_remote_start = true` 门禁控制（默认拒绝）。

### 已注册工具列表
- 环境与设备：`doctor`、`device_status`、`device_set_mode`、`brew_plan`（离线预演并冻结 `plan_id`）、`brew_load`（严格仅上膛，支持 `request_yaml`/`plan_id`）、`brew_start`（需本机开启 `allow_remote_start`，支持 `request_yaml`/`plan_id`/`recipe_yaml`/`bean_yaml`）、`brew_result`（查进度与结果卡）、`brew_stop`（穿透监听锁停止）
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
