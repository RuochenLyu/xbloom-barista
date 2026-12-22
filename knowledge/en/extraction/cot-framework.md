# CoT Coffee Extraction Framework for xBloom Studio

[简体中文](../../extraction/cot-framework.md) | English

Before choosing numeric parameters, reason step by step through these 5 extraction dimensions instead of blindly copying a template:

## 1. Bean Solubility & Density
- **Roast level** is the #1 driver of solubility:
  - *Ultra-light / Light*: dense, low solubility → higher thermal energy (`91–94 °C`), finer grind (`50–56` on Omni), longer bloom (`35–45 s`), higher ratio (`1:16`).
  - *Light-medium / Medium*: moderate solubility → `89–92 °C`, grind `56–62`, ratio `1:15–1:16`.
  - *Medium-dark / Dark*: porous, high solubility → lower temperature (`84–88 °C`), coarser grind (`62–70`), fewer pours (3 pours), gentler agitation (`center` / `circular`), shorter ratio (`1:14–1:15`).
- **Altitude & varietal**: High-altitude (>1800 m) Ethiopian/Kenyan/Geisha beans are denser and tolerate slightly hotter water & cleaner high-RPM grinding (`100–120 RPM`).

## 2. Processing Method → Bloom, Temperature & Agitation
- **Washed**: Cleanest structure, lower solubility than naturals → `91–94 °C`, bloom `2.5–3×` dose (`35–45 s`), spiral + circular pours, `90–100 RPM`.
- **Honey**: Sweeter, moderate fines → `89–92 °C`, bloom `3×` dose (`35 s`), `80–90 RPM`.
- **Natural**: Higher solubility, more fines & intense fruit → drop temp `1–2 °C` (`89–91 °C`), coarser by `+2–4` steps, avoid heavy late agitation (`agitate_after: false`).
- **Anaerobic / Thermal Shock / Co-ferment**: Very high solubility, easy to over-extract boozy/astringent notes → lower temp (`86–89 °C`), coarser grind (`58–64`), `70–80 RPM`, clean 3-pour profile, **disable agitation**, gentle `center`/`circular` final pour.
- **Decaf**: Fragile cell structure, more fines, fast solubility → `85–88 °C`, grind `60–66`, fewer pours and calm agitation.

## 3. Degassing (`days_off_roast`)
- **0–5 days (very fresh)**: Heavy CO₂ blocks water contact → extend bloom pause (`40–50 s`), use a gentler bloom pour (`3.0 mL/s`).
- **7–28 days (peak window)**: Standard bloom (`30–40 s`).
- **30+ days (aged)**: Low CO₂, aromatics fade → shorten bloom pause (`20–30 s`), consider slightly tighter ratio (`1:15`) and cooler tail pour to keep sweetness crisp.

## 4. Pour Structure (3–5 Pours Recommended)
- **Pour 1 (Bloom)**: `2.5–3×` dose (e.g. `40–45 mL` for `15 g`), `center` or `spiral`, `pause_s: 30–45`.
- **Middle pours (Sweetness & Body)**: Split main water into 1–2 structured pulses (`spiral` or `circular`), `pause_s: 10–20`.
- **Final pour (Balance & Clarity)**: Taper temperature down by `1–2 °C` on light/medium beans to avoid bitter/astringent tail extraction; use `center` for clean finish, `pause_s: 0`.

## 5. Exact Hardware Commit-Gate Check
- Pick an integer `dose_g` (15 g or 16 g is ideal on Omni).
- Ensure `sum(pours) == trunc(f32(ratio_byte / 10) * dose_g)` and total water `<= 500 mL` in tank mode.
- Always run `xbar recipe validate` and `xbar recipe compile` before showing the final confirmation card.
