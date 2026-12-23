# 参与贡献 (`CONTRIBUTING.md`)

简体中文 | [English](docs/en/contributing.md)

欢迎分享你在 xBloom Studio 上冲过觉得好喝的配方，也欢迎贡献代码、固件测试报告和脱敏蓝牙轨迹。

## 贡献冲煮方案（最简单的方式）

1. 参考 [knowledge/SCHEMA.md](knowledge/SCHEMA.md)，通用起点放 `knowledge/archetypes/`，细分技法或产区方案放 `knowledge/recipes/`。
2. 补齐 `tags`、`method_name` 和 `i18n.en` 英文对照，并诚实填写 `provenance.verified_on_hardware`（没实机冲过请填 `false`）。
3. 提交前验证参数无误：
   ```bash
   xbar recipe validate knowledge/recipes/<your-recipe>.yaml
   pytest
   ```

## 提交代码与开发规范

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

ruff format --check src tests
ruff check src tests
pytest
```

提交代码请遵守以下约定：
- **安全边界与协议隔离**：遵守 [SECURITY.md](SECURITY.md) 与 [docs/architecture.md](docs/architecture.md) 中的指令防火墙和模块隔离规则（由自动化测试检查）。
- **个人隐私分离**：切勿提交个人豆档、冲煮日志、本机蓝牙 UUID 或未脱敏的真实设备序列号；分享抓包前请先跑 `xbar trace sanitize raw.jsonl -o clean.jsonl --json`。
- **双语与 Schema 同步**：新增文档同步提供英文镜像；如果改了 `Recipe` 字段，请重新导出 `xbar recipe schema > knowledge/schemas/recipe.schema.json`。
