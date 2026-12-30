# CLI, Configuration & MCP Reference (`cli-and-mcp.md`)

[简体中文](../cli-and-mcp.md) | English

Complete reference for all `xbar` CLI subcommands, `~/.xbloom-barista/config.toml` settings, and the optional stdio MCP server (`xbar-mcp`).

---

## 1. `xbar` Command Map

Every command supports `--json` (emitting a single `schema_version: "1.0"` JSON envelope with deterministic exit codes) and `--lang zh|en` (Simplified Chinese default).

### Diagnostics & AI Barista Context
| Command | Purpose |
|---|---|
| `xbar doctor [--redact] [--json]` | Check Python, writable `XBAR_HOME`, optional extras (`bleak`/`aiohttp`/`mcp`), and unverified hardware items; `--redact` masks local paths for safe sharing |
| `xbar context [--menu] [--dripper ...] [--no-grinder] [--bean <id>] [--bean-file <file\|->] [--verbose] [--json]` | Upsert bean and assemble context; `--menu` returns the unbiased full compatible method menu, parameter-rich history, reliable baseline, cross-batch cups, and all cross-bean tasting quotes (omitting `--menu` keeps legacy recommender output) |
| `xbar refine <brew_id> [--json]` | Run deterministic single-variable refinement (detects channeling, locks 5/5 baselines, respects no-grind temp limits) |

### Knowledge Base & 2,000+ Public Hub Recipes
| Command | Purpose |
|---|---|
| `xbar kb list [--category ...]` | List bilingual KB entries (`devices` / `drippers` / `extraction` / `archetypes` / `recipes`) |
| `xbar kb archetypes` | List all 10 starter archetypes |
| `xbar kb recipes [--group] [--dripper] [--ratio] [--pours] [--tag]` | Filter all 50 curated recipes by group (`methods`/`origins`/`iced`/`drippers`), dripper, ratio, pour count, or tag |
| `xbar kb search "<query>"` | Bilingual search with Chinese coffee-domain tokenization |
| `xbar kb show <id>` | Display full Markdown guide or YAML recipe (accepts entry path, file stem, or YAML `id`) |
| `xbar kb export <id> [-o file.yaml]` | Export any curated archetype or recipe to a local YAML file for customization |
| `xbar community search "<query>" [--source official\|community]` | Unauthenticated search across xBloom's public recipe hub (requires `[community]` extra) |
| `xbar community show <hub_id>` | Inspect full raw pour steps from the public hub |
| `xbar community import <hub_id> [-o file.yaml]` | Convert & validate a public hub recipe to `xbar` YAML (rejects missing temp/volume or >9 pours, logs all conversions) |

### Offline Recipe Validation, Compilation & Math
| Command | Purpose |
|---|---|
| `xbar recipe validate <file\|->` | Run L1–L4 validation + `float32` commit gate without mutating input (`-` reads stdin) |
| `xbar recipe normalize <file\|-> [-o out.yaml]` | Explicitly align pour volumes onto the `float32` commit gate and show diff |
| `xbar recipe compile <file\|-> --show-packets` | Compile BLE load frames, independently decode-verify, and confirm `contains_start_opcode: false` |
| `xbar recipe scale <file\|-> --dose N --ratio R [-o out.yaml]` | Bounded pour scaling (respects 240 mL per-pour max) producing an immutable child `id` / `parent_id` |
| `xbar recipe diff <old.yaml> <new.yaml>` | Structured parameter diff between two recipes |
| `xbar recipe schema` | Print canonical JSON Schema (synced with `knowledge/schemas/recipe.schema.json`) |

### Device Inspection, Arm-Only Load & 3-Slot Presets
| Command | Purpose |
|---|---|
| `xbar device scan [--transport sim\|ble]` | Discover nearby xBloom Studio peripherals |
| `xbar device info / status [--transport sim\|ble]` | Handshake (`8100`) and read firmware version, mode (`pro`/`auto`), water status/source, and current grind |
| `xbar device mode <pro\|auto> [--transport sim\|ble]` | Switch between Pro mode and Preset (`auto`) mode via `11511` (equivalent to triple-pressing the middle dial; verified on V12.0D.500) |
| `xbar device watch --duration N [--record-trace file.jsonl]` | Read-only live telemetry capture with optional JSONL trace recording |
| `xbar brew plan [<file\|->] [--request <file\|->] [--water-source tank\|plumbed]` | Dry-run arm-only wire frames, or preview & freeze a 24h immutable `plan_id` from an LLM barista `--request` (with ±2 mL surgical gate alignment & `E_NEEDS_REASON` soft guardrails) |
| `xbar brew load [<file\|->] [--request <file\|->] [--plan <id>] [--transport sim\|ble] [--auto-switch-pro] [--post-brew-mode ...] [--watch N]` | **Arm-only recipe load** (never emits start), supporting direct recipes, `--request`, or frozen `--plan` |
| `xbar brew start [<file\|->] [--request <file\|->] [--plan <id>] [--bean-file <file\|->] [--ice-ready] [--auto-switch-pro] [--post-brew-mode ...] [--card-copy "..."] [--background/--foreground] [--again]` | **Opt-in remote brew start (`8002`)**: requires `allow_remote_start = true`; supports `--request` / `--plan` / recipe / legacy `--bean-file`, unified physical-hash dedup & ice-confirmation gate, background BLE watch, auto card, and `post_brew_mode` restore |
| `xbar brew result <brew_id> [--wait N] [--confirm-finished] [--card/--no-card]` | Query concise live progress or retrieve final `BrewSummary`, text card, `water_enough_at_end`, and 1080×1080 PNG card (no duplicate SVG by default); `--confirm-finished` resolves an `unknown` record after user visual confirmation |
| `xbar brew stop` / `xbar brew cancel` | Unloads an armed recipe or sends stop during an active brew (**mid-brew stop is not yet verified on real hardware**; cut power in an emergency) |
| `xbar preset plan <slots.yaml>` | Validate all 3 slots (`A/B/C`) and compute confirmation `plan_hash` |
| `xbar preset sync <slots.yaml> --confirm <hash> [--transport sim\|ble]` | Write all 3 slots sequentially with partial-failure reporting (**not yet verified on real hardware**) |
| `xbar preset list` | Show last locally confirmed 3-slot sync snapshot |

