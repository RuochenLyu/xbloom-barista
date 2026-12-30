# `xbar` CLI 契约参考 (`cli-contract.md`)

Agent 调用 `xbar` 时务必传入 `--json`，标准输出会返回唯一的 JSON 信封：

```json
{
  "schema_version": "1.0",
  "ok": true,
  "command": "brew.start",
  "request_id": "req_a1b2c3d4",
  "transport": "ble",
  "simulated": false,
  "data": {},
  "warnings": [],
  "errors": []
}
```

## 核心冲煮与结果卡命令
- `xbar device mode <pro|auto> --json`：通过 `11511` 切换 Pro 模式或预制（Auto）模式（等同机身中间旋钮按三下）。
- `xbar context --menu --bean-file - [--dripper omni|other|xpod|all] [--no-grinder] [--verbose] --json`：**大模型咖啡师主入口**——一步去重建档，返回无打分偏置的全量兼容冲煮菜单（`menu`）、参数级同批历史（`cups`）、可靠基线（`baseline.brew`）、同豆其他批次（`other_batches`）、跨豆全部喝感原话（`taste_notes`）与近期真机杯列表（`recent_brews`）；不传 `--menu` 时保持旧版规则推荐输出兼容。
- `xbar brew plan --request <file|-> [--water-source tank|plumbed] --json`：离线预演大模型决策载荷（`base + set` 或完整 `recipe`；选非 15g 菜单基底时须显式传 `set.dose_g`），执行 ±2 mL 精确提交门对齐、L1–L4 编译与 6 项软护栏（`E_NEEDS_REASON`），并冻结 24 小时有效的不可变 `plan_id`（永不连机、永不写日志、永不发 `8002`）。
  - `E_RECIPE_INCONSISTENT`：读取 `errors[0].details.fixes`（含已验可编译的 `keep_pours` / `keep_ratio`）修正后重试。
  - `E_NEEDS_REASON`：软护栏编码枚举为 `dose` / `grind` / `ratio` / `temp` / `structure` / `chunk`；仅在确认有意偏离常规后按 `errors[0].details.retry_with` 补传 `confirm_outliers` + `why`（切勿预填）。
- `xbar brew load [<file|->] [--request <file|->] [--plan <plan_id>] [--auto-switch-pro/--no-auto-switch-pro] [--post-brew-mode keep|restore|auto|pro] --json`：严格仅上膛（永不发送 `8002`；冰手冲仅提示 `W_ICE_REQUIRED`）。
- `xbar brew start [<file|->] [--request <file|->] [--plan <plan_id>] [--bean-file <file|->] [--ice-ready] [--auto-switch-pro/--no-auto-switch-pro] [--post-brew-mode keep|restore|auto|pro] [--card-copy "预计……"] [--again] --json`：需 `allow_remote_start = true`；统一支持 `--request -`、`--plan <plan_id>`、配方文件或旧版 `--bean-file -`；冰确认仅认 `brew start --ice-ready` 顶层参数（不接受请求体内的 `ice_ready`），统一执行物理线帧防重（`phys:v1:...`，`--again` 仅绕过已完成同方，绝不绕过活跃或未决 `unknown` 杯），真机 BLE 默认后台模式秒返 `brew_id` 并在冲完后按 `post_brew_mode` 切回预制/原模式。
- `xbar brew result <brew_id> [--wait 300] [--confirm-finished] --json`：查询冲煮精简进度或获取最终 `BrewSummary`、文字卡、`water_enough_at_end`（冲完水量提示）、`card_png_path`（默认单 PNG 不留重复 SVG，导出失败时回退 `card_svg_path`）与 `share_recommended`；若电脑中途重启导致冲煮记录卡在 `unknown` 且用户已目视确认出完杯，可加 `--confirm-finished` 结单（不伪造曲线）。
- `xbar brew stop --json`（同 `brew cancel`）：立即停止活跃冲煮（穿透监听锁）或卸除已上膛配方。
- `xbar journal feedback <brew_id> --notes "<原话>" [--overall 1..5] [--defect ...] --json`：记录品鉴原话与结构化评分；仅传 `--notes` 时幂等追加原话且保留既有评分与缺陷。
- `xbar journal card <brew_id> [--embed-html] [--keep-svg] [--no-png] [-o path] --json`：为任意历史冲煮生成或重新渲染 1080×1080 极简结果卡（默认单 PNG；`--embed-html` 输出零外链轻量 HTML 便于对话内联展示；历史卡片即使清理旧缓存/遥测也可从 YAML 摘要完整重绘）。
- `xbar data clean [--keep-cards N] [--prune-telemetry-days N] --json`：清理冗余重复 SVG、超出 `max_cached_cards` 的旧卡片、过期临时方案与可选旧原始遥测。

## 常用语言参数
- 默认简体中文（`zh`）；若用户使用英文，可传入 `--lang en` 或设置 `XBAR_LANG=en`。
- JSON 键名、枚举与错误码在所有语言下保持英文稳定契约。

## 关键退出码（Exit Codes）
- `0`：成功
- `2`：校验或 Schema 错误（阅读 `errors[].hint` 修正）
- `3`：安全策略拦截（例如 `allow_remote_start=false` 拒绝 `brew start`、禁令操作码、或缺少三槽预设确认哈希）
- `4`：设备不可用 / 蓝牙权限未开 / 多台设备未指定 `--address` / 互斥锁被占用（提醒用户关闭手机端官方 App）
- `5`：设备拒绝执行 / 非 Pro 模式 / 设备繁忙或故障 / 研磨度回读不一致（`E_GRIND_NOT_COMMITTED`）
- `6`：超时、BLE 链路断开或部分三槽同步失败（`E_PRESET_PARTIAL_SYNC`）
- `7`：机器状态不明（`STATE_UNKNOWN`，需先目视核对机身屏幕）
- `8`：本地存储、配置文件错误（`E_CONFIG`）或可选依赖缺失
- `10`：未预期的内部错误

## 脱敏与抓包辅助
- `xbar doctor --redact --json`：隐藏本机目录路径与已保存设备地址，方便分享排障。
- `xbar trace sanitize raw.jsonl -o clean.jsonl --json`：脱敏轨迹中的硬件地址与固件字符串，同时重算合法 CRC16 以便继续离线 `replay`。

## Stdin 管道直传模式
传入 `-` 即可直接通过 stdin 校验、加载或开冲 YAML，无需创建临时文件：
```bash
xbar recipe validate - --json < candidate.yaml
xbar brew load - --transport ble --json < candidate.yaml
xbar brew start - --card-copy "预计入口清亮柑橘与红茶香。" --json < candidate.yaml
```
