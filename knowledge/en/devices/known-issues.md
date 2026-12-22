# xBloom Studio (J15) Known Hardware & Protocol Quirks

[简体中文](../../devices/known-issues.md) | English

1. **Silent failure without `8100 [185, 1]` handshake**: After BLE connect and `FFE2` subscribe, the machine silently drops every byte until handshake `8100 [185, 1]` is sent and acknowledged.
2. **macOS requires Write Without Response**: Writing to `FFE1` with `response=True` fails on CoreBluetooth (`CBATTErrorDomain 14`).
3. **Pro mode gate (exact firmware behavior to be verified on hardware during H2/H3)**: Based on upstream reverse-engineered documentation, recipe config frames (`8102`, `8104`, `8001`, `8004`) require **Pro mode** and may be silently ignored in Auto mode; `xbar` conservatively enforces a confirmed Pro mode check before arming.
4. **Grind-size commit gate ("stale grind bug")**: Firmware only updates grinder target size if `8102` (dose) is sent AND `trunc(f32(f32(ratio_byte)/10 * f32(dose))) == sum(wire_pour_volumes)`. Otherwise it still ACKs the recipe while silently reusing the previous cup's grind setting. `xbar` enforces this mathematically AND reads back `MachineInfo` after load.
5. **Discrete temperature domain**: Wire accepts `RT` (`20`), integers `40..95`, and `BP` (`98`). Values `96` and `97` are invalid.
6. **Pattern numbering trap**: BLE wire bytes are `0=center, 1=circular, 2=spiral`, whereas xBloom cloud API uses `1=center, 2=spiral, 3=circular`. Never derive one by subtracting 1.
7. **Water tank limit (`>500 mL`)**: Tank mode risks mid-brew dry fault (`40522` payload `0`) above 500 mL. Note that `40522` payload `1` signals water recovery, not an error.
8. **Built-in scale thermal offset**: At ~93 °C, 240 mL water weighs ~231 g (`0.9634 g/mL`), and the built-in scale exhibits an additional ~15–19 g thermal offset. Always store `planned_water_ml`, `raw_scale_g`, and `external_scale_g` separately.
9. **Preset slots A/B/C**: Writing a single slot can leave the machine stuck on `RETRY`; always sync a full 3-slot manifest (A, B, C).
10. **Single BLE central**: Official phone app `xBloom Coffee` must disconnect before your Mac can connect.
