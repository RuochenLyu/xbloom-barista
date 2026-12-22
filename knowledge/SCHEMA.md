# 冲煮方案数据规范与整理标准 (`SCHEMA.md`)

简体中文 | [English](en/SCHEMA.md)

为了确保开源社区整理沉淀下来的每一份 **xBloom Studio** 冲煮方案都具备**可复现、可检索、可双语展示、可直接安全上膛**的工程质量，所有存放于 `knowledge/archetypes/` 与 `knowledge/recipes/` 的 YAML 文件必须遵守以下规范。

## 1. Archetype 与 Recipe 的边界

| 目录 | 定位 | 命名约定 | `provenance.source` |
|---|---|---|---|
| `knowledge/archetypes/` | **通用起点原型**（按处理法、烘焙度、滤杯或冷热场景划分） | `archetype-<slug>` | `archetype` |
| `knowledge/recipes/` | **精选冲煮方案**（特定产区/品种/经典冲煮技法，如 4:6、耶加雪菲、瑰夏、日式冰手冲） | `recipe-<slug>` | `curated` |

## 2. 必填与推荐字段

标准机器可读 Schema 见 [recipe.schema.json](schemas/recipe.schema.json)（可通过 `xbar recipe schema` 重新导出，CI 会校验二者完全一致）。

### 核心冲煮字段（强校验）
- `schema_version`: 固定为 `1`
- `id`: 全局唯一安全标识符（仅限 `[A-Za-z0-9._-]`，禁止路径穿越；建议小写字母、数字、连字符）
- `name`: 默认**简体中文**方案名称（简洁可读，建议包含风味或技法定位）
- `device`: 固定为 `xbloom-studio`
- `dripper`: `omni` | `other` | `xpod` | `tea`
- `dose_g`: 整数粉量（克），须落入对应滤杯范围（`omni`: `5..18`、`xpod`: `15`、`other`: `5..25`）
- `ratio`: 粉水比分母（`5.0..25.0`，步进 `0.1`，如 `16.0` 表示 `1:16`）
- `bypass_ml`: 当前版本必须为 `0`
- `ice_g`: 冰手冲预置冰量（可选整数克，`0..300`，所有冰萃方案推荐填写）
- `grinder`:
  - 启用研磨：`enabled: true`，`size: 1..80`，`rpm: 60..120`（步进 `10`）
  - 免研磨/外置磨豆机：`enabled: false`，`size: null`，`rpm: null`
- `pours`: 1–9 段（手冲推荐 3–5 段），每段包含：
  - `volume_ml`: `1..240`（超过 `127 mL` 会在协议层自动拆分为 `<=127 mL` 子块）
  - `temperature`: `'RT'`、`40..95` 整数 °C 或 `'BP'`（**96 和 97 为非法值**）
  - `flow_ml_s`: `3.0..3.5`（步进 `0.1`）
  - `pattern`: `center` | `circular` | `spiral`
  - `pause_s`: `0..59`（末段一般为 `0`）
  - `agitate_before` / `agitate_after`: 布尔值（默认 `false`）

### 开源整理与双语字段（社区方案必填）
- `tags`: 检索标签列表（中英通用小写英文关键词为主，如 `["washed", "light", "omni", "hot", "floral"]`）
- `suitability`: 可选结构化适用性元数据（`roast_levels`、`processes`、`brew_style`，供两阶段推荐引擎精确匹配）
- `provenance`:
  - `source`: `archetype` 或 `curated`
  - `author`: 整理者或方法论署名（如 `xbloom-barista`、`Tetsu Kasuya inspired`）
  - `method`: 冲煮流派/结构标签（如 `4-pour-taper`、`four-six-5pour`、`flash-iced`）
  - `verified_on_hardware`: **诚实标注**是否已在真机固件上实测验证（未实测必须填 `false`）
  - `firmware_version`: 实测通过时的固件版本（可选，如 `V12.0D.500`）
  - `target_profile`: 默认中文目标风味描述
  - `rationale`: 默认中文萃取逻辑说明
- `notes`: 默认中文适用豆型与准备提示（例如冰手冲的预置冰量）
- `i18n.en`: 完整英文对照块（`name`、`notes`、`target_profile`、`rationale`），确保英文用户与英文检索同样获得高质量体验。

## 3. 硬件提交门（Float32 Commit Gate）硬约束

xBloom Studio 固件只有在满足以下单精度浮点等式时才会提交新研磨度，否则会静默沿用上一杯研磨度：

$$\operatorname{trunc}\!\left(\operatorname{f32}\!\left(\frac{\operatorname{f32}(\text{ratio\_byte})}{\operatorname{f32}(10.0)} \times \operatorname{f32}(\text{dose\_g})\right)\right) = \sum \text{wire\_pours}$$

并且水箱模式下总注水量必须 `<= 500 mL`。

## 4. 提交前的自动化自检

```bash
# 1. 四层校验 + float32 提交门检查
xbar recipe validate knowledge/recipes/<your-recipe>.yaml

# 2. 编译检查蓝牙线帧（确认 contains_start_opcode == false）
xbar recipe compile knowledge/recipes/<your-recipe>.yaml --show-packets --json

# 3. 验证可按 YAML id 查阅并导出
xbar kb show <your-recipe-id>
xbar kb export <your-recipe-id>

# 4. 运行全量测试套件（自动校验所有 knowledge 配方与双语元数据）
pytest
```
