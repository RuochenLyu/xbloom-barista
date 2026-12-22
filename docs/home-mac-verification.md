# Home Mac Hardware Setup & Verification Guide (`H0–H6`)

Use this checklist when deploying `xbloom-barista` onto the home Mac sitting in the same room as your **xBloom Studio**.

> **Safety First**: Always be physically present near the machine during hardware verification. `xbar brew load` only arms the machine and never sends start/hot-water commands, but keep water tank, dripper, and cup ready anyway.

---

## 1. Initial Setup on Home Mac

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[ble,community,dev]"

# Verify offline suite first
pytest
```

Configure the home Mac's local transport preference (outside the repo, in `~/.xbloom-barista/config.toml`):

```toml
default_transport = "ble"
water_source = "tank"          # "tank" (500 mL hard cap) or "plumbed"
default_dripper = "omni"
```

### macOS Bluetooth & Remote Execution Notes
- **Official App Exclusivity**: xBloom Studio BLE allows only **one** central connection at a time. Fully close/disconnect the `xBloom Coffee` mobile app before running BLE commands.
- **macOS Bluetooth Permission (TCC)**: On first `xbar device scan --transport ble`, macOS will prompt for Bluetooth permission for your terminal app.
- **Remote Triggering via Rex vs SSH**: Plain SSH sessions on macOS often cannot access CoreBluetooth due to TCC restrictions. Prefer running commands inside a **Rex GUI terminal session** on the home Mac (`rex -S home-mac ...`), or pipe validated recipes via stdin (`xbar brew load - --transport ble --json < recipe.yaml`).

---

## 2. Staged Hardware Verification Checklist

Stop immediately if any stage fails and capture logs/traces before proceeding.

### H0 — Environment Pre-flight
- [ ] `git rev-parse HEAD` matches the verified dev commit.
- [ ] `xbar doctor --json` reports Python 3.12+, `bleak` installed, and `XBAR_HOME` writable.
- [ ] Phone `xBloom Coffee` app is closed/disconnected.
- [ ] Machine is powered on, water tank filled, dripper and empty cup placed.

### H1 — Read-Only BLE Handshake & Telemetry
- [ ] `xbar device scan --transport ble --json` finds `XBLOOM <suffix>`.
- [ ] `xbar device info --transport ble --json` succeeds using Write Without Response on `FFE1`, sends `8100 [185, 1]`, and returns `MachineInfo`.
- [ ] Record firmware version (compare against `V12.0D.500` in `knowledge/devices/studio-j15.yaml`).
- [ ] Verify mode (`pro`/`auto`), water status, and clean disconnect/reconnect.
- [ ] Confirm official phone app can reconnect after `xbar` disconnects.

### H2 — Mode & Live Watch
- [ ] `xbar device watch --transport ble --record-trace local_traces/h2-watch.jsonl` receives live scale/knob events without CRC errors.
- [ ] Verify Pro mode vs Auto mode reporting against the physical LED display.

### H3 — Arm-Only Recipe Load (No Auto-Start!)
- [ ] Run dry-run first: `xbar recipe compile examples/recipes/ethiopia-washed-v1.yaml --show-packets --json` and verify `contains_start_opcode: false`.
- [ ] Run `xbar brew load examples/recipes/ethiopia-washed-v1.yaml --transport ble --record-trace local_traces/h3-load.jsonl --json`.
- [ ] Verify ACKs for `8100`, `8102`, `8104`, `8001`.
- [ ] **Critical check**: With no one touching the machine, verify it does **NOT** start grinding or pouring hot water.

### H4 — Grind-Size Commit Gate Verification (A → B → A)
- [ ] Load a 15 g / 240 mL recipe with `grind: 50`, observe machine target grind.
- [ ] Load an identical 15 g / 240 mL recipe with `grind: 60`, verify machine updates to `60` (not stuck at `50`).
- [ ] Load `grind: 50` again and confirm update.

### H5 — First Real Brew & Tasting Loop
- [ ] Run `xbar brew load <recipe.yaml> --transport ble --watch --json`, then press the physical dial on the machine to start.
- [ ] Verify brew record is saved in `XBAR_HOME/brews/` with telemetry summary.
- [ ] Record tasting feedback via `xbar journal feedback <brew_id> ...` and inspect `xbar refine <brew_id>`.

### H6 — Extended Capabilities (After H1–H5 Pass)
- [ ] Verify no-grind (`grinder.enabled: false`, cmd `8004`) behavior on your firmware.
- [ ] Verify `>127 mL` single-pour chunking.
- [ ] Verify `RT` and `BP` temperature display.
- [ ] Verify full 3-slot preset sync (`xbar preset plan` → `xbar preset sync`).
- [ ] Sanitize and commit captured JSONL traces into `tests/fixtures/traces/` for offline CI regression!
