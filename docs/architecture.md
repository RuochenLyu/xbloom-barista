# Architecture & Design Decisions (`xbloom-barista`)

This architecture synthesizes multi-model design proposals from **Claude (`claude-fable-5-2`)** and **Codex (`gpt-6.3-astra`)** conducted via Rex, cross-checked against upstream `xbloom-py==0.8.0` and community BLE captures.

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
  Application Services (recipe / brew / journal / community)
    ├── 4-Layer Offline Validator + Float32 Commit Gate
    ├── Knowledge Base Loader (knowledge/) + File-First Journal & SQLite Index (XBAR_HOME)
    └── Device Session + Safety State Machine + Process Lock (flock)
          │
  Protocol Adapter (xbloom_adapter.py -> xbloom-py) + Independent Wire Inspector
          │
  Byte-Level Transport Protocol
    ├── SimTransport (hostile stateful firmware simulator, default)
    ├── ReplayTransport (recorded BLE JSONL trace regression)
    └── BleakTransport (macOS CoreBluetooth Write Without Response)
```

## Architecture Decision Records (ADRs)

| ADR | Decision | Rationale |
|---|---|---|
| **ADR-001** | Python `>=3.12` (pinned `.python-version = 3.12`), `src/` layout, `hatchling`, `xbar` CLI | Maximizes macOS `bleak`/CoreBluetooth compatibility and avoids namespace/CLI collision with upstream `xbloom`. |
| **ADR-002** | Hybrid protocol stack: isolate `xbloom-py==0.8.0` inside `protocol/xbloom_adapter.py`; own domain models, validator, wire inspector, transport, and session | Reuses real-hardware-verified blob encoding, CRC16, notification assembly, and unauthenticated community search while independently verifying every outgoing byte. |
| **ADR-003** | Byte-level `Transport` seam (`SimTransport`, `ReplayTransport`, `BleakTransport`) | Simulator and real BLE run the exact same handshake (`8100 [185,1]`), ACK gating, Pro mode guard, and state machine code. |
| **ADR-004** | Independent 4-layer offline validation + firmware float32 grind-size commit gate; `validate` never silently mutates (`normalize` is explicit) | Prevents the silent "stale grind size" firmware bug (`trunc(f32(f32(R)/10 * f32(D))) == sum(wire_pours)`) and guarantees user-approved recipes match wire bytes. |
| **ADR-005** | Strict load-vs-start separation (arm-only in v0.1; no `load --start`; 3-layer forbidden-opcode guard rejecting `8002`/`4506`/`3500`/`4512`) | `xbloom-py.ble.build_brew_frames()` appends `8002` (execute). Load plans build frames explicitly and inspect raw bytes before every write. Remote start is never registered in MCP. |
| **ADR-006** | 3-slot preset manifest (`A/B/C`) | Community findings show writing a single slot can leave the machine on `RETRY` and slots cannot be reliably read back; syncing all three from an explicit manifest keeps state predictable. |
| **ADR-007** | Shared knowledge in Git (`knowledge/`); personal data outside repo in `XBAR_HOME` as append-only ULID YAML files + rebuildable SQLite index | Keeps personal logs private, avoids binary SQLite merge conflicts if backed up in a private Git repo, while still supporting fast structured queries. |
| **ADR-008** | Two-machine workflow: develop/test on Dev Mac (`sim`/`replay`), sync pinned commits via GitHub to Home Mac (`ble`), trigger remotely via Rex GUI terminal or `stdin` handoff (`xbar brew load -`) | macOS TCC restricts CoreBluetooth in non-GUI SSH sessions; Rex GUI terminal sessions inherit terminal Bluetooth permission cleanly. |
