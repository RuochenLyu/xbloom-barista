# 配方设计与 CoT 萃取参考 (`recipe-design.md`)

## 强制硬件约束（xBloom Studio J15）
- `dose_g`：整数克（`omni`: 5–18 g，`xpod`: 15 g，`other`: 5–25 g，`tea`: 1–5 g）。
- `ratio`：粉水比分母 `5.0–25.0`（如 `16.0` 表示 1:16）。
- `bypass_ml`：当前版本必须为 `0`。
- `grinder`：`size` 整数 `1–80`（协议原始刻度，每格约 18.5 µm），`rpm` `60–120` 步进 `10`。若用外置磨豆机或咖啡粉，设置 `enabled: false`、`size: null`、`rpm: null`。
- `pours`：1–9 段（手冲推荐 3–5 段）；单段 `volume_ml` `1–240`（超过 127 mL 线层自动分块）；`temperature` 为 `'RT'`、整数 `40..95` 或 `'BP'`（**96 和 97 非法**）；`flow_ml_s` `3.0–3.5`（步进 0.1）；`pattern` 为 `center | circular | spiral`；`pause_s` `0–59`。
- **水箱硬上限**：非直饮管路模式总水量 `<= 500 mL`。
- **研磨提交门**：`sum(pours) == trunc(f32(ratio_byte / 10) * dose_g)`。

## 结构化推理清单（面向用户保持简洁）
1. **溶解度**：结合烘焙度、海拔与品种判断热能与研磨起点。
2. **处理法**：水洗（高水温、90–100 RPM 清澈）vs 日晒（降 1–2 °C、粗 +2–4 格、柔和）vs 厌氧（86–89 °C、偏粗、关闭震动）vs 低因（86–88 °C、60–66 格、低搅动）。
3. **养豆天数（`days_off_roast`）**：<5 天延长闷蒸至 40–50 s；7–28 天标准 30–40 s；>30 天缩短至 20–30 s。
4. **滤杯差异**：`omni` 平底为基准，`other`（V60/折纸锥形）下水更快需调细 2–4 格。
5. **尾段收口**：浅/中烘末段降温 1–2 °C 并改用 `center` 中心注水，减少尾段干涩。

## 最小合法 YAML 模板
```yaml
schema_version: 1
id: ethiopia-washed-v1
name: 埃塞水洗 · 明亮花香 v1
method_name: 四段阶梯降温
bean_id: bean_...
device: xbloom-studio
dripper: omni
dose_g: 15
ratio: 16.0
bypass_ml: 0
grinder:
  enabled: true
  size: 55
  rpm: 100
pours:
  - {label: bloom, volume_ml: 45, temperature: 93, flow_ml_s: 3.0, pattern: center, pause_s: 35}
  - {label: main-1, volume_ml: 65, temperature: 93, flow_ml_s: 3.2, pattern: spiral, pause_s: 15}
  - {label: main-2, volume_ml: 70, temperature: 92, flow_ml_s: 3.2, pattern: circular, pause_s: 15}
  - {label: finish, volume_ml: 60, temperature: 91, flow_ml_s: 3.0, pattern: center, pause_s: 0}
```
