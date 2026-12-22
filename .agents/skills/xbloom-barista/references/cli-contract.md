# `xbar` CLI Contract Reference

Always pass `--json` when calling `xbar` from an agent. Stdout emits a single JSON envelope:

```json
{
  "schema_version": "1.0",
  "ok": true,
  "command": "brew.load",
  "request_id": "req_a1b2c3d4",
  "transport": "ble",
  "simulated": false,
  "data": {},
  "warnings": [],
  "errors": []
}
```

## Key Exit Codes
- `0`: Success
- `2`: Validation or schema error (inspect `errors[].hint` and fix)
- `3`: Safety policy rejection (e.g., forbidden opcode or missing preset confirm hash)
- `4`: Device unavailable / BLE permission / lock held (remind user to close phone app)
- `5`: Device refused command / non-Pro mode / grind readback mismatch (`E_GRIND_NOT_COMMITTED`)
- `6`: Timeout or BLE link lost

## Common Stdin Pattern
Pass `-` to pipe YAML directly without temporary files:
```bash
xbar recipe validate - --json < candidate.yaml
xbar brew load - --transport ble --json < candidate.yaml
```
