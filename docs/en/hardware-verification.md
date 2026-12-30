# First Connection & Hardware Checklist (`H0–H6`)

[简体中文](../hardware-verification.md) | English

## 1. First-Time Setup (3 Minutes)

> **Stay with the machine**: For your first live run, keep the water tank filled, a dripper and empty cup in place, and stay next to the machine.

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[ble,community,mcp]"
```

Create `~/.xbloom-barista/config.toml` (the first line is required, otherwise the CLI talks to the simulator):

```toml
default_transport = "ble"
language = "en"
preferred_ratio = 17.0         # optional
preferred_pours = 5            # optional
```

Quit the `xBloom Coffee` mobile app completely (the machine accepts only one Bluetooth connection at a time; macOS will prompt for Bluetooth permission on first scan), then test the link:

```bash
xbar device scan
xbar device info
```

Once you see your machine info, you're ready to brew.

---

## 2. Maintainer & New-Firmware Checklist (`H0–H6`)

> **Current verified status (xBloom Studio J15 `V12.0D.500`)**:
> - Verified on hardware: pairing, Pro mode switch, recipe load, manual start, opt-in remote start (`allow_remote_start = true`), live brew tracking, and brew cards.
> - Not yet verified on hardware: mid-brew `brew stop` (cut power in an emergency), 3-slot `preset sync`, `RT`/`BP` temps, and `>127 mL` single-pour chunking.

If you are validating a new firmware build or preparing a sanitized trace PR, run `pip install -e ".[dev]" && pytest` first, then work through the stages below:

### H0 — Environment Pre-flight
- [ ] `xbar doctor --json` reports Python 3.12+, `bleak: true`, and `XBAR_HOME` writable.
- [ ] Offline `pytest` passes 100%.
- [ ] Phone `xBloom Coffee` app is closed/disconnected.
- [ ] Machine is powered on, water tank filled, dripper and empty cup placed.

### H1 — Read-Only BLE Handshake & Telemetry
- [ ] `xbar device scan --transport ble --json` finds `XBLOOM <suffix>`.
- [ ] `xbar device info --transport ble --json` succeeds using Write Without Response on `FFE1`, sends `8100 [185, 1]`, and returns `MachineInfo`.
- [ ] Record firmware version (compare against `V12.0D.500` in `knowledge/devices/studio-j15.yaml`).
- [ ] Verify mode (`pro`/`auto`), water status, and clean disconnect/reconnect.
- [ ] Confirm official phone app can reconnect after `xbar` disconnects.

### H2 — Mode & Live Watch
- [ ] `xbar device watch --duration 20 --transport ble --record-trace local_traces/h2-watch.jsonl --json` receives live scale/knob events without CRC errors.
- [ ] Verify Pro mode vs Auto mode reporting against the physical LED display.

### H3 — Arm-Only Recipe Load (No Auto-Start!)
- [ ] Run dry-run first: `xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json` and verify `contains_start_opcode: false`.
- [ ] Run `xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble --record-trace local_traces/h3-load.jsonl --json`.
- [ ] Verify ACKs for `8100`, `8102`, `8104`, `8001`.
- [ ] **Critical check**: With no one touching the machine, verify it does **NOT** start grinding or pouring hot water.

### H4 — Grind-Size Commit Gate Verification (A → B → A)
- [ ] Load a 15 g / 240 mL recipe with `grind: 50`, observe machine target grind and `readback_grind: 50`.
- [ ] Load an identical 15 g / 240 mL recipe with `grind: 60`, verify machine updates to `60` (not stuck at `50`).
- [ ] Load `grind: 50` again and confirm update.

### H5 — First Real Brew & Tasting Loop
- [ ] Run `xbar brew load <recipe.yaml> --transport ble --watch 180 --json`, then press the physical dial on the machine to start.
- [ ] Verify brew record is saved in `XBAR_HOME/brews/` with telemetry summary.
- [ ] Record tasting feedback via `xbar journal feedback <brew_id> ...` and verify the note appears in `xbar context --bean <bean_id> --json` for the next cup.

### H6 — Extended Capabilities (After H1–H5 Pass)
- [ ] Verify no-grind (`knowledge/archetypes/external-grinder-no-grind.yaml`, cmd `8004`) behavior on your firmware.
- [ ] Verify `>127 mL` single-pour chunking.
- [ ] Verify `RT` and `BP` temperature display.
- [ ] Verify full 3-slot preset sync (`xbar preset plan` → `xbar preset sync --confirm <hash>`).
- [ ] Run `xbar trace sanitize local_traces/h3-load.jsonl -o tests/fixtures/traces/h3-load-sanitized.jsonl --json` (recomputes valid CRC16) and contribute sanitized traces to `tests/fixtures/traces/` for offline CI regression!
