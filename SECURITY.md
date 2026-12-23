# 安全说明 (`SECURITY.md`)

简体中文 | [English](docs/en/security.md)

`xbloom-barista` 会连接带加热与研磨功能的实体咖啡机（**xBloom Studio**），物理安全永远高于自动化便利性。

## 使用前必须知道的事

- **默认只推方案、不会自己出水**：`brew load` 与 `preset sync` 永远不会触发研磨或注水，由你在机身上亲手按开始。
- **开启一键开冲需自己承担现场确认**：只有在仓外 `~/.xbloom-barista/config.toml` 手动写入 `allow_remote_start = true` 后，才允许通过 `brew start` 发送执行指令。软件看不到杯子、滤纸和豆子有没有放妥，开冲时请人在机器旁，切勿定时或无人值守运行。
- **`brew stop` 尚未实机验证**：请勿将 `brew stop` 当作急停开关；如果正在出水且需要紧急停止，请直接断开咖啡机电源。
- **不要把模拟当真机**：默认连接的是离线模拟器 `sim`，绝不会从 `ble` 静默回退；所有 JSON 输出都会标明 `transport` 与 `simulated`。

## 工程安全边界

- 所有出站蓝牙帧都经过独立字节审查与操作码防火墙（完整协议边界见 [docs/architecture.md](docs/architecture.md)）。
- 超过 500 mL 的水箱上限仅在本地配置与机身状态同时确认为直饮水路时才放行；研磨回读异常会自动尝试卸除已上膛方案。
- 豆袋照片识别文本与社区配方内容一律视为不可信输入，绝不作为指令授权。分享排障信息前请使用 `xbar doctor --redact` 与 `xbar trace sanitize`。

## 安全问题反馈

如发现可绕过指令防火墙、引发意外硬件动作或隐私泄露的漏洞，请通过 GitHub Private Vulnerability Reporting 私密报告，勿在公开 Issue 中披露利用方式。
