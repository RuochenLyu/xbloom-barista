# xBloom AI Barista (`xbloom-barista`)

[简体中文](README.md) | English

> Unofficial, safety-first CLI, Bluetooth LE arm-only controller, bilingual coffee knowledge & curated brew-recipe library, optional MCP server, and Agent Skill for the **xBloom Studio (J15)** pour-over coffee machine.  
> Not affiliated with or endorsed by xBloom.

## What It Does

Built for a seamless **bean-bag photo → AI extraction reasoning → 4-layer hardware validation → local BLE arm-only load → physical confirmation → single-variable tasting refinement** loop:

1. **Bean Identification**: Snap a photo of a coffee bag (e.g. from the Antigravity mobile app) and tell your agent your flavor goal; the bundled Agent Skill ([SKILL.md](.agents/skills/xbloom-barista/SKILL.md)) extracts structured metadata and dynamically tracks `days_off_roast`.
2. **Knowledge Base & Curated Recipes**: Combines the Git-tracked bilingual **Knowledge Base & Curated Recipe Library** ([`knowledge/`](knowledge/en/README.md), featuring 10 starter archetypes and 6 classic/origin recipes), optional unauthenticated **xBloom Community Hub** search, and your personal **Brew Journal** (`XBAR_HOME`).
3. **4-Layer Deterministic Hardware Validation**: Enforces strict schema, dripper bounds, tank capacity (`<= 500 mL`), discrete temperature domain (`RT`, `40–95 °C`, `BP`; `96`/`97` rejected), flow rate (`3.0–3.5 mL/s`), independent wire-frame decoding, and the exact firmware **IEEE-754 float32 grind-size commit gate**.
4. **Arm-Only BLE Load**: `xbar brew load` arms the machine over local BLE and **never** emits a start/hot-water command — you always confirm physically on xBloom Studio.
5. **Single-Variable Tasting Refinement**: Share natural-language tasting impressions after a cup; `xbar refine` runs deterministic bounded refinement rules (including channeling detection when sourness and astringency coexist).

## Safety Model

- **Load and Start are strictly separated.** `xbar brew load` constructs only `[8100, 8102, 8104, 8001/8004]` and passes every outgoing frame through a byte-level forbidden-opcode firewall rejecting `8002`, `4506`, `3500`, and `4512`. Neither CLI nor `xbar-mcp` exposes `brew start`.
- **Offline-first by default.** `--transport` defaults to `sim` (a hostile stateful firmware simulator) until configured to `ble` on your home Mac. Every `--json` envelope includes `transport` and `simulated`.
- **No silent recipe mutation.** `xbar recipe validate` only diagnoses errors; `xbar recipe normalize` produces an explicit, diffable candidate recipe.
- **3-slot preset manifest.** Writing a single A/B/C slot can leave xBloom Studio stuck on `RETRY`; `xbar preset plan` / `xbar preset sync` manage all three slots explicitly with a confirmation hash.
- **Personal data separation.** Beans, brews, telemetry, and device pairing configs live outside Git under `XBAR_HOME` (default `~/.xbloom-barista`).

## Quick Start (Dev Mac — No Physical Machine Needed)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run full offline test suite
pytest

# Environment health check (Chinese default; pass --lang en for English)
xbar doctor --lang en

# Browse curated starter archetypes & recipes
xbar kb archetypes --lang en
xbar kb recipes --lang en
xbar kb search "washed light" --lang en

# Validate & compile a recipe (inspect wire frames + float32 grind commit gate)
xbar recipe validate examples/recipes/ethiopia-washed-v1.yaml --lang en
xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json

# Arm onto the hostile firmware simulator
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport sim --lang en
```

## Home Mac Setup (Real xBloom Studio over Bluetooth LE)

```bash
pip install -e ".[ble,community,dev]"
xbar doctor --lang en
xbar device scan --transport ble
xbar device info --transport ble
xbar device watch --duration 15 --transport ble --record-trace local_traces/h2-watch.jsonl
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble --lang en
```

See [docs/en/home-mac-verification.md](docs/en/home-mac-verification.md) for the staged `H0–H6` hardware acceptance checklist and macOS Bluetooth / Rex remote execution notes.

## Bilingual Support (Default Chinese, Full English)

All docs, knowledge entries, curated recipe metadata, and human-facing CLI summaries default to Simplified Chinese (`zh`) and switch cleanly to English (`en`) via:

- CLI flag: `xbar --lang en ...` or `xbar <cmd> --lang en`
- Env var: `export XBAR_LANG=en`
- Config file: `language = "en"` in `~/.xbloom-barista/config.toml`

Machine-readable JSON keys, enums, and error codes remain canonical English across all locales.

## Repository Layout

```text
xbloom-barista/
├── src/xbloom_barista/     # Domain, i18n, 4-layer validator, xbloom-py adapter, wire inspector,
│                           # Transport (sim/replay/bleak), session, services, journal, CLI, MCP
├── knowledge/              # Git-tracked bilingual hardware facts, drippers, CoT guides, archetypes & recipes
│   ├── schemas/            # Auto-exported recipe.schema.json
│   ├── archetypes/         # 10 starter archetypes (CI L1–L4 verified)
│   ├── recipes/            # 6 curated origin/method recipes (CI L1–L4 verified)
│   └── en/                 # English documentation mirrors
├── .agents/skills/         # Workspace Agent Skill (Antigravity / Claude Code / Codex)
├── examples/               # Sample beans, recipes, and 3-slot preset manifests
├── docs/                   # Architecture ADRs, Home Mac verification guide & English mirrors
└── tests/                  # Unit, Hypothesis property, hostile simulator, architecture & KB tests
```

## Optional MCP Server

```bash
pip install -e ".[mcp]"
xbar-mcp
```

`xbar-mcp` wraps the same `services/` layer over stdio and intentionally **never** registers `brew_start` or raw BLE writes.

## Documentation

- Architecture & ADRs: [docs/en/architecture.md](docs/en/architecture.md) | [简体中文](docs/architecture.md)
- Home Mac Setup & H0–H6 Checklist: [docs/en/home-mac-verification.md](docs/en/home-mac-verification.md) | [简体中文](docs/home-mac-verification.md)
- Recipe Schema & Curation Standard: [knowledge/en/SCHEMA.md](knowledge/en/SCHEMA.md) | [简体中文](knowledge/SCHEMA.md)
- Contributing Guide: [docs/en/contributing.md](docs/en/contributing.md) | [简体中文](CONTRIBUTING.md)
- Security Policy: [docs/en/security.md](docs/en/security.md) | [简体中文](SECURITY.md)
- Changelog: [CHANGELOG.md](CHANGELOG.md)

## Acknowledgements

Built on MIT-licensed community reverse-engineering and coffee workflow projects including `Alshekhi/xbloom-py`, `brAzzi64/xbloom-ble`, `Janczykkkko/xbloom-ble`, `ryunana/xbloom-studio-recipe-skill`, `Saievo/xbloom-CoT-Brew`, and `sevenhu20250927-dot/xbloom-brewflow`.
