# AGENTS.md — xbloom-barista

This repository builds `xbloom-barista` (`xbar` CLI + `xbar-mcp` optional stdio server + bilingual coffee knowledge & curated recipe base + Agent Skill) for the xBloom Studio coffee machine.

## Core Invariants (Never Violate)
1. **Safety boundary**: `load` and `preset sync` MUST NEVER emit any start/resume/execute opcode (`8002`, `4506`, `3500`, `4512`, `40524`). Only the dedicated `brew start` command / MCP `brew_start` tool may emit `8002` (`CMD_EXECUTE`), and ONLY when `allow_remote_start = true` in out-of-repo `XBAR_HOME/config.toml` (default `false`), the user explicitly requested brewing in the current turn, and the recipe was just armed (`ui_state == 31`) in the same BLE session. Opcodes `4506`, `3500`, `4512`, and `40524` remain permanently forbidden everywhere. All outgoing wire frames go through `protocol/inspector.py`'s opcode firewall.
2. **Protocol isolation**: Only `src/xbloom_barista/protocol/xbloom_adapter.py` and `src/xbloom_barista/services/community_service.py` may import `xbloom`. Keep `bleak` lazily imported inside `transport/bleak_transport.py` (enforced by AST tests).
3. **Independent verification**: Never trust upstream encoders blindly. Every compiled recipe is independently decoded by `protocol/inspector.py` and checked against the firmware float32 grind-size commit gate.
4. **Personal data separation**: Personal beans, brews, telemetry, and device configs live outside this repo under `XBAR_HOME` (default `~/.xbloom-barista`). Never commit personal logs, real device serials, or CoreBluetooth UUIDs.
5. **Bilingual open-source standard (default Chinese)**: Docs, knowledge base, curated recipes (`knowledge/archetypes/`, `knowledge/recipes/`), and human-facing CLI summaries default to Simplified Chinese (`zh`) with English mirrors (`docs/en/`, `knowledge/en/`, `i18n.en`, `--lang en`). Machine-readable JSON keys, enums, and error codes stay canonical English.
6. **Schema & Recipe data hygiene**: Keep `knowledge/schemas/recipe.schema.json` in sync with `xbar recipe schema`. Every curated YAML in `knowledge/archetypes/` and `knowledge/recipes/` must pass L1–L4 validation and provide `tags` + `i18n.en`.
7. **Skill location**: The canonical Agent Skill is `.agents/skills/xbloom-barista/SKILL.md`.

## Common Commands
- Format check: `.venv/bin/ruff format --check src tests`
- Lint: `.venv/bin/ruff check src tests`
- Run offline tests: `.venv/bin/pytest`
- Validate a recipe: `.venv/bin/xbar recipe validate knowledge/recipes/methods/ratio-1-17-five-pour-balanced.yaml --json`
- Regenerate recipe JSON schema: `.venv/bin/xbar recipe schema > knowledge/schemas/recipe.schema.json`
