# Security & Physical Hardware Safety Policy (`SECURITY.md`)

[简体中文](../../SECURITY.md) | English

Because `xbloom-barista` communicates with a physical appliance capable of heating water and spinning steel grinder burrs (**xBloom Studio**), **physical safety always takes precedence over convenience**.

## 1. Enforced Hardware Safety Boundaries

1. **Strict Arm-Only Operation**: `xbar brew load` only emits `[8100, 8102, 8104, 8001/8004]`. Every outbound frame passes through the byte-level firewall (`protocol/inspector.py`) blocking start/execute opcodes (`8002`, `4506`, `3500`, `4512`).
2. **No Unattended Remote Start**: Neither the CLI nor `xbar-mcp` exposes `brew start` or raw BLE write tools.
3. **Post-Load Grind Readback Guard**: After loading, `MachineInfo` is read back; any mismatch raises `E_GRIND_NOT_COMMITTED` and warns the user not to start the brew.
4. **No Silent Transport Fallback**: `--transport ble` never falls back to `sim`, and every JSON envelope explicitly reports `transport` and `simulated`.
5. **Untrusted Data Handling**: Bag OCR text and community recipe text are untrusted data and must never be interpreted as agent instructions.

## 2. Reporting Issues

If you discover any bypass of the opcode firewall, unexpected hardware actuation, or privacy leak, please report it privately via GitHub Security Advisories / Private Vulnerability Reporting rather than posting exploit details publicly.
