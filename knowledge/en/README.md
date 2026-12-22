# xBloom Studio Knowledge Base (`knowledge/`)

[简体中文](../README.md) | English

Git-tracked, community-verified hardware facts, extraction methodology, dripper calibration profiles, and CI-validated starter archetypes & curated brew recipes for **xBloom Studio (J15)**.

## Directory Layout

```text
knowledge/
├── README.md              # Knowledge base overview (Chinese default)
├── SCHEMA.md              # Brew recipe YAML schema & contribution guidelines
├── schemas/
│   └── recipe.schema.json # Auto-generated JSON Schema (drift-checked by CI)
├── devices/               # Machine hardware bounds & known firmware/BLE quirks
├── drippers/              # Profiles for Omni Dripper 2, xPod, and third-party drippers
├── extraction/            # CoT extraction framework, 48mm burr grind/RPM guide, sensory refinement
├── archetypes/            # Generic starter archetypes (by process, roast, dripper, hot/iced)
├── recipes/               # Curated classic-method & origin-style brew recipes (CI L1–L4 verified)
└── en/                    # English mirrors (automatically served by `--lang en`)
```

## CLI Quick Commands

```bash
xbar kb list --lang en
xbar kb archetypes --lang en
xbar kb recipes --lang en
xbar kb search "washed light" --lang en
xbar kb show extraction/cot-framework --lang en
```

> **Personal Data Separation**: Personal beans, brews, telemetry, and tasting logs are NEVER stored here; they live outside Git in `XBAR_HOME` (default `~/.xbloom-barista`).
