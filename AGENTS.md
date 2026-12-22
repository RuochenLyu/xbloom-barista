# AGENTS.md — xbloom-barista

This repository builds `xbloom-barista` (`xbar` CLI + `xbar-mcp` optional stdio server + coffee knowledge base + Agent Skill) for the xBloom Studio coffee machine.

## Core Invariants (Never Violate)
1. **Safety boundary**: `load` MUST NEVER emit start/execute opcodes (`8002`, `4506`, `3500`, `4512`). All outgoing wire frames go through `protocol/inspector.py`'s forbidden-opcode check.
2. **Protocol isolation**: Only `src/xbloom_barista/protocol/xbloom_adapter.py` and `src/xbloom_barista/services/community_service.py` may import `xbloom`. Keep `bleak` lazily imported inside `transport/bleak_transport.py`.
3. **Independent verification**: Never trust upstream encoders blindly. Every compiled recipe is independently decoded by `protocol/inspector.py` and checked against the firmware float32 grind-size commit gate.
4. **Personal data separation**: Personal beans, brews, telemetry, and device configs live outside this repo under `XBAR_HOME` (default `~/.xbloom-barista`). Never commit personal logs or CoreBluetooth UUIDs.
5. **Skill location**: The canonical Agent Skill is `.agents/skills/xbloom-barista/SKILL.md`.

## Common Commands
- Run offline tests: `.venv/bin/pytest`
- Lint: `.venv/bin/ruff check src tests`
- Validate an archetype: `.venv/bin/xbar recipe validate knowledge/archetypes/washed-light-bright.yaml --json`
