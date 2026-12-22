# xBloom Studio Bilingual Coffee Knowledge Base & Curated Recipes (`knowledge/`)

[简体中文](../README.md) | English

This directory holds `xbloom-barista`'s **shared open-source coffee knowledge assets** for **xBloom Studio (J15)**: hardware/protocol facts, extraction methodology, dripper calibration profiles, and **41** starter archetypes & curated brew recipes validated through all 4 hardware layers and the firmware `float32` grind-size commit gate.

> **Useful even without installing Python**: Click any YAML recipe or guide below directly on GitHub to inspect exact pour volumes, temperatures, flow rates, pour patterns, pauses, and extraction rationale.

---

## 1. Pick a Recipe by Bean or Style

| Your Beans / Brew Style | Recommended Primary | Alternatives & Guides |
|---|---|---|
| **Everyday 1:17 5-Pour Flagship** | [1:17 Classic 5-Pour · Balanced](../recipes/methods/ratio-1-17-five-pour-balanced.yaml) | [1:17 Coarse Sweet](../recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) · [1:17 120 RPM Clarity](../recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) |
| **Washed Light (Ethiopia / Kenya / Geisha)** | [Ethiopia Yirgacheffe Washed](../recipes/origins/ethiopia-yirgacheffe-floral.yaml) | [Panama Washed Geisha 120 RPM](../recipes/origins/panama-geisha-tea-clarity.yaml) · [Kenya SL28](../recipes/origins/kenya-sl28-juicy-berry.yaml) |
| **Fruity Natural (Guji / Natural Geisha)** | [Ethiopia Guji Natural 1:17 5-Pour](../recipes/origins/ethiopia-guji-natural-berry.yaml) | [Panama Natural Geisha 1:17 Wave](../recipes/origins/panama-geisha-natural-1-17-wave.yaml) · [Yunnan Specialty Natural](../recipes/origins/yunnan-specialty-natural-sweet.yaml) |
| **Honey / Medium-Light Sweet** | [Costa Rica Red/Black Honey 4-Pour](../recipes/origins/costa-rica-honey-caramel.yaml) | [4:6 Sweet 5-Pour](../recipes/methods/four-six-sweet-5pour.yaml) · [Colombia Pink Bourbon](../recipes/origins/colombia-pink-bourbon-juicy.yaml) |
| **Anaerobic / CM / Co-Ferment** | [Colombia Anaerobic 18g 5-Pour](../recipes/origins/colombia-anaerobic-coferment-18g.yaml) | [Anaerobic Controlled Archetype](../archetypes/anaerobic-controlled.yaml) |
| **Medium-Dark / Dark / Mandheling** | [Osmotic Flow Dark Caramel 3-Pour](../recipes/methods/osmotic-flow-dark-sweet.yaml) | [Indonesia Mandheling Wet-Hulled](../recipes/origins/indonesia-mandheling-wet-hulled.yaml) · [Dark Low-Bitterness Archetype](../archetypes/dark-low-bitterness.yaml) |
| **Flash Iced / Milk-Ready Concentrate** | [Omni 1:12 Iced 5-Pour](../recipes/iced/omni-iced-1-12-five-pour.yaml) | [Omni 1:10 Bright 3-Pour](../recipes/iced/omni-iced-1-10-bright-three-pour.yaml) · [Omni 1:9 Concentrate](../recipes/iced/omni-iced-1-9-intense-milk-ready.yaml) · [xPod 1:10 Iced 5-Pour](../recipes/iced/xpod-iced-1-10-five-pour.yaml) |
| **Ultra-Fresh High-CO2 Roasts (0–5 days)** | [1:17 Double Bloom Single Main](../recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | [Samo Bloom 65°C Low-Temp Bloom](../recipes/methods/samo-bloom-low-temp-aroma.yaml) |
| **Third-Party Drippers & Share Carafe** | [V60 1:17 5-Pour Clarity](../recipes/drippers/v60-1-17-five-pour-clarity.yaml) | [Kalita Wave 4-Pour](../recipes/drippers/kalita-wave-sweet-four-pour.yaml) · [24g Two-Cup Share Carafe](../recipes/drippers/share-carafe-two-cups-24g.yaml) · [Japanese Flash Iced V60](../recipes/iced/japanese-iced-v60-flash.yaml) |
| **Official xPod / External Grinder / Decaf** | [xPod 1:14 Fast 2-Pour](../recipes/drippers/xpod-fast-two-pour-1-14.yaml) | [External Grinder No-Grind (`8004`)](../archetypes/external-grinder-no-grind.yaml) · [Decaf Gentle Archetype](../archetypes/decaf-gentle-sweet.yaml) |

See the complete **41-recipe** index table in 👉 **[`CATALOG.md`](CATALOG.md)**.

---

## 2. Layout & Automated Quality Gates

```text
knowledge/
├── README.md              # Knowledge base portal (Chinese default)
├── CATALOG.md             # Full index of all 41 curated archetypes & brew recipes
├── SCHEMA.md              # Brew recipe YAML schema & curation standard
├── schemas/
│   └── recipe.schema.json # Auto-generated JSON Schema (drift-checked in CI)
├── devices/               # J15 hardware bounds & known firmware/BLE quirks
├── drippers/              # Profiles for Omni Dripper 2, xPod, and third-party drippers
├── extraction/            # CoT framework, 48mm burr grind/RPM guide, sensory refinement
├── archetypes/            # 10 generic starter archetypes
├── recipes/               # 31 curated recipes (methods / origins / iced / drippers)
└── en/                    # English mirrors (automatically served by `--lang en`)
```

Every curated YAML passes 4 automated CI gates:
1. **L1–L4 hardware validation**: discrete temperature domain (`RT`, `40..95 °C`, `BP`; rejects `96`/`97`), legal flow (`3.0..3.5 mL/s`), 500 mL tank cap, and `>127 mL` chunk verification.
2. **Firmware `float32` grind commit gate**: satisfies `trunc(f32(ratio_byte/10) * dose_g) == sum(pours)` so the machine never silently reuses the prior grind setting.
3. **Bilingual & structured metadata**: searchable `tags`, `provenance` with truthful `verified_on_hardware`, explicit `ice_g` on iced recipes, and complete `i18n.en` overrides.
4. **Bundled in wheels**: works offline even when installed outside a Git checkout via `pip install`.

---

## 3. CLI Lookup, Export & Community Bridge

```bash
xbar kb list --lang en
xbar kb archetypes --lang en
xbar kb recipes --ratio 17 --pours 5 --lang en
xbar kb recipes --group iced --lang en
xbar kb search "washed light" --lang en

# Inspect full guide or recipe by entry path or YAML id, or export to edit locally
xbar kb show extraction/cot-framework --lang en
xbar kb show recipe-1-17-five-pour-balanced --lang en
xbar kb export recipe-1-17-five-pour-balanced -o my-1-17.yaml

# Live unauthenticated search & import from 2,000+ official/community recipes (requires [community])
xbar community search "1:17" --source official --lang en --json
xbar community import 1065 -o hub-1065.yaml --json
```

> **Personal Data Separation**: Personal beans, brews, telemetry, and tasting logs NEVER live here — they stay outside Git in `XBAR_HOME` (`~/.xbloom-barista`). See [SCHEMA.md](SCHEMA.md) and [contributing.md](../../docs/en/contributing.md) to contribute recipes!
