# Safety, macOS Bluetooth & Two-Machine Remote Operations

## Physical Safety Rules
- `xbar brew load` sends ONLY `[8100, 8102, 8104, 8001/8004]`. It never sends `8002` (execute).
- If `E_GRIND_NOT_COMMITTED` occurs (MachineInfo grind readback differs from target), explicitly warn the user **NOT to start the brew** on the machine.
- Never schedule delayed background brews that auto-fire when the machine comes back online.

## Home Mac BLE Troubleshooting
1. **Official app conflict**: xBloom Studio allows only 1 BLE central. Ask the user to close the `xBloom Coffee` mobile app before connecting.
2. **Pro mode**: Config frames require Pro mode. Only pass `--auto-switch-pro` if the user confirms switching from Auto mode.
3. **macOS TCC Bluetooth permissions**: Plain SSH shells on macOS often lack CoreBluetooth TCC permission. When triggering the home Mac remotely from another computer, prefer executing inside a **Rex GUI terminal session** on the home Mac so it inherits terminal Bluetooth permissions, passing the validated YAML via stdin (`xbar brew load - --transport ble --json`).
4. **Offline Dev Mac**: On a machine without a physical xBloom Studio, run with `--transport sim` to verify logic and clearly tell the user the load was simulated (`simulated: true`).
