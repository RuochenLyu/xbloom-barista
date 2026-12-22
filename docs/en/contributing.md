# Contributing Guide (`CONTRIBUTING.md`)

[简体中文](../../CONTRIBUTING.md) | English

Contributions of code, curated xBloom Studio brew recipes, hardware verification reports, and documentation improvements are warmly welcomed!

## 1. Non-Negotiable Core Invariants

1. **Safety boundary**: `load` and `preset sync` MUST NEVER emit start/resume/execute opcodes (`8002`, `4506`, `3500`, `4512`, `40524`). Every outbound frame passes through `protocol/inspector.py`.
2. **Protocol isolation**: Only `src/xbloom_barista/protocol/xbloom_adapter.py` and `src/xbloom_barista/services/community_service.py` may import `xbloom`. `bleak` must stay lazily imported inside `src/xbloom_barista/transport/bleak_transport.py` (enforced by automated tests).
3. **Independent verification**: Never blindly trust upstream encoders. Every compiled recipe is independently decoded by `protocol/inspector.py` and checked against the IEEE-754 `float32` grind-size commit gate.
4. **Personal data separation**: Never commit personal logs, CoreBluetooth UUIDs, or unsanitized real device serial numbers.
5. **Bilingual standard (Chinese default)**: New docs, knowledge guides, and curated recipes should provide Simplified Chinese default content along with English mirrors (`docs/en/`, `knowledge/en/`) or `i18n.en` blocks.

## 2. Local Development & Code Quality Gates

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

ruff format --check src tests
ruff check src tests
pytest -v
```

If you change `Recipe` fields in `src/xbloom_barista/domain/models.py`, regenerate the tracked JSON Schema:

```bash
xbar recipe schema > knowledge/schemas/recipe.schema.json
```

## 3. Contributing Curated Brew Recipes

See [knowledge/en/SCHEMA.md](../../knowledge/en/SCHEMA.md):
- Generic starter archetypes go in `knowledge/archetypes/` (`id: archetype-<slug>`).
- Specific origin/varietal/method recipes go in `knowledge/recipes/` (`id: recipe-<slug>`).
- Include Chinese default metadata, `tags`, `ice_g` for iced recipes, complete `i18n.en` translations, and truthful `provenance.verified_on_hardware`.
- Validate before submitting:
  ```bash
  xbar recipe validate knowledge/recipes/<your-recipe>.yaml --lang en
  pytest
  ```

## 4. Contributing Sanitized BLE Traces

After completing `H1–H6` in [hardware-verification.md](hardware-verification.md), sanitize captured traces with valid CRC16 recomputation before opening a PR:

```bash
xbar trace sanitize local_traces/h3-load.jsonl -o tests/fixtures/traces/h3-load-sanitized.jsonl --json
```
