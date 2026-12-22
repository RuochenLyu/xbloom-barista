# 物理安全、macOS 蓝牙与双机远程操作 (`safety-and-remote.md`)

## 物理安全规则
- `xbar brew load` 仅发送 `[8100, 8102, 8104, 8001/8004]`，绝不发送 `8002`（立即启动）。
- 若出现 `E_GRIND_NOT_COMMITTED`（`MachineInfo` 回读研磨度与目标不一致），必须明确警告用户**不要在机身上启动冲煮**。
- 绝不创建在机器恢复在线后自动出水的后台定时任务；无人值守在家外时严禁向家用 Mac 推送真机上膛命令。

## 家用 Mac BLE 排查要点
1. **官方 App 独占冲突**：xBloom Studio 仅允许 1 个 BLE 连接，连接前先让用户完全关闭手机端 `xBloom Coffee` App。
2. **Pro 模式门禁**：下发配方帧需要 Pro 模式；仅在用户同意时传入 `--auto-switch-pro`。
3. **macOS TCC 蓝牙权限**：纯 SSH 非图形会话通常缺少 CoreBluetooth TCC 权限。跨机远程触发家用 Mac 真机操作时，优先通过家用 Mac 上的 **Rex GUI 终端会话** 执行，并用 stdin 传入校验通过的 YAML（`xbar brew load - --transport ble --json`）。
4. **开发机离线演练**：无真机时使用 `--transport sim` 验证完整逻辑，并明确告知用户本次为模拟器运行（`simulated: true`）。
