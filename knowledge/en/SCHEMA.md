# Brew Recipe Data Schema & Curation Standard (`SCHEMA.md`)

[简体中文](../SCHEMA.md) | English

To keep every **xBloom Studio** brew recipe curated in this open-source repository reproducible, searchable, bilingual, and safe to arm on real hardware, all YAML files under `knowledge/archetypes/` and `knowledge/recipes/` must follow this standard.

## 1. Archetypes vs. Curated Recipes

| Directory | Purpose | ID Convention | `provenance.source` |
|---|---|---|---|
| `knowledge/archetypes/` | **Generic starter archetypes** (by process, roast level, dripper, or hot/iced) | `archetype-<slug>` | `archetype` |
| `knowledge/recipes/` | **Curated recipes** (specific origin/varietal/method profiles such as 4:6, Yirgacheffe, Geisha, Japanese flash iced) | `recipe-<slug>` | `curated` |

## 2. Core & Bilingual Metadata Fields

The authoritative machine-readable JSON Schema lives at [recipe.schema.json](../schemas/recipe.schema.json) (exported via `xbar recipe schema` and drift-checked in CI).

### Core Brew Parameters (Strict Validation)
- `schema_version`: `1`
- `id`: unique safe identifier (`[A-Za-z0-9._-]`, no path traversal; lowercase slug recommended)
- `name`: default **Simplified Chinese** display name
- `device`: `xbloom-studio`
- `dripper`: `omni` | `other` | `xpod` | `tea`
- `dose_g`: integer grams within dripper bounds (`omni`: `5..18`, `xpod`: `15`, `other`: `5..25`)
- `ratio`: denominator `5.0..25.0` in `0.1` steps (e.g., `16.0` for `1:16`)
- `bypass_ml`: must be `0` in current release
- `ice_g`: optional integer server ice weight in grams (`0..300`, recommended on all iced recipes)
- `grinder`: `enabled: true` (`size: 1..80`, `rpm: 60..120` step `10`) or `enabled: false` (`size: null`, `rpm: null`)
- `pours`: 1–9 pours (3–5 recommended), each with `volume_ml` (`1..240`), `temperature` (`'RT'`, `40..95`, or `'BP'`; `96` and `97` are invalid), `flow_ml_s` (`3.0..3.5` step `0.1`), `pattern` (`center | circular | spiral`), `pause_s` (`0..59`).

### Open-Source Curation & Bilingual Fields
- `tags`: searchable lowercase tags (e.g., `["washed", "light", "omni", "hot", "floral"]`)
- `suitability`: optional structured applicability block (`roast_levels`, `processes`, `brew_style`) for the two-stage recommender
- `provenance`: `source`, `author`, `method`, `verified_on_hardware` (must be truthfully set to `false` until verified on a physical unit), `firmware_version`, `target_profile` (Chinese default), `rationale` (Chinese default)
- `notes`: Chinese default preparation/usage notes
- `i18n.en`: English localization block (`name`, `notes`, `target_profile`, `rationale`)

## 3. Firmware Float32 Commit Gate

All curated recipes MUST satisfy the exact IEEE-754 float32 grind-size commit gate (`trunc(f32(f32(ratio_byte)/10 * f32(dose_g))) == sum(wire_pours)`) and stay within the 500 mL tank cap.

## 4. Verification Before Opening a PR

```bash
xbar recipe validate knowledge/recipes/<your-recipe>.yaml --lang en
xbar recipe compile knowledge/recipes/<your-recipe>.yaml --show-packets --json
xbar kb show <your-recipe-id> --lang en
pytest
```
