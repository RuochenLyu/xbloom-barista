# Architecture & Design Decisions (`xbloom-barista`)

[简体中文](../architecture.md) | English

This document summarizes the layered architecture and key engineering decisions behind `xbloom-barista`, cross-checked against upstream `xbloom-py==0.8.0` and community BLE captures.

## High-Level Layers

```text
Antigravity / Claude Code / Codex
          │
     Agent Skill (.agents/skills/xbloom-barista/SKILL.md)
          │
    ┌─────┴─────┐
  xbar CLI   xbar-mcp (optional stdio)
    └─────┬─────┘
          │
  Application Services (decision / recipe / brew / journal / card / community) + i18n (zh default / en)
    ├── Barista Decision Resolver & Soft Guardrails (decision_service.py) + 24h Frozen Plans (.plans/)
    ├── 4-Layer Offline Validator + Surgical ±2 mL Float32 Gate Solver + Physical Wire Hash
    ├── Unbiased Bilingual Knowledge/Method Library (knowledge/) + File-First Journal, Per-Brew Locks & SQLite Index (XBAR_HOME)
    └── Device Session + Safety State Machine + Pro/Auto Switching (11511) + Process Lock (flock)
          │
  Protocol Adapter (xbloom_adapter.py -> xbloom-py) + Independent Wire Inspector
          │
  Byte-Level Transport Protocol
    ├── SimTransport (hostile stateful firmware simulator, default)
    ├── ReplayTransport (recorded BLE JSONL trace regression)
    └── BleakTransport (macOS CoreBluetooth / Linux BlueZ Write Without Response)
```

## Architecture Decision Records (ADRs)

| ADR | Decision | Rationale |
|---|---|---|
| **ADR-001** | Python `>=3.12` (`.python-version = 3.12`), `src/` layout, `hatchling`, `xbar` CLI | Maximizes macOS `bleak`/CoreBluetooth compatibility and avoids namespace/CLI collision with upstream `xbloom`. |
| **ADR-002** | Hybrid protocol stack: isolate `xbloom-py==0.8.0` inside `protocol/xbloom_adapter.py`; own domain models, validator, wire inspector, transport, and session | Reuses real-hardware-verified blob encoding, CRC16, notification assembly, and unauthenticated community search while independently verifying every outgoing byte. |
| **ADR-003** | Byte-level `Transport` seam (`SimTransport`, `ReplayTransport`, `BleakTransport`) | Simulator and real BLE run the exact same handshake (`8100 [185,1]`), ACK gating, Pro mode guard, and state machine code. |
| **ADR-004** | Independent 4-layer offline validation + firmware float32 grind-size commit gate; `validate` never silently mutates (`normalize` is explicit) | Prevents the silent "stale grind size" firmware bug (`trunc(f32(f32(R)/10 * f32(D))) == sum(wire_pours)`) and guarantees user-approved recipes match wire bytes. |
| **ADR-005** | Strict load-vs-start separation (arm-only by default; `brew load` & `preset sync` never emit start opcodes; 3-layer firewall permanently blocks `4506`/`3500`/`4512`/`40524` and blocks `8002` by default) | `xbloom-py.ble.build_brew_frames()` appends `8002` (execute). Load plans consume immutable verified bytes; only dedicated `brew start` / MCP `brew_start` permits `8002` when `allow_remote_start = true` in out-of-repo `XBAR_HOME/config.toml` (default `false`) and the recipe was just armed (`ui_state=31`) in the same session, paired with 15-minute duplicate-start protection and active-watch stop signaling. |
| **ADR-006** | 3-slot preset manifest (`A/B/C`) | Community findings show writing a single slot can leave the machine on `RETRY` and slots cannot be reliably read back; syncing all three from an explicit manifest with `E_PRESET_PARTIAL_SYNC` reporting keeps state predictable. |
| **ADR-007** | Shared bilingual knowledge, unbiased full method catalog & curated recipes in Git (`knowledge/`); personal data outside repo in `XBAR_HOME` as atomic ULID YAML + per-brew file locks + portable relative-path SQLite index | Keeps personal logs private, portable, and race-free while enabling open-source recipe curation with automated CI validation. |
| **ADR-008** | Bilingual architecture (`zh` default, `en` full mirror): human-facing prose localizes via `lang`, while machine-readable JSON keys, enums, and error codes stay canonical English | Delivers natural Chinese defaults without sacrificing international open-source ergonomics or agent/script stability. |
| **ADR-009** | **LLM-first barista brain + deterministic hardware guardian**: `context --menu` applies only physical hard filters and packs every compatible method plus parameter-rich cross-cup, cross-batch, and unrated cross-bean tasting quotes into a <=10 KiB envelope; `decision_service` compiles `base + set` or custom `recipe` payloads | Removes keyword-scoring bias that starved curated recipes and unlocks xBloom Studio's full per-pour temperature, grind, RPM, pattern, and agitation ceiling—while surgical ±2 mL commit-gate alignment (`E_RECIPE_INCONSISTENT` with verified fixes), 6 pre-BLE soft guardrails (`E_NEEDS_REASON`), tamper-evident frozen `plan_id`s, top-level `--ice-ready`, and wire-action deduplication enforce hard hardware safety. |
