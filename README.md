# xBloom AI Barista (`xbloom-barista`)

> Unofficial, safety-first CLI, BLE controller, coffee knowledge base, optional MCP server, and Agent Skill for the **xBloom Studio** pour-over coffee machine.
> Not affiliated with or endorsed by xBloom.

## What It Does

Designed for a seamless **photo → AI extraction reasoning → hardware-verified recipe → local BLE load → tasting refinement** loop:

1. Snap a photo of a coffee bean bag (e.g. from the Antigravity mobile app) and tell your agent your mood/taste preference.
2. The agent uses the bundled **Agent Skill** (`.agents/skills/xbloom-barista/SKILL.md`), shared coffee **Knowledge Base** (`knowledge/`), optional unauthenticated **xBloom Community Hub** search, and your personal **Brew Journal** (`XBAR_HOME`) to design a tailored recipe.
3. `xbar` enforces **4-layer deterministic hardware validation** — including the exact firmware **float32 grind-size commit gate**, discrete temperature domain (`RT`, `40–95°C`, `BP`), flow rate (`3.0–3.5 mL/s`), water tank limit (`<= 500 mL`), and independent wire-frame inspection.
4. `xbar brew load` pushes the recipe over local Bluetooth LE (**arm-only** — it never sends a start/hot-water command; you confirm physically on the machine).
5. After tasting, tell the agent what you tasted; `xbar` logs the feedback and runs deterministic single-variable refinement rules for the next cup.

## Safety Model

- **Load and Start are strictly separated.** `xbar brew load` constructs only `[8100, 8102, 8104, 8001/8004]` and passes every outgoing frame through a byte-level forbidden-opcode guard that rejects execute/start opcodes (`8002`, `4506`, `3500`, `4512`).
- **Offline-first by default.** `--transport` defaults to `sim` (a hostile stateful firmware simulator) unless explicitly set to `ble` or configured on your home Mac. Every `--json` response includes `transport` and `simulated` so agents never confuse a dry-run or simulation with a real machine push.
- **No silent recipe mutation.** `xbar recipe validate` only diagnoses errors; `xbar recipe normalize` produces an explicit, diffable candidate recipe.
- **3-slot preset manifest.** Writing only one A/B/C slot can leave xBloom Studio stuck on `RETRY`; `xbar preset plan` / `xbar preset sync` manage all three slots explicitly.

## Quick Start (Dev Mac — No Physical Machine Needed)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run full offline test suite (unit + property + hostile simulator + CLI contract)
pytest

# Inspect environment
xbar doctor --json

# Validate & compile a recipe (inspect wire frames + float32 grind commit gate)
xbar recipe validate examples/recipes/ethiopia-washed-v1.yaml --json
xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json

# Load onto the hostile firmware simulator (no real BLE needed)
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport sim --json
```

## Home Mac Setup (Real xBloom Studio over Bluetooth LE)

```bash
pip install -e ".[ble,community,dev]"
xbar doctor
xbar device scan --transport ble
xbar device info --transport ble
xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble
```

See [docs/home-mac-verification.md](docs/home-mac-verification.md) for the staged `H0–H6` hardware acceptance checklist and macOS Bluetooth / Rex remote execution notes.

## Repository Layout

```text
xbloom-barista/
├── src/xbloom_barista/     # Domain, 4-layer validator, xbloom-py adapter, wire inspector,
│                           # Transport (sim/replay/bleak), session, services, journal, CLI, MCP
├── knowledge/              # Shared Git-tracked device facts, drippers, CoT guide, archetypes
├── .agents/skills/         # Workspace Agent Skill (Antigravity / Claude Code / Codex)
├── examples/               # Sample beans, recipes, and 3-slot preset manifests
├── docs/                   # Synthesized architecture ADRs and home-Mac verification guide
└── tests/                  # Unit, Hypothesis property, hostile simulator, and CLI contract tests
```

## Optional MCP Server

```bash
pip install -e ".[mcp]"
xbar-mcp
```

`xbar-mcp` wraps the same internal `services/` layer over stdio and intentionally **never** registers `brew_start` or raw BLE writes.

## Acknowledgements

Built on community reverse-engineering and MIT-licensed open-source work including `Alshekhi/xbloom-py`, `brAzzi64/xbloom-ble`, `Janczykkkko/xbloom-ble`, `ryunana/xbloom-studio-recipe-skill`, `Saievo/xbloom-CoT-Brew`, and `sevenhu20250927-dot/xbloom-brewflow`.
