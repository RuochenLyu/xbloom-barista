# xBloom Studio (J15) 已知硬件与蓝牙协议特性

简体中文 | [English](../en/devices/known-issues.md)

1. **未完成 `8100 [185, 1]` 握手前的静默丢包**：建立 BLE 连接并订阅 `FFE2` 后，在收到并确认握手指令 `8100 [185, 1]` 之前，机器会静默丢弃所有后续写入字节。
2. **macOS 必须使用 Write Without Response**：向 `FFE1` 写入时若设置 `response=True`，macOS CoreBluetooth 会直接返回错误（`CBATTErrorDomain 14`）。
3. **Pro 模式门禁（待 H2/H3 真机核实具体固件行为）**：配方配置帧（`8102`、`8104`、`8001`、`8004`）按上游逆向文档要求机器处于 **Pro 模式**，在 Auto 模式下发送可能被静默忽略；`xbar` 保守执行 Pro 模式前置检查，若自动切换后仍未确认 Pro 模式则拒绝上膛。
4. **研磨度提交门（"Stale Grind Bug"）**：固件仅在同时收到 `8102`（粉量）且满足 `trunc(f32(f32(ratio_byte)/10 * f32(dose))) == sum(wire_pour_volumes)` 时才会更新目标研磨度。否则机器仍会回复 ACK，但静默沿用上一杯的研磨刻度。`xbar` 在发送前通过数学校验拦截，并在上膛后强制回读 `MachineInfo` 二次确认。
5. **离散温度域**：协议层仅接受 `RT`（字节 `20`）、整数 `40..95` °C 与 `BP`（字节 `98`）；`96` 和 `97` 属于非法值。
6. **注水模式编号陷阱**：BLE 线协议映射为 `0=center, 1=circular, 2=spiral`，而 xBloom 云端 API 映射为 `1=center, 2=spiral, 3=circular`——切勿通过简单减 1 相互转换。
7. **水箱 500 mL 硬上限**：水箱模式下总水量超过 500 mL 易在冲煮中途触发缺水故障（`40522` payload `0`）。注意 `40522` payload `1` 表示水量恢复正常，并非错误。
8. **内置电子秤热漂移偏差**：93 °C 热水密度约为 `0.9634 g/mL`（240 mL 热水实重约 231 g），且机身内置秤在高温下存在约 `15–19 g` 的热偏差。因此日志中始终将 `planned_water_ml`、`raw_scale_g`、`external_scale_g` 分开记录。
9. **A/B/C 三槽预设同步**：只写单个槽位可能导致机身卡在 `RETRY` 状态，且机身不支持可靠回读槽位内容；因此始终通过 A/B/C 全量三槽清单同步。
10. **单蓝牙主控限制**：xBloom Studio 同时只允许 1 个 BLE Central 连接，使用 Mac 连接前请先完全关闭/断开手机端 `xBloom Coffee` 官方 App。
