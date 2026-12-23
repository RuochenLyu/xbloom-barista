# Contributing

[简体中文](../../CONTRIBUTING.md) | English

Recipes you've brewed and enjoyed on an xBloom Studio are the best contribution you can make. Code fixes, firmware reports, and sanitized BLE traces are also very welcome.

## Contributing a Brew Recipe

1. Follow [knowledge/en/SCHEMA.md](../../knowledge/en/SCHEMA.md). Put general starter archetypes in `knowledge/archetypes/` and specific methods or origin recipes in `knowledge/recipes/`.
2. Include `tags`, `method_name`, and `i18n.en` fields, and set `provenance.verified_on_hardware` honestly (`false` unless you actually brewed it on a machine).
3. Validate before opening a PR:
   ```bash
   xbar recipe validate knowledge/recipes/<your-recipe>.yaml --lang en
   pytest
   ```

## Contributing Code

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

ruff format --check src tests
ruff check src tests
pytest
```

Please keep these guardrails intact:
- **Safety & protocol isolation**: Respect the opcode firewall and adapter isolation rules in [security.md](security.md) and [architecture.md](architecture.md) (enforced by tests).
- **Privacy**: Never commit personal logs, local CoreBluetooth UUIDs, or unsanitized device serials. Run `xbar trace sanitize raw.jsonl -o clean.jsonl --json` before sharing traces.
- **Bilingual & schema sync**: Mirror new docs in both Chinese and English; if you change `Recipe` fields, regenerate `xbar recipe schema > knowledge/schemas/recipe.schema.json`.
