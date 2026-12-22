# CoT Coffee Extraction Framework for xBloom Studio

[简体中文](../../extraction/cot-framework.md) | English

Before choosing numeric parameters, reason step by step through these 6 extraction dimensions — incorporating user preferences (`preferred_ratio` / `preferred_pours`) and the curated library ([`CATALOG.md`](../CATALOG.md)) instead of blindly copying one template:

## 1. Bean Solubility & Density
- **Roast level** drives baseline solubility:
  - *Nordic ultra-light*: very dense, low solubility → `93–95 °C`, grind `50–55`, `100–120 RPM`, ratio `1:17–1:18`, 5–6 pulses.
  - *Light*: dense → `91–94 °C`, grind `52–58` (Omni), bloom `35–45 s`, ratio `1:16–1:17`.
  - *Light-medium / Medium*: moderate solubility → `89–92 °C`, grind `56–64`, ratio `1:15–1:16`.
  - *Medium-dark / Dark*: porous, high solubility → `83–88 °C`, grind `64–70`, `60–70 RPM`, 3 gentle `center`/`circular` pours, ratio `1:14–1:15`.
- **Altitude & varietal**: High-altitude (>1800 m) Ethiopian, Kenyan, and Panama Geisha lots tolerate higher heat and high-RPM (`100–120`) clarity grinding.

## 2. Processing Method → Bloom, Temperature & Agitation
- **Washed**: Cleanest structure → `91–94 °C`, bloom `2.5–3.5×` dose (`35–45 s`), `spiral` + `circular`, `90–120 RPM`.
- **Honey**: Sweeter, moderate fines → `89–92 °C`, bloom `3×` dose (`35 s`), `80–90 RPM`.
- **Natural**: Higher solubility & fines → drop temp `1–2 °C` (`88–91 °C`), coarsen `+2–4` steps, avoid heavy late agitation.
- **Anaerobic / CM / Co-ferment**: Very high solubility → lower temp (`86–90 °C`), grind `56–64` or `120 RPM` for cleaner particle cut, **disable vibration**, finish with cool `center` pour.
- **Wet-Hulled (Mandheling)**: Porous → `84–86 °C`, coarse `66–70`, `60 RPM`, gentle 3-pour structure.
- **Decaf**: Fragile cell structure, more fines → `85–88 °C`, grind `60–66`, calm 3-pour profile.

## 3. Ratio & Pour-Count Selection Matrix (Grounded in Real xBloom Studio Data)

> Empirical reference (sampled from public official recipes on `collective-api.xbloom.com`, guideline only): **5-pour (~38%) and 4-pour (~36%)** are the most common structures; **1:16, 1:17 (~23%), and 1:15** are the top three hot ratios; and **120 RPM** is frequently used for aromatic light roasts.

| Ratio | Water (15 g dose) | Cup Style | Best Use Cases |
|---|---|---|---|
| `1:9 – 1:10` | `135 – 150 mL` | Concentrated flash iced / milk base | Over 100 g solid ice (Omni / xPod / V60) |
| `1:12` | `180 mL` | Popular 5-pour iced pour-over | Over 90–110 g ice for fuller fruit sweetness |
| `1:14` | `210 mL` | Rich, syrupy, fast drawdown | Dark/Mandheling, Osmotic Flow, fast 2-pour |
| `1:15` | `225 mL` | Dense sweetness & body | 4:6 5-pour, honey, medium roasts, 18 g anaerobic |
| `1:16` | `240 mL` | Balanced all-rounder | Everyday washed/natural, Samo Bloom, Kalita/carafe |
| `1:17` | `255 mL` | **Open aromatics & layered clarity** | **Flagship 1:17 5-pour** (washed, fruity natural, Geisha, coarse-sweet) |
| `1:18` | `270 mL` | High-extraction tea-like clarity | Nordic ultra-light 6-pour pulses |

### Structure & Technique Selection
- **2-pour**: Fastest drawdown, smooth sweetness (`1:14`).
- **3-pour**: Controlled low-agitation extraction for dark/anaerobic/decaf/Osmotic Flow, or Double-Bloom + single main pour (`50+50+155`).
- **4-pour**: Smooth, forgiving, cohesive daily pour-over.
- **5-pour**: Flagship xBloom Studio choreography — elevates aromatics and sweetness (`1:17` balanced/coarse-sweet/120 RPM, `4:6` sweet/bright, `1:15` equal pulse, `1:12`/`1:10` iced 5-pour).
- **Samo Bloom (Low-Temp Bloom)**: `65 °C` 45 s bloom followed by `92 °C` main extraction — takes unique advantage of xBloom Studio's instant variable-temp heater to retain volatile florals.

## 4. Degassing (`days_off_roast`)
- **0–5 days (very fresh)**: Extend bloom (`40–50 s`) or pick a **double-bloom** structure.
- **7–28 days (peak window)**: Standard bloom (`30–40 s`).
- **30+ days (aged)**: Shorten bloom (`20–30 s`), consider tightening ratio slightly (`1:17 → 1:16`) and cooling the tail pour.

## 5. Dripper & User Preference Alignment
- Respect configured `preferred_ratio` (e.g., `17.0`) and `preferred_pours` (e.g., `5`) as the primary structural frame whenever compatible with the bean, then tune grind, temperature, and RPM to match roast & process.
- Conical drippers (`other`, V60/Origami) drain faster than Omni → grind `2–5` steps finer; two-cup share carafes (20–24 g) require coarser grind (`62–66`) and brisker flow (`3.2–3.4 mL/s`).

## 6. Exact Hardware Commit-Gate Check
- Pick an integer `dose_g`; ensure `sum(pours) == trunc(f32(ratio_byte / 10) * dose_g)` and total water `<= 500 mL` in tank mode.
- Always run `xbar recipe validate` and `xbar recipe compile` before presenting the final confirmation card.
