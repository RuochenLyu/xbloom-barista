## 变更说明 / Summary

<!-- 简要说明本次 PR 的动机与核心改动 / Briefly describe what changed and why -->

## 检查清单 / Checklist

- [ ] **安全边界未被破坏**：`load` / `preset sync` 绝不发射任何启动/恢复操作码（`8002`/`4506`/`3500`/`4512`/`40524`）；`4506`/`3500`/`4512`/`40524` 保持全局永久禁发，`8002` 仅在显式开启 `allow_remote_start = true` 的 `brew start` 中放行
- [ ] **协议隔离完整**：未在 `protocol/xbloom_adapter.py` 与 `services/community_service.py`之外导入 `xbloom`；`bleak` 仅在 `transport/bleak_transport.py` 延迟导入
- [ ] **中英文双语对齐**：文档或 `knowledge/` 新增内容已提供中文默认及英文对照（`docs/en/`、`knowledge/en/` 或 `i18n.en`）
- [ ] **个人数据已脱敏**：未包含个人豆子日志、未脱敏真实序列号或 CoreBluetooth UUID
- [ ] **代码质量门禁通过**：已本地通过 `ruff format --check src tests`、`ruff check src tests` 与 `pytest`
- [ ] **Schema 同步**（如修改 `Recipe` 模型）：已重新导出 `knowledge/schemas/recipe.schema.json`
