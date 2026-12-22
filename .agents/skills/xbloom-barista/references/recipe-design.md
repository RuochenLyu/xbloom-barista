# Recipe Authoring & CoT Extraction Reference

## Mandatory Hardware Constraints (xBloom Studio J15)
- `dose_g`: integer grams (`omni`: 5–18 g, `xpod`: 15 g, `other`: 5–25 g, `tea`: 1–5 g).
- `ratio`: denominator `5.0–25.0` (e.g. `16.0` for 1:16).
- `bypass_ml`: must be `0` in v0.1.
- `grinder`: `size` integer `1–80` (raw wire value; ~18.5 µm/step), `rpm` `60–120` step `10`. For pre-ground/external grinder, set `enabled: false`, `size: null`, `rpm: null`.
- `pours`: 1–9 pours (3–5 recommended); per-pour `volume_ml` `1–240` (>127 mL is wire-chunked); `temperature` is `'RT'`, integer `40..95`, or `'BP'` (**96 and 97 are invalid**); `flow_ml_s` `3.0–3.5` (step 0.1); `pattern` in `center | circular | spiral`; `pause_s` `0–59`.
- **Tank limit**: total water `<= 500 mL` unless `water_source = "plumbed"`.
- **Grind-size commit gate**: `sum(pours) == trunc(f32(ratio_byte / 10) * dose_g)`.

## Structured Reasoning Checklist (Keep User-Facing Summary Crisp)
1. **Solubility**: Evaluate roast level + altitude + varietal.
2. **Process**: Washed (hotter, cleaner 90–100 RPM) vs Natural (1–2 °C cooler, coarser +2–4, gentler) vs Anaerobic (86–89 °C, coarser, zero agitation).
3. **Degassing (`days_off_roast`)**: <5 days -> longer bloom pause (40–50 s); 7–28 days -> normal (30–40 s); >30 days -> shorter bloom (20–30 s).
4. **Dripper**: `omni` baseline vs `other` (V60 drains faster -> 2–4 steps finer).
5. **Pour taper**: Step temperature down 1–2 °C on the last pour and consider `center` to keep the finish clean.

## Minimal Valid YAML Template
```yaml
schema_version: 1
id: ethiopia-washed-v1
name: 埃塞水洗 · 明亮花香 v1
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
