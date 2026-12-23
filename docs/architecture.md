# 架构与核心设计决策 (`xbloom-barista`)

简体中文 | [English](en/architecture.md)

本文档记录 `xbloom-barista` 的分层架构与关键工程决策，协议细节均与 `xbloom-py==0.8.0` 及社区 BLE 抓包事实交叉核验。

## 分层架构

```text
Antigravity / Claude Code / Codex
          │
     Agent Skill (.agents/skills/xbloom-barista/SKILL.md)
          │
    ┌─────┴─────┐
  xbar CLI   xbar-mcp (可选 stdio)
    └─────┬─────┘
          │
  应用服务层 (recipe / brew / journal / community) + 双语引擎 (i18n.py)
    ├── 四层离线硬件校验器 + Float32 研磨提交门
    ├── 双语知识库与精选方案库 (knowledge/) + 文件优先日志与可重建 SQLite 索引 (XBAR_HOME)
    └── 设备会话 + 安全状态机 + 跨进程互斥锁 (flock)
          │
  协议适配层 (xbloom_adapter.py -> xbloom-py) + 独立纯 Python 线帧审查器 (inspector.py)
          │
  字节级传输协议 (Transport)
    ├── SimTransport (敌意有状态固件模拟器，默认)
    ├── ReplayTransport (录制 BLE JSONL 轨迹离线回归)
    └── BleakTransport (macOS / Linux CoreBluetooth / BlueZ Write Without Response)
```

## 架构决策记录（ADR）

| ADR | 核心决策 | 原因与权衡 |
|---|---|---|
| **ADR-001** | Python `>=3.12`（`.python-version = 3.12`）、`src/` 布局、`hatchling`、`xbar` CLI | 最大化 macOS `bleak`/CoreBluetooth 兼容性，同时避免与上游 `xbloom` CLI 命名冲突。 |
| **ADR-002** | 混合协议栈：将 `xbloom-py==0.8.0` 严格隔离在 `protocol/xbloom_adapter.py` 内，自持领域模型、校验器、线帧审查器、传输层与会话层 | 复用上游经真机验证的 blob 编码、CRC16、分片重组与公开社区检索，同时用独立实现审查每一个出站字节。 |
| **ADR-003** | 字节级 `Transport` 接缝（`SimTransport` / `ReplayTransport` / `BleakTransport`） | 确保离线模拟器与真实蓝牙走完全相同的握手（`8100 [185,1]`）、ACK 门控、Pro 模式检查与状态机代码。 |
| **ADR-004** | 独立四层离线校验 + 固件 `float32` 研磨提交门；`validate` 永不静默修改配方（显式使用 `normalize`） | 根治固件静默“沿用旧研磨度”缺陷（`trunc(f32(f32(R)/10 * f32(D))) == sum(wire_pours)`），保证用户确认的参数与蓝牙线字节逐位一致。 |
| **ADR-005** | 严格分离上膛与启动（默认仅上膛；`brew load` / `preset sync` 永不发送启动码；三层禁令防火墙永久拦截 `4506`/`3500`/`4512`/`40524`，默认拦截 `8002`） | 上游 `xbloom-py.ble.build_brew_frames()` 会自动追加 `8002`（立即执行）。本项目显式拼装不可变 `CommandPlan` 并在写入前做字节级审查；仅独立的 `brew start` / MCP `brew_start` 在 `XBAR_HOME/config.toml` 显式开启 `allow_remote_start = true`（开源默认 `false`）且同会话已上膛至 `ui_state=31` 时放行 `8002`，并配备 15 分钟防重复保护与监听期急停信号。 |
| **ADR-006** | A/B/C 三槽全量清单同步 | 社区实测显示单槽写入可能令机器卡在 `RETRY` 且槽位无法可靠回读，三槽全量清单 + 确认哈希 + `E_PRESET_PARTIAL_SYNC` 局部失败追踪让状态完全可预测。 |
| **ADR-007** | 共享知识库与精选方案入 Git（`knowledge/`，含双语 `i18n.en`、两阶段豆性优先推荐与 JSON Schema 防漂移）；个人数据严格置于仓库外 `XBAR_HOME`（原子写 ULID YAML + 相对路径可重建 SQLite） | 开源共享配方资产与个人隐私数据彻底解耦，避免二进制 SQLite 冲突，且支持 `XBAR_HOME` 目录无损迁移与自动修复索引。 |
| **ADR-008** | 中英文双语架构（默认简体中文 `zh`，完整支持 `en`）：人类文本按 `lang` 渲染，机器可读 JSON 键名、枚举与错误码保持英文稳定契约 | 兼顾中文用户日常交互体验与国际开源社区协作、自动化脚本与 Agent 契约稳定性。 |