### Personal Beans, Journal & Trace Sanitizer
| Command | Purpose |
|---|---|
| `xbar bean add <file\|->` / `list` / `show <id>` | Manage personal bean profiles in `XBAR_HOME/beans/` |
| `xbar journal list [--bean <id>] [--include-simulated]` / `show <id>` | Browse brew history (excludes simulated runs by default) |
| `xbar journal card <brew_id> [-o out.png\|.svg\|.html] [--png/--no-png] [--keep-svg] [--embed-html] [--card-copy "..."]` | Generate or re-render a 1080×1080 minimal Brew Result Card (single PNG by default; `--embed-html` outputs self-contained inline HTML; re-renderable anytime from YAML summary) |
| `xbar journal feedback <brew_id> --notes "..." [--overall 1..5] [--defect ...]` | Record structured balance/defect scores and raw tasting notes |
| `xbar trace sanitize <raw.jsonl> -o <clean.jsonl>` | Redact serial/firmware bytes while recomputing valid CRC16 for deterministic `replay` |
| `xbar data init` / `xbar data reindex` / `xbar data clean [--keep-cards N] [--prune-telemetry-days N]` | Initialize `XBAR_HOME`, rebuild the portable SQLite index, or prune duplicate SVGs / old cached cards / optional aged raw telemetry |

---

## 2. Personal Configuration (`~/.xbloom-barista/config.toml`)

```toml
# Transport & BLE pairing
default_transport = "sim"          # "sim" | "ble" | "replay" (invalid values fail with E_CONFIG)
# device_address = "UUID-HERE"     # Optional explicit BLE address/UUID
# device_name = "XBLOOM Studio"    # Optional name filter when multiple machines are nearby
command_timeout_s = 3.0

# Hardware & personal brew baseline
water_source = "tank"              # "tank" (500 mL cap) | "plumbed" (requires machine tap confirmation)
default_dripper = "omni"           # "omni" | "other" | "xpod"
preferred_ratio = 17.0             # Passed as a preference hint to the AI barista (also boosts legacy rule matches)
preferred_pours = 5                # Passed as a preference hint to the AI barista

# Opt-in remote brew start & mode automation (disabled by default; enable locally when desired)
allow_remote_start = false         # Required for `xbar brew start` / MCP `brew_start`
auto_switch_pro = false            # Automatically switch from Preset (auto) to Pro before brewing
post_brew_mode = "keep"            # Mode after brew finishes: "keep" | "restore" | "auto" | "pro"

# Cache & Localization
max_cached_cards = 30              # Automatically keep up to N latest PNG cards in cards/ (0 disables pruning; any cup can be re-rendered)
language = "en"                    # "zh" (default) | "en"
```

Environment variables:
- `XBAR_HOME`: override personal data directory (default `~/.xbloom-barista`)
- `XB_TRANSPORT` / `XBAR_TRANSPORT`: override default transport (`sim` / `ble` / `replay`)
- `XBAR_LANG`: override language (`zh` / `en`)

---

## 3. Optional stdio MCP Server (`xbar-mcp`)

`xbar-mcp` supports both **`mcp 2.x` (`MCPServer`)** and **`mcp 1.x` (`FastMCP`)**. Every tool returns structured JSON (with both `error` and `errors[]` on failure) and **never** registers raw BLE write tools; `brew_load` stays strictly arm-only and `brew_start` is gated by `allow_remote_start = true` (rejected by default).

### Registered Tools
- Environment & hardware: `doctor`, `device_status`, `device_set_mode`, `brew_plan` (offline preview & freeze `plan_id`), `brew_load` (strictly arm-only, supports `request_yaml`/`plan_id`), `brew_start` (opt-in `allow_remote_start`, supports `request_yaml`/`plan_id`/`recipe_yaml`/`bean_yaml`), `brew_result` (progress & shareable card), `brew_stop` (active-watch stop signal / BLE cancel)
- Offline validation: `recipe_validate`, `recipe_normalize`
- Knowledge & community: `kb_search`, `kb_show`, `kb_list_recipes`, `community_search`, `community_get_recipe`
- Beans & tasting loop: `bean_add`, `get_brew_context`, `journal_feedback`, `suggest_refinement`

### Example MCP Client Entry

```json
{
  "mcpServers": {
    "xbloom-barista": {
      "command": "/path/to/xbloom-barista/.venv/bin/xbar-mcp",
      "env": {
        "XBAR_LANG": "en"
      }
    }
  }
}
```
