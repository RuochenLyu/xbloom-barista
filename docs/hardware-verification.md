# 首次连接与真机检查清单 (`H0–H6`)

简体中文 | [English](en/hardware-verification.md)

## 1. 普通用户首次连接（3 分钟上手）

> **安全提醒**：首次连真机测试时，请人在机器旁，水箱加满水，放好滤杯和空杯子。

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[ble,community,mcp]"
```

创建 `~/.xbloom-barista/config.toml`（第一行必须写，否则默认连模拟器）：

```toml
default_transport = "ble"
preferred_ratio = 17.0         # 可选：常用粉水比
preferred_pours = 5            # 可选：常用注水段数
```

彻底关闭手机端官方 `xBloom Coffee` App（机身同一时间仅接受 1 个蓝牙连接；macOS 首次扫描会弹出蓝牙权限请求），然后测试连接：

```bash
xbar device scan
xbar device info
```

看到机器信息和 `mode: pro`（或使用 `--auto-switch-pro`）即可正常开始使用。

---

## 2. 维护者与新固件验收清单 (`H0–H6`)

> **当前项目真机实测状态（xBloom Studio J15 `V12.0D.500`）**：
> - 已实机跑通：连接握手、Pro 模式切换、推送方案、手动开始、可选一键开冲（`allow_remote_start = true`）、全程遥测与结果卡。
> - 尚未实机验证：冲煮中途 `brew stop`（紧急情况请直接断电）、A/B/C 三槽预设写入、`RT`/`BP` 特殊水温与单段 `>127 mL` 分块注水。

如果你正在测试新的固件版本或打算提交脱敏抓包，可按以下清单逐步验收（先跑 `pip install -e ".[dev]" && pytest`）：

### H0 — 环境预检
- [ ] `xbar doctor --json` 显示 Python 3.12+、`bleak: true` 且 `XBAR_HOME` 可写。
- [ ] `pytest` 离线全量测试通过。
- [ ] 手机端 `xBloom Coffee` App 已完全断开。
- [ ] 机器已通电、水箱加满、滤杯与空接液杯已放妥。

### H1 — 只读蓝牙握手与基础信息
- [ ] `xbar device scan --transport ble --json` 发现 `XBLOOM <后缀>` 设备。
- [ ] `xbar device info --transport ble --json` 通过 `FFE1` Write Without Response 发送 `8100 [185, 1]` 并返回 `MachineInfo`。
- [ ] 记录实机固件版本（对照 `knowledge/devices/studio-j15.yaml` 中的基线 `V12.0D.500`）。
- [ ] 核对模式（`pro`/`auto`）、水量状态及连接断开/重连稳定性。
- [ ] 确认 `xbar` 断开后手机官方 App 仍可正常重新连上机器。

### H2 — 模式识别与实时只读监听
- [ ] `xbar device watch --duration 20 --transport ble --record-trace local_traces/h2-watch.jsonl --json` 可无 CRC 报错地接收电子秤/旋钮事件。
- [ ] 对照机身 LED 屏验证 `pro` / `auto` 模式上报准确。

### H3 — 仅上膛配方加载（确认绝不自动出水！）
- [ ] 先离线干跑检查字节帧：`xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json`，确认 `contains_start_opcode: false`。
- [ ] 执行真机上膛：`xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble --record-trace local_traces/h3-load.jsonl --json`。
- [ ] 确认收到 `8100`、`8102`、`8104`、`8001` 全部 ACK。
- [ ] **关键安全核查**：在无人触碰机身的情况下，观察确认机器**绝对没有**自动研磨或出热水。

### H4 — 研磨提交门 A → B → A 验证
- [ ] 加载 15 g / 240 mL、研磨度 `50` 的配方，观察机身目标研磨显示与 `readback_grind: 50`。
- [ ] 加载同参数、研磨度 `60` 的配方，确认机身更新为 `60`（未卡在 `50`）。
- [ ] 再次加载研磨度 `50`，确认机身准确切回 `50`。

### H5 — 首杯完整冲煮与品鉴闭环
- [ ] 运行 `xbar brew load <recipe.yaml> --transport ble --watch 180 --json`，随后**手动按下机身旋钮**物理确认启动。
- [ ] 确认 `XBAR_HOME/brews/` 已落盘冲煮记录与遥测摘要。
- [ ] 通过 `xbar journal feedback <brew_id> --notes "..." ...` 录入品鉴，并在下次 `xbar context --bean <bean_id> --json` 中确认喝感原话已纳入记忆。

### H6 — 扩展能力验证（H1–H5 全部通过后）
- [ ] 验证免研磨模式（`knowledge/archetypes/external-grinder-no-grind.yaml`，指令 `8004`）。
- [ ] 验证单段 `>127 mL` 自动分块注水行为。
- [ ] 验证 `RT`（室温）与 `BP`（沸点）在机身的显示与水温行为。
- [ ] 验证 A/B/C 三槽全量预设同步（`xbar preset plan` → `xbar preset sync --confirm <hash>`）。
- [ ] 使用 `xbar trace sanitize local_traces/h3-load.jsonl -o tests/fixtures/traces/h3-load-sanitized.jsonl --json` 脱敏并重算 CRC16 后，提交至 `tests/fixtures/traces/` 用于 CI 离线回归！
