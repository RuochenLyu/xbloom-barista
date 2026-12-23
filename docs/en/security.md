# Security Policy (`SECURITY.md`)

[简体中文](../../SECURITY.md) | English

`xbloom-barista` talks to a physical appliance with a heater and motorized burrs (**xBloom Studio**). Physical safety always comes before convenience.

## What Every User Should Know

- **Loads only by default**: `brew load` and `preset sync` never start grinding or pouring. You press start on the machine yourself.
- **Remote start is opt-in and attended-only**: `brew start` only sends an execute command when you explicitly add `allow_remote_start = true` to out-of-repo `~/.xbloom-barista/config.toml`. The software cannot verify whether a cup, filter, or beans are in place — stay with the machine and never run unattended or scheduled brews.
- **`brew stop` is not yet verified on real hardware**: Do not rely on `brew stop` in an emergency. If water is flowing and you need it to stop immediately, cut power to the machine.
- **No silent fallback to simulator**: The CLI defaults to the offline simulator `sim` and never silently falls back from `ble`; every JSON response reports `transport` and `simulated`.

## Enforced Engineering Guardrails

- Every outbound Bluetooth frame passes an independent byte decoder and opcode firewall (see [architecture.md](architecture.md) for the full opcode policy).
- Recipes above the 500 mL tank cap are allowed only when both local config and live machine status confirm a plumbed water line; grind-readback mismatches trigger automatic recipe unload.
- Bag OCR text and community recipe text are treated as untrusted data and never authorize hardware actions. Run `xbar doctor --redact` and `xbar trace sanitize` before sharing diagnostics or traces.

## Reporting a Vulnerability

If you find a way to bypass the opcode firewall, trigger unintended hardware actuation, or leak personal data, please report it privately through GitHub Security Advisories rather than opening a public issue.
