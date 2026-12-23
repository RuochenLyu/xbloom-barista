# xBloom Studio (J15) Known Hardware & Protocol Quirks

[简体中文](../../devices/known-issues.md) | English

1. **Silent drop before `8100 [185, 1]` handshake & post-handshake settle window (verified on V12.0D.500)**: After BLE connect and `FFE2` subscribe, handshake `8100 [185, 1]` is mandatory; furthermore, after `40521 MachineInfo` arrives, firmware needs ~1.4–1.5 s to finish session init (`8023: 29 → 1/65`), silently dropping an `8102` sent immediately at 0 ms. From deep sleep, the first connection can see zero inbound frames; disconnecting, waiting ~2 s, and reconnecting wakes the MCU reliably.
2. **macOS requires Write Without Response**: Writing to `FFE1` with `response=True` fails on CoreBluetooth (`CBATTErrorDomain 14`).
3. **Pro mode & `ui_state = 31` armed screen (verified on V12.0D.500)**: In Pro mode, `8102 → 8104 → 8001/8004` ACK in ~0.4 s each and transition to `ui_state = 31` (`0x1f`) ~415 ms later, displaying `grind | ratio | ▶` (`-- | ratio | ▶` for `8004` no-grind) without auto-starting; `8017` cleanly exits back to `ui_state = 1` ~450 ms after ACK. `xbar` enforces Pro mode to prevent accidental Auto A/B/C slot starts.
4. **Grind-size commit gate & `40521` byte 37 behavior (verified on V12.0D.500)**: Violating `trunc(f32(ratio_byte/10) * dose) == sum(wire_pour_volumes)` triggers an explicit firmware refusal (`0x400000` `recipe_rejected`). On valid arm-only loads, the LED matrix updates to the new target grind immediately while `40521` byte 37 stays at the current physical burr position until brew starts (`xbar` marks `readback_status = deferred` on live BLE and prompts visual screen verification).
5. **Discrete temperature domain**: Wire accepts `RT` (`20`), integers `40..95`, and `BP` (`98`). Values `96` and `97` are invalid.
6. **Pattern numbering trap**: BLE wire bytes are `0=center, 1=circular, 2=spiral`, whereas xBloom cloud API uses `1=center, 2=spiral, 3=circular`. Never derive one by subtracting 1.
7. **Water tank limit (`>500 mL`)**: Tank mode risks mid-brew dry fault (`40522` payload `0`) above 500 mL. Note that `40522` payload `1` signals water recovery, not an error.
8. **Built-in scale thermal offset**: At ~93 °C, 240 mL water weighs ~231 g (`0.9634 g/mL`), and the built-in scale exhibits an additional ~15–19 g thermal offset. Always store `planned_water_ml`, `raw_scale_g`, and `external_scale_g` separately.
9. **Preset slots A/B/C**: Writing a single slot can leave the machine stuck on `RETRY`; always sync a full 3-slot manifest (A, B, C).
10. **Single BLE central**: Official phone app `xBloom Coffee` must disconnect before your Mac can connect.
