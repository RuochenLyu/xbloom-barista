# 硬件连接与分阶段真机验收手册 (`H0–H6`)

简体中文 | [English](en/hardware-verification.md)

在首次通过 Bluetooth LE 连接真实 **xBloom Studio** 咖啡机时，建议严格按照本清单逐阶段验收。

> **安全第一**：执行任何真机 BLE 验证阶段（尤其是 H3 及以后）时，**必须有人在机器旁现场值守**。虽然 `xbar brew load` 严格只上膛、绝不发送启动或热水指令，但仍请提前确认水箱水量、滤杯与接液杯已就位。

---

## 1. 环境安装与蓝牙配置

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[ble,community,mcp,dev]"

# 先运行全量离线测试
pytest
```

在仓库外配置本机默认偏好（`~/.xbloom-barista/config.toml`）：

```toml
default_transport = "ble"
water_source = "tank"          # "tank"（水箱 500 mL 硬限）或 "plumbed"（直饮管路）
default_dripper = "omni"
preferred_ratio = 17.0         # 可选：个人偏爱粉水比
preferred_pours = 5            # 可选：个人偏爱注水段数
language = "zh"                # "zh"（默认）或 "en"
```

### 蓝牙连接注意事项
- **官方 App 独占冲突**：xBloom Studio BLE 同时仅允许 **1 个** Central 连接。运行 `xbar` BLE 命令前，请彻底关闭/断开手机端 `xBloom Coffee` App。
- **macOS 蓝牙权限（TCC）**：首次在终端执行 `xbar device scan --transport ble` 时，macOS 会弹出蓝牙授权提示，请在「系统设置 → 隐私与安全性 → 蓝牙」中允许当前终端应用访问蓝牙。

---

## 2. 分阶段真机验收清单 (`H0–H6`)

任一阶段失败请立即停止，保存日志与 `local_traces/*.jsonl` 轨迹排查后再继续。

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
- [ ] 通过 `xbar journal feedback <brew_id> --notes "..." ...` 录入品鉴，并检查 `xbar refine <brew_id>` 生成的下一杯单变量微调建议。

### H6 — 扩展能力验证（H1–H5 全部通过后）
- [ ] 验证免研磨模式（`knowledge/archetypes/external-grinder-no-grind.yaml`，指令 `8004`）。
- [ ] 验证单段 `>127 mL` 自动分块注水行为。
- [ ] 验证 `RT`（室温）与 `BP`（沸点）在机身的显示与水温行为。
- [ ] 验证 A/B/C 三槽全量预设同步（`xbar preset plan` → `xbar preset sync --confirm <hash>`）。
- [ ] 使用 `xbar trace sanitize local_traces/h3-load.jsonl -o tests/fixtures/traces/h3-load-sanitized.jsonl --json` 脱敏并重算 CRC16 后，提交至 `tests/fixtures/traces/` 用于 CI 离线回归！
