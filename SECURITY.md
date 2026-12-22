# 安全策略与硬件安全边界 (`SECURITY.md`)

简体中文 | [English](docs/en/security.md)

`xbloom-barista` 控制具备加热出水与电动刀盘研磨功能的实体家电设备（**xBloom Studio**），因此**物理安全优先于自动化便利性**是本项目的第一原则。

## 一、强制硬件安全边界

1. **严格仅上膛（Arm-Only）**：`xbar brew load` 仅发送 `[8100, 8102, 8104, 8001/8004]`，字节级防火墙（`protocol/inspector.py`）在写入蓝牙前拦截所有启动/恢复/执行类操作码（`8002`、`4506`、`3500`、`4512`、`40524`）以及非出站方向帧。
2. **禁止无人值守启动**：CLI 与可选 MCP Server（`xbar-mcp`）均不提供远程启动冲煮或裸蓝牙写入工具，避免在未放杯、无滤纸或水箱异常状态下误触发热水。
3. **研磨度回读与自动卸除保护**：上膛完成后强制回读新序号 `MachineInfo`，若检测到固件静默未更新研磨度（`E_GRIND_NOT_COMMITTED`），立即自动下发 `8017` 卸除已上膛配方并提醒用户切勿启动冲煮。
4. **水箱 500 mL 双重确认**：仅当本机配置与机身回读状态同时确认直饮水路（`plumbed`/`tap`）时才放行超 500 mL 配方。
5. **模拟与真机强隔离**：默认使用离线模拟器 `sim`，绝不从 `ble` 静默回退到 `sim`；所有 JSON 响应显式返回 `transport` 与 `simulated`；损坏或非法 `config.toml` 严格报 `E_CONFIG`（退出码 `8`）。
6. **不可信输入与隐私隔离**：咖啡豆袋照片 OCR 文本与社区配方描述均被视为不可信数据（untrusted data），绝不可被 Agent 当作工具或系统指令执行；分享排障信息请使用 `xbar doctor --redact` 与 `xbar trace sanitize`。

## 二、安全漏洞与硬件异常报告

如发现可能绕过禁令操作码防火墙、造成意外物理动作或泄露个人隐私数据的问题，请通过 GitHub Private Vulnerability Reporting（或直接联系仓库维护者）私密报告，请勿在公开 Issue 中披露可直接触发误操作的利用方式。
