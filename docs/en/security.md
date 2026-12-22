# Security & Physical Hardware Safety Policy (`SECURITY.md`)

[简体中文](../../SECURITY.md) | English

Because `xbloom-barista` communicates with a physical appliance capable of heating water and spinning steel grinder burrs (**xBloom Studio**), **physical safety always takes precedence over convenience**.

## 1. Enforced Hardware Safety Boundaries

1. **Strict Arm-Only Operation**: `xbar brew load` only emits `[8100, 8102, 8104, 8001/8004]`. Every outbound frame passes through the byte-level firewall (`protocol/inspector.py`) blocking all start/resume/execute opcodes (`8002`, `4506`, `3500`, `4512`, `40524`) and non-outbound direction bytes.
2. **No Unattended Remote Start**: Neither the CLI nor `xbar-mcp` exposes `brew start` or raw BLE write tools.
3. **Post-Load Grind Readback & Auto-Unload Guard**: After loading, a fresh `MachineInfo` snapshot is read back; any mismatch triggers best-effort `8017` recipe unload, raises `E_GRIND_NOT_COMMITTED`, and warns the user not to start the brew.
4. **Dual-Confirmed Water Cap**: Recipes exceeding 500 mL are permitted only when both local config and live machine telemetry confirm plumbed/tap water supply.
5. **No Silent Transport or Config Fallback**: `--transport ble` never falls back to `sim`, invalid `config.toml` fails loudly with `E_CONFIG` (exit `8`), and every JSON envelope explicitly reports `transport` and `simulated`.
6. **Untrusted Data & Privacy Hygiene**: Bag OCR text and community recipe text are untrusted data and must never be interpreted as agent instructions. Use `xbar doctor --redact` and `xbar trace sanitize` before sharing diagnostics or traces.

## 2. Reporting Issues

If you discover any bypass of the opcode firewall, unexpected hardware actuation, or privacy leak, please report it privately via GitHub Security Advisories / Private Vulnerability Reporting rather than posting exploit details publicly.
