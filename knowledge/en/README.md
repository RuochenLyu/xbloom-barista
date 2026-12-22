# xBloom Studio Knowledge Base (`knowledge/`)

[简体中文](../README.md) | English

Git-tracked, community-verified hardware facts, extraction methodology, dripper calibration profiles, and CI-validated starter archetypes & curated brew recipes for **xBloom Studio (J15)**.

## Directory Layout

```text
knowledge/
├── README.md              # Knowledge base overview (Chinese default)
├── CATALOG.md             # Full index of 41 curated archetypes & brew recipes
├── SCHEMA.md              # Brew recipe YAML schema & contribution guidelines
├── schemas/
│   └── recipe.schema.json # Auto-generated JSON Schema (drift-checked by CI)
├── devices/               # Machine hardware bounds & known firmware/BLE quirks
├── drippers/              # Profiles for Omni Dripper 2, xPod, and third-party drippers
├── extraction/            # CoT extraction framework, 48mm burr grind/RPM guide, sensory refinement
├── archetypes/            # 10 generic starter archetypes
├── recipes/               # 31 curated brew recipes (methods / origins / iced / drippers)
└── en/                    # English mirrors (automatically served by `--lang en`)
```

## CLI Quick Commands

```bash
xbar kb list --lang en
xbar kb archetypes --lang en
xbar kb recipes --ratio 17 --pours 5 --lang en
xbar kb recipes --group iced --lang en
xbar kb search "washed light" --lang en
xbar kb show extraction/cot-framework --lang en
```

> **Personal Data Separation**: Personal beans, brews, telemetry, and tasting logs are NEVER stored here; they live outside Git in `XBAR_HOME` (default `~/.xbloom-barista`).
