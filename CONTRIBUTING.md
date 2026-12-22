# 贡献指南 (`CONTRIBUTING.md`)

简体中文 | [English](docs/en/contributing.md)

欢迎为 `xbloom-barista` 贡献代码、精选冲煮方案、固件实测报告或文档改进！提交 PR 前请先了解本项目的架构不变量与代码规范。

## 一、核心工程不变量（绝不可破坏）

1. **安全边界**：`load` / `preset sync` 绝不可发出任何启动/恢复/执行指令（`8002`、`4506`、`3500`、`4512`、`40524`）。所有出站字节帧必须经过 `protocol/inspector.py` 的防火墙检查。
2. **协议隔离**：仅 `src/xbloom_barista/protocol/xbloom_adapter.py` 与 `src/xbloom_barista/services/community_service.py` 允许导入 `xbloom`；`bleak` 仅允许在 `src/xbloom_barista/transport/bleak_transport.py` 内延迟导入（由自动化测试强制验证）。
3. **独立二次校验**：绝不盲信上游编码器，所有编译后的配方帧必须经 `protocol/inspector.py` 独立反解并验证固件 `float32` 研磨提交门。
4. **个人数据与隐私隔离**：切勿提交个人豆子日志、冲煮记录、本机 CoreBluetooth UUID 或未脱敏的真实设备序列号。
5. **中英文双语规范（默认中文）**：新增文档、知识条目或精选冲煮方案时，主文本采用简体中文，并同步补充英文镜像或 `i18n.en` 对照字段。

## 二、本地开发与代码规范

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 代码格式化与静态检查（CI 强门禁）
ruff format src tests
ruff format --check src tests
ruff check src tests

# 运行完整离线测试套件（含属性测试、敌意模拟器、架构隔离与配方库校验）
pytest -v
```

### Schema 同步要求
如果你修改了 `src/xbloom_barista/domain/models.py` 中的 `Recipe` 模型，必须同步重新导出 JSON Schema，否则 CI 会报错：

```bash
xbar recipe schema > knowledge/schemas/recipe.schema.json
```

## 三、贡献精选冲煮方案（`knowledge/recipes/` 或 `knowledge/archetypes/`）

我们非常欢迎社区沉淀经过思考或真机实测的 xBloom Studio 冲煮方案！请遵循 [knowledge/SCHEMA.md](knowledge/SCHEMA.md)：

1. 通用起点原型放 `knowledge/archetypes/`（`id: archetype-<slug>`），特定产区/品种/经典技法放 `knowledge/recipes/`（`id: recipe-<slug>`）。
2. 提供清晰的中文主字段（`name`、`notes`、`provenance.target_profile`、`provenance.rationale`）、`tags` 检索标签，以及完整的 `i18n.en` 英文对照块。
3. 冰手冲方案请填写 `ice_g`（预置冰量克数），并**诚实标注 `provenance.verified_on_hardware`**：未在真实 xBloom Studio 上实际冲煮验证过请务必填 `false`；如已实测，欢迎同时填写 `firmware_version`。
4. 提交前运行校验命令确认零错误：
   ```bash
   xbar recipe validate knowledge/recipes/<your-recipe>.yaml
   xbar recipe compile knowledge/recipes/<your-recipe>.yaml --show-packets --json
   pytest
   ```

## 四、贡献脱敏蓝牙轨迹（用于离线回归测试）

如果你完成了 [docs/hardware-verification.md](docs/hardware-verification.md) 中的 `H1–H6` 真机验收，欢迎先用内置脱敏命令清理真实序列号并重算合法 CRC16：

```bash
xbar trace sanitize local_traces/h3-load.jsonl -o tests/fixtures/traces/h3-load-sanitized.jsonl --json
```

脱敏后的轨迹可直接用于 `ReplayTransport` 与 CI 离线回归，帮助社区防范固件差异问题。
