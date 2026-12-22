# xBloom AI Barista (`xbloom-barista`)

[简体中文](README.md) | English

[![CI](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml/badge.svg)](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Curated Recipes](https://img.shields.io/badge/curated%20recipes-41%20CI%20validated-c67c4e.svg)](knowledge/en/CATALOG.md)
[![Safety](https://img.shields.io/badge/BLE%20mode-arm--only%20safe-2ea44f.svg)](docs/en/security.md)

> **An open-source bilingual xBloom Studio (J15) brew-recipe & extraction knowledge base, AI barista Agent Skill, and safety-first local Bluetooth LE arm-only controller (CLI + MCP).**  
> Unofficial community project — not affiliated with or endorsed by xBloom.

---

## Quick Routing by Goal

Whether you just want **reliable, math-verified xBloom Studio pour-over recipes** or a complete **bean-bag photo → AI reasoning → BLE arm-only load → tasting refinement** loop, jump straight to what you need:

| What you want to do | Python required? | Start here |
|---|---|---|
| ☕ **Browse 41 validated pour-over recipes & extraction guides** | **No** (read on GitHub) | [41-Recipe Catalog](knowledge/en/CATALOG.md) · [Knowledge Portal](knowledge/en/README.md) · [CoT Framework](knowledge/en/extraction/cot-framework.md) |
| 🤖 **Use an AI barista from bean photos to single-variable dial-in** | `xbar` + Skill / MCP | [Agent Skill](.agents/skills/xbloom-barista/SKILL.md) · [CLI & MCP Guide](docs/en/cli-and-mcp.md) |
| 💻 **Validate/scale recipes, arm over BLE, or sync A/B/C presets** | `xbar` (Python 3.12+) | [Quick Start](#quick-start) · [Hardware Checklist H0–H6](docs/en/hardware-verification.md) |
| 🛠️ **Inspect J15 protocol, contribute recipes, or share sanitized traces** | Optional | [Architecture & ADRs](docs/en/architecture.md) · [Recipe Schema](knowledge/en/SCHEMA.md) · [Contributing](docs/en/contributing.md) |

---

## End-to-End AI Barista Loop

```text
  📷 Snap coffee bag photo / describe beans
           │
           ▼
  🫘 Save bean profile (auto-tracks days_off_roast outside Git in XBAR_HOME)
           │
           ▼
  📚 Two-stage bean-first reasoning (41 local recipes + past high-rated cups + 2,000+ Hub)
           │
           ▼
  ✅ 4-layer deterministic validation (Schema → Dripper/Tank → Temp Domain → Wire & float32 Gate)
           │
           ▼
  📡 Arm-only BLE load (8100/8102/8104/8001 only — never auto-pours, verifies grind readback)
           │
           ▼
  👆 Physical confirmation on machine  ──▶  🗣️ Natural-language tasting notes  ──▶  🎯 Single-variable next-cup refinement
```

---

## ⭐ Highlight: Bilingual Brew Recipe Library & Coffee Knowledge Base (`knowledge/`)

Beyond code, this repository curates a **standalone, browseable, CI-verified coffee knowledge base** for **xBloom Studio (J15)**:

### Why this recipe library is uniquely reliable
1. **Zero hardware-gotcha recipes**: Informal recipes shared online often violate the discrete temperature domain (`96`/`97 °C` invalid), exceed the 500 mL tank cap, or fail the firmware **IEEE-754 `float32` grind-size commit gate** (causing the machine to silently reuse the previous cup's grind setting!). Every one of the **41 YAML recipes** here passes 4-layer CI validation and independent byte-level decoding.
2. **Breadth across daily favorites and specialty techniques**:
   - **10 Starter Archetypes** ([`knowledge/archetypes/`](knowledge/archetypes/)): washed light, fruity natural, honey, anaerobic controlled, dark low-bitterness, iced pour-over, V60, decaf, external grinder no-grind (`8004`), and official xPod.
   - **31 Curated Recipes** ([`knowledge/recipes/`](knowledge/recipes/)): organized into **Methods (12) · Origins & Varietals (10) · Iced & Flash-Brew (5) · Drippers & Carafe (4)**.
   - **Live unauthenticated bridge to 2,000+ xBloom Official & Community recipes**: install `[community]` and run `xbar community search / show / import` to pull and validate Hub recipes as local YAML.
3. **Bilingual + Honest Provenance**: Every curated YAML ships with Simplified Chinese default prose, complete `i18n.en` translations, strict [`recipe.schema.json`](knowledge/schemas/recipe.schema.json) validation, and truthful `verified_on_hardware` flags.
4. **Structured Hardware & Extraction Guides**: Includes the [6-Dimension CoT Framework](knowledge/en/extraction/cot-framework.md), [48mm Burr Grind & 60–120 RPM Guide](knowledge/en/extraction/grind-and-rpm.md), [Sensory Refinement Matrix](knowledge/en/extraction/sensory-refinement.md), [Dripper Profiles](knowledge/drippers/), and [Known J15 Hardware/BLE Quirks](knowledge/en/devices/known-issues.md).

### Featured Curated Recipes (See all 41 in [`knowledge/en/CATALOG.md`](knowledge/en/CATALOG.md))

| Style / Use Case | Recipe (click YAML) | Dripper | Dose / Ratio / Water | Pours | Grind / RPM | Cup Profile |
|---|---|---|---|---|---|---|
| **Daily 1:17 Flagship** | [1:17 Classic 5-Pour · Balanced Baseline](knowledge/recipes/methods/ratio-1-17-five-pour-balanced.yaml) | Omni | 15g · 1:17 · 255mL | 5 | 56 / 100 RPM | Open aromatics, clean sweetness & acidity |
| **Sweet Coarse 1:17** | [1:17 5-Pour · Coarse & Long-Bloom Sweet](knowledge/recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) | Omni | 15g · 1:17 · 255mL | 5 | 66 / 60 RPM | 50s bloom + 95→89°C taper; fines-tolerant sweetness |
| **High-Clarity 1:17** | [1:17 5-Pour · 120 RPM Floral Clarity](knowledge/recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) | Omni | 15g · 1:17 · 255mL | 5 | 54 / 120 RPM | High thermal energy + 120 RPM citrus/floral lift |
| **Popular Flash Iced** | [Omni 1:12 Iced Coffee 5-Pour](knowledge/recipes/iced/omni-iced-1-12-five-pour.yaml) | Omni | 15g · 1:12 · 180mL | 5 | 50 / 100 RPM | Over 100g solid ice for fuller fruit sweetness |
| **Variable-Temp Aroma** | [Samo Bloom (65°C Low-Temp Bloom) 4-Pour](knowledge/recipes/methods/samo-bloom-low-temp-aroma.yaml) | Omni | 15g · 1:16 · 240mL | 4 | 54 / 100 RPM | Uses instant heater stepping to lock volatile florals |
| **4:6 Method** | [4:6 Adapted · Sweet 5-Pour](knowledge/recipes/methods/four-six-sweet-5pour.yaml) | Omni | 15g · 1:15 · 225mL | 5 | 58 / 80 RPM | 35+55mL sweet front-split (bright variant also included) |
| **Dark Roast Low-Bitter** | [Osmotic Flow · Dark Caramel 3-Pour](knowledge/recipes/methods/osmotic-flow-dark-sweet.yaml) | Omni | 16g · 1:14 · 224mL | 3 | 68 / 60 RPM | Center-only 85→83°C gentle dark extraction |
| **Third-Party Dripper** | [V60 Conical · 1:17 5-Pour High-Clarity](knowledge/recipes/drippers/v60-1-17-five-pour-clarity.yaml) | Other | 15g · 1:17 · 255mL | 5 | 51 / 100 RPM | V60/Origami (Kalita, 24g carafe & xPod also included) |

> 💡 **Two-Stage Bean-First Recommender**: Configure your personal baseline (`preferred_ratio = 17.0`, `preferred_pours = 5`) in `config.toml`. `xbar context` hard-filters hot/iced, dripper, grinder mode, and water cap first, ranks by roast & process solubility, and applies personal preferences **only among roast-compatible candidates** — never pushing a 94°C light 1:17 recipe onto dark Mandheling or iced brews.

---

## 🛡️ Safety-First Hardware Boundaries

Because `xbloom-barista` talks to an appliance with an instant heater and motorized burrs, physical safety always outweighs convenience (see [docs/en/security.md](docs/en/security.md)):

| Hazard | Enforced Mitigation |
|---|---|
| **Unattended hot-water or grinder start** | `brew load` builds only `[8100, 8102, 8104, 8001/8004]`; byte-level firewall blocks all start/resume opcodes (`8002`, `4506`, `3500`, `4512`, `40524`); neither CLI nor MCP exposes `brew start`. |
| **Silent "stale grind" firmware bug** | Offline L4 validator enforces `trunc(f32(ratio_byte/10) * dose_g) == sum(pours)`; post-load `MachineInfo` readback verifies grind update and automatically sends `8017` unload on mismatch (`E_GRIND_NOT_COMMITTED`). |
| **Mid-brew tank dry-run (>500 mL)** | Hard 500 mL cap by default; >500 mL is permitted ONLY when **both** local config and live machine status confirm plumbed/tap water supply. |
| **Single-slot write `RETRY` lockup** | Presets enforce a full 3-slot `A/B/C` manifest with `plan_hash` confirmation; mid-sync failure surfaces `E_PRESET_PARTIAL_SYNC` with per-slot status. |
| **Confusing simulator with real hardware** | Defaults to hostile offline simulator `sim`; never silently falls back from `ble`; every `--json` envelope carries `transport` & `simulated`; bad `config.toml` fails loudly with `E_CONFIG` (exit `8`). |
| **Leaking personal logs or serials** | Personal beans, brews & device bindings live outside Git in `XBAR_HOME` (`~/.xbloom-barista`); built-in `xbar doctor --redact` and CRC-preserving `xbar trace sanitize`. |

---

## Quick Start

### Option 1: Browse Recipes & Guides Directly (Zero Install)
Start at [knowledge/en/README.md](knowledge/en/README.md) (scenario quick-picker) or [knowledge/en/CATALOG.md](knowledge/en/CATALOG.md) (all 41 recipes) to inspect exact pour volumes, temperatures, flow rates, patterns, pauses, and extraction notes.

### Option 2: Install `xbar` CLI (Offline Simulator)

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 1. Health check (Chinese default; pass --lang en for English, --redact to mask paths)
xbar doctor --lang en

# 2. Browse, search, inspect, and export curated recipes by YAML id
xbar kb recipes --ratio 17 --pours 5 --lang en
xbar kb search "washed light" --lang en
xbar kb show recipe-1-17-five-pour-balanced --lang en
xbar kb export recipe-1-17-five-pour-balanced -o my-recipe.yaml

# 3. Validate & compile wire frames (verify float32 commit gate & zero start opcodes)
xbar recipe validate my-recipe.yaml --lang en
xbar recipe compile my-recipe.yaml --show-packets --json

# 4. Dry-run full arm + grind readback against the hostile firmware simulator
xbar brew load my-recipe.yaml --transport sim --lang en

# 5. Run full offline suite (94 tests: unit, Hypothesis, hostile sim, MCP & KB gates)
pytest
```

> **Live search & import across 2,000+ official/community Hub recipes** (requires `[community]` extra):
> ```bash
> pip install -e ".[community]"
> xbar community search "1:17" --source official --lang en --json
> xbar community import 1065 -o hub-recipe.yaml --json
> ```

### Option 3: Connect to a Real xBloom Studio (Bluetooth LE)

```bash
pip install -e ".[ble,community,mcp,dev]"

# Fully close the xBloom Coffee phone app first (single BLE central limit)
xbar device scan --transport ble
xbar device info --transport ble
xbar device watch --duration 15 --transport ble --record-trace local_traces/h2-watch.jsonl
xbar brew load my-recipe.yaml --transport ble --lang en
```

Follow the staged hardware acceptance checklist in [docs/en/hardware-verification.md](docs/en/hardware-verification.md) (`H0–H6`) on your first real-machine run.

### Option 4: Connect AI Agents (Agent Skill / MCP Server)

- **Agent Skill (Antigravity / Claude Code / Codex)**: Auto-discovered from [`.agents/skills/xbloom-barista/SKILL.md`](.agents/skills/xbloom-barista/SKILL.md). Share a coffee bag photo and flavor preference to run the full loop.
- **Optional stdio MCP Server (`xbar-mcp`)**: Supports both `mcp 2.x` (`MCPServer`) and `mcp 1.x` (`FastMCP`) with the exact same arm-only boundaries:
  ```bash
  pip install -e ".[mcp]"
  xbar-mcp
  ```
  See [docs/en/cli-and-mcp.md](docs/en/cli-and-mcp.md) for the complete command, config, and MCP tool reference.

---

## Personal Config & Bilingual Switching (`~/.xbloom-barista/config.toml`)

```toml
default_transport = "sim"      # Set to "ble" for default live BLE hardware
water_source = "tank"          # "tank" (500 mL hard cap) or "plumbed"
default_dripper = "omni"       # "omni" | "other" | "xpod"
preferred_ratio = 17.0         # Personal favorite ratio (boosted inside roast-compatible pool)
preferred_pours = 5            # Personal favorite pour count
language = "en"                # "zh" (default) or "en"
# device_name = "XBLOOM ..."   # Disambiguates when multiple Studios are nearby
```

Language precedence: `--lang zh|en` > `XBAR_LANG` > `config.toml` > default `zh`. Machine-readable JSON keys, enums, and error codes stay canonical English across all locales.

---

## Repository Organization

Clean separation across **shared coffee knowledge**, **AI Agent Skill**, **Python engineering layers**, and **private out-of-repo personal data**:

```text
xbloom-barista/                         # 🔓 Open-source Git repo (code + shared knowledge)
├── knowledge/                          # ⭐ Shared knowledge & 41 CI-validated recipes (bundled in wheel)
│   ├── README.md / CATALOG.md          #    Scenario quick-picker + 41-recipe catalog
│   ├── SCHEMA.md / schemas/            #    Curation standard + drift-checked recipe.schema.json
│   ├── archetypes/ (10)                #    Starter archetypes (process / roast / dripper / no-grind)
│   ├── recipes/ (31)                   #    Curated: methods(12) / origins(10) / iced(5) / drippers(4)
│   ├── extraction/                     #    CoT framework, 48mm burr grind/RPM, sensory refinement
│   ├── devices/ & drippers/            #    J15 specs, known quirks, dripper profiles
│   └── en/                             #    Complete English mirrors
├── .agents/skills/xbloom-barista/      # 🤖 AI barista Agent Skill (SOP & safety references)
├── src/xbloom_barista/                 # ⚙️ Python package (xbar CLI + xbar-mcp + inspector + sim)
├── docs/ (+ docs/en/)                  # 📖 CLI/MCP guide, ADRs, H0–H6 hardware checklist
├── examples/                           # 📋 Sample beans, recipes, and A/B/C 3-slot manifests
└── tests/                              # 🧪 94 offline / property / hostile-sim / MCP / KB tests

~/.xbloom-barista/ (XBAR_HOME)          # 🔒 Personal private data (never committed to code repo)
├── config.toml                         #    Preferences, default transport & device binding
├── beans/ & recipes/ & brews/          #    ULID YAML files (Git-sync friendly, zero binary conflicts)
├── telemetry/                          #    Recorded JSONL telemetry logs
└── index.sqlite3                       #    Portable relative-path SQLite index (`xbar data reindex`)
```

---

## Documentation Index

| Topic | English | 简体中文（默认） |
|---|---|---|
| Knowledge Portal & Scenario Picker | [knowledge/en/README.md](knowledge/en/README.md) | [knowledge/README.md](knowledge/README.md) |
| All 41 Curated Brew Recipes | [knowledge/en/CATALOG.md](knowledge/en/CATALOG.md) | [knowledge/CATALOG.md](knowledge/CATALOG.md) |
| Recipe Schema & Curation Standard | [knowledge/en/SCHEMA.md](knowledge/en/SCHEMA.md) | [knowledge/SCHEMA.md](knowledge/SCHEMA.md) |
| CLI, Config & MCP Reference | [docs/en/cli-and-mcp.md](docs/en/cli-and-mcp.md) | [docs/cli-and-mcp.md](docs/cli-and-mcp.md) |
| Hardware Setup & H0–H6 Checklist | [docs/en/hardware-verification.md](docs/en/hardware-verification.md) | [docs/hardware-verification.md](docs/hardware-verification.md) |
| Architecture & ADRs | [docs/en/architecture.md](docs/en/architecture.md) | [docs/architecture.md](docs/architecture.md) |
| Security & Hardware Boundaries | [docs/en/security.md](docs/en/security.md) | [SECURITY.md](SECURITY.md) |
| Contributing (Code / Recipes / Traces) | [docs/en/contributing.md](docs/en/contributing.md) | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Code of Conduct & Changelog | [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md) | — |

---

## Acknowledgements & License

Built on MIT-licensed community reverse-engineering and coffee workflow projects including `Alshekhi/xbloom-py`, `brAzzi64/xbloom-ble`, `Janczykkkko/xbloom-ble`, `ryunana/xbloom-studio-recipe-skill`, `Saievo/xbloom-CoT-Brew`, and `sevenhu20250927-dot/xbloom-brewflow`.

Released under the [MIT License](LICENSE). Contributions of new curated recipes, hardware verification reports, and sanitized BLE traces are warmly welcomed!
