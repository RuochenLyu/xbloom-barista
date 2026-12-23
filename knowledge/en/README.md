# xBloom Studio Recipe Library (`knowledge/`)

[简体中文](../README.md) | English

Pick a starting recipe for the beans you have on hand. This folder holds **60** parameter-checked xBloom Studio recipes (10 starter archetypes + 50 curated recipes; full index in [CATALOG.md](CATALOG.md)). They haven't each been brewed on hardware yet — treat them as solid starting points and dial in to taste.

## Pick by Bean or Style

| Bean / Style | Primary | Alternatives |
|---|---|---|
| Everyday Classic (3-Pour / 5-Pour) | [1:17 Classic 5-Pour](../recipes/methods/ratio-1-17-five-pour-balanced.yaml) | [1:16 Classic 3-Pour](../recipes/methods/ratio-1-16-three-pour-classic.yaml) · [1:16 Classic 5-Pour](../recipes/methods/ratio-1-16-five-pour-balanced.yaml) · [1:15 Sweet 3-Pour](../recipes/methods/ratio-1-15-three-pour-sweet.yaml) |
| Washed Light (Ethiopia / Kenya / Geisha) | [Ethiopia Yirgacheffe Washed](../recipes/origins/ethiopia-yirgacheffe-floral.yaml) | [Panama Washed Geisha 120 RPM](../recipes/origins/panama-geisha-tea-clarity.yaml) · [Kenya SL28](../recipes/origins/kenya-sl28-juicy-berry.yaml) · [Central America 4-Pour](../recipes/origins/central-america-washed-balanced.yaml) |
| Fruity Natural | [Ethiopia Guji Natural 1:17 5-Pour](../recipes/origins/ethiopia-guji-natural-berry.yaml) | [Panama Natural Geisha Wave](../recipes/origins/panama-geisha-natural-1-17-wave.yaml) · [Yunnan Natural](../recipes/origins/yunnan-specialty-natural-sweet.yaml) |
| Honey / Sweet-Forward | [Costa Rica Red/Black Honey](../recipes/origins/costa-rica-honey-caramel.yaml) | [1:17 Coarse Sweet 5-Pour](../recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) · [4:6 Sweet 5-Pour](../recipes/methods/four-six-sweet-5pour.yaml) · [Colombia Pink Bourbon](../recipes/origins/colombia-pink-bourbon-juicy.yaml) |
| Anaerobic / Thermal Shock | [Anaerobic Washed Controlled 4-Pour](../recipes/methods/anaerobic-washed-clean-four-pour.yaml) | [Colombia Anaerobic 18g 5-Pour](../recipes/origins/colombia-anaerobic-coferment-18g.yaml) · [Anaerobic Archetype](../archetypes/anaerobic-controlled.yaml) |
| Medium-Dark / Dark (Low-Bitter) | [Brazil Medium-Dark Cocoa 3-Pour](../recipes/origins/brazil-medium-dark-nutty-chocolate.yaml) | [Osmotic Flow Dark 3-Pour](../recipes/methods/osmotic-flow-dark-sweet.yaml) · [Indonesia Mandheling](../recipes/origins/indonesia-mandheling-wet-hulled.yaml) |
| Classics & Champion-Inspired | [George Peng 2025 Hot-to-Cool](../recipes/methods/peng-2025-hot-to-cool.yaml) | [Wölfl 2024 Back-Loaded](../recipes/methods/wolfl-2024-back-loaded-17g.yaml) · [Hoffmann 5-Pulse](../recipes/methods/hoffmann-one-cup-five-pulse.yaml) · [Hedrick 1-2-1](../recipes/methods/hedrick-1-2-1-long-bloom.yaml) · [Du 2019 No-Bloom](../recipes/methods/du-2019-no-bloom-fast.yaml) |
| Small / Large / Manual Bypass | [April 12g Small Cup](../recipes/methods/april-two-stage-12g.yaml) | [Rao 22g Two-Pour](../recipes/methods/rao-two-pour-22g.yaml) · [Disuanco Light Bypass](../recipes/methods/disuanco-2022-light-bypass-17g.yaml) · [Matsuya Concentrate](../recipes/methods/matsuya-dark-concentrate-dilute.yaml) |
| Flash Iced / Milk-Ready | [Omni 1:12 Iced 5-Pour](../recipes/iced/omni-iced-1-12-five-pour.yaml) | [Omni 1:11 Iced 4-Pour](../recipes/iced/omni-iced-1-11-sweet-four-pour.yaml) · [Dark Low-Bitter Iced](../recipes/iced/dark-iced-low-bitter-18g.yaml) · [Hoffmann 20g Large Iced](../recipes/iced/hoffmann-iced-large-20g.yaml) |
| Ultra-Fresh High-CO2 (0–5d) | [1:17 Double Bloom 3-Pour](../recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | [Samo Bloom 65°C](../recipes/methods/samo-bloom-low-temp-aroma.yaml) |
| Third-Party Drippers / Carafe / xPod | [V60 1:17 5-Pour Clarity](../recipes/drippers/v60-1-17-five-pour-clarity.yaml) | [Kalita Wave 4-Pour](../recipes/drippers/kalita-wave-sweet-four-pour.yaml) · [24g Share Carafe](../recipes/drippers/share-carafe-two-cups-24g.yaml) · [xPod Fast 2-Pour](../recipes/drippers/xpod-fast-two-pour-1-14.yaml) |
| External Grinder / Decaf | [External Grinder No-Grind (`8004`)](../archetypes/external-grinder-no-grind.yaml) | [Decaf Gentle Archetype](../archetypes/decaf-gentle-sweet.yaml) |

## Reference Guides

- Extraction: [CoT Framework](extraction/cot-framework.md) · [Grind & RPM](extraction/grind-and-rpm.md) · [Sensory Refinement](extraction/sensory-refinement.md)
- Hardware & Schema: [Known J15 Quirks](devices/known-issues.md) · [Dripper Profiles](../drippers/) · [Recipe Schema](SCHEMA.md)

## CLI Lookup

```bash
xbar kb recipes --ratio 17 --pours 5 --lang en
xbar kb search "washed light" --lang en
xbar kb export recipe-1-17-five-pour-balanced -o my-recipe.yaml
xbar community search "1:17" --source official --lang en   # requires [community]
```

> Personal beans and brew logs stay outside Git in `XBAR_HOME` (`~/.xbloom-barista`). See [SCHEMA.md](SCHEMA.md) and [contributing.md](../../docs/en/contributing.md) to contribute recipes.
