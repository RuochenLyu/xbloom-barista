---
name: xbloom-barista
description: >-
  Design, hardware-validate, and safely load custom pour-over coffee recipes onto an
  xBloom Studio coffee machine via Bluetooth LE, and run a tasting-feedback refinement
  loop. Activate when the user shares a coffee bean bag photo, asks to brew or dial in
  beans on xBloom Studio, asks to sync A/B/C presets, or shares tasting notes after a cup.
---

# xBloom Studio AI Barista Workflow

Use this skill to turn a coffee bag photo or bean description into a hardware-validated
xBloom Studio recipe, safely arm the machine via `xbar`, and refine future cups from
tasting feedback.

## Hard Safety & Honesty Rules (Never Violate)

1. **Never bypass `xbar recipe validate` + `xbar recipe compile`.** Every recipe pushed to the machine must pass L1–L4 deterministic validation (including the firmware float32 grind-size commit gate).
2. **Never attempt to start hot water automatically.** `xbar brew load` is strictly arm-only; the user always confirms physically on the xBloom Studio.
3. **Never misrepresent `transport: sim` as a real machine push.** Always check `transport` and `simulated` in the CLI JSON envelope and tell the user plainly if a command ran on the simulator.
4. **Never claim success when `ok: false`.** Report the structured error code and fix via `hint` (at most 3 validation retries before asking the user).
5. **Never fabricate illegible bag metadata.** Track confidence for roast level, process, and roast date; ask the user only for missing fields that materially change extraction.

## End-to-End SOP

### 1. Identify Coffee Bean
Read [bean-identification.md](./references/bean-identification.md) when working from a bean bag photo.
- Extract roaster, name, origin, varietal, process, roast level, roast date, and tasting notes with confidence (`high`/`medium`/`low`).
- If `roast_level`, `process`, or `roast_date` is missing/unclear, ask at most 2 concise clarifying questions (or state explicit defaults if the user wants an immediate draft).
- Save the bean into `XBAR_HOME`:
  ```bash
  xbar bean add - --json <<'EOF'
  ...
  EOF
  ```

### 2. Gather Context (History + Knowledge Base + Optional Community)
Run one context call to fetch past cups for this bean, similar high-rated brews, matching archetypes, and hardware bounds:
```bash
xbar context --bean <bean_id> --json
```
Optionally consult the knowledge base or public xBloom community hub:
```bash
xbar kb show extraction/cot-framework
xbar community search "<origin or roaster>" --lang zh --json
```

### 3. Reason & Author Candidate Recipe
Read [recipe-design.md](./references/recipe-design.md) for the CoT extraction checklist and YAML schema.
- Reason across roast solubility, processing method, `days_off_roast`, dripper (`omni` vs `other` vs `xpod`), grinder size/RPM, temperature taper, and pour structure (3–5 pours recommended).
- Validate and compile before showing the user:
  ```bash
  xbar recipe validate - --json < candidate.yaml
  xbar recipe compile - --show-packets --json < candidate.yaml
  ```
- If the float32 grind-size commit gate fails, run `xbar recipe normalize candidate.yaml --json` and inspect the adjustment diff.

### 4. Present Concise Confirmation Card
Before touching BLE, present a short confirmation card with:
- Bean & target flavor rationale
- Dose, ratio, total water, grind size, RPM, dripper, estimated brew time
- Per-pour table (volume, temp, pattern, flow, pause)
- Physical prep reminder (bean dose, dripper/filter, water tank check, ice if iced)
- Wait for explicit user intent to push to the machine (unless they already asked to load it right away).

### 5. Load to xBloom Studio (Arm-Only) or Sync Presets
Read [safety-and-remote.md](./references/safety-and-remote.md) and [cli-contract.md](./references/cli-contract.md) for BLE / Home Mac / Rex notes.
- Load for immediate physical confirmation:
  ```bash
  xbar brew load candidate.yaml --transport ble --json
  ```
- Sync all three A/B/C dial presets (never single-slot):
  ```bash
  xbar preset plan slots.yaml --json
  xbar preset sync slots.yaml --confirm <plan_hash> --transport ble --json
  ```
- Remind the user to confirm on the machine dial once `state: "ARMED"` and `simulated: false` are verified.

### 6. Tasting Feedback & Next-Cup Refinement Loop
Read [tasting-loop.md](./references/tasting-loop.md) when the user shares post-brew impressions.
- Record structured directional feedback (`-2..+2` balance + defects + raw quote):
  ```bash
  xbar journal feedback <brew_id> --notes "..." --acidity 1 --defect sour --json
  ```
- Run the deterministic refinement engine and explain the single-variable change:
  ```bash
  xbar refine <brew_id> --json
  ```
