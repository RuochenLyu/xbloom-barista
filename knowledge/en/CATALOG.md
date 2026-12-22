# xBloom Studio Curated Recipe Catalog (`CATALOG.md`)

[简体中文](../CATALOG.md) | English

Complete index of all **41** Git-tracked, CI L1–L4 & float32 commit-gate validated local YAML recipes (10 starter archetypes + 31 curated recipes). In addition, `xbar community search / show / import` provides live unauthenticated access to **2,000+ official & community xBloom Studio recipes**.

```bash
xbar kb recipes --ratio 17 --pours 5 --lang en
xbar kb recipes --group iced --lang en
xbar kb recipes --dripper other --lang en
xbar community search "1:17" --source official --lang en --json
```

## 1. Brewing Methods & Ratio Families (`knowledge/recipes/methods/` — 12)
- `recipe-1-17-five-pour-balanced` — 1:17 Classic 5-Pour · Balanced Aromatic Baseline (Omni, 15g/255mL, 56 / 100 RPM)
- `recipe-1-17-five-pour-sweet-coarse` — 1:17 5-Pour · Coarse Grind & Long-Bloom Sweet (Omni, 15g/255mL, 66 / 60 RPM)
- `recipe-1-17-five-pour-clarity-120rpm` — 1:17 5-Pour · 120 RPM Bright Floral Clarity (Omni, 15g/255mL, 54 / 120 RPM)
- `recipe-1-17-four-pour-standard` — 1:17 Classic 4-Pour · Smooth Sweet Standard (Omni, 15g/255mL, 55 / 80 RPM)
- `recipe-1-17-double-bloom-single-main` — 1:17 Double Bloom · Single Main Pour (Omni, 15g/255mL, 48 / 110 RPM)
- `recipe-1-15-five-pour-equal-pulse` — 1:15 Equal 5-Pour · Rich Uniform Sweetness (Omni, 15g/225mL, 64 / 120 RPM)
- `recipe-four-six-sweet-5pour` — 4:6 Method Adapted · Sweet 5-Pour (Omni, 15g/225mL, 58 / 80 RPM)
- `recipe-four-six-bright-5pour` — 4:6 Method Adapted · Bright Acidity 5-Pour (Omni, 15g/225mL, 58 / 90 RPM)
- `recipe-samo-bloom-low-temp-aroma` — Samo Bloom (65°C Low-Temp Bloom) · Aroma Lock 4-Pour (Omni, 15g/240mL, 54 / 100 RPM)
- `recipe-osmotic-flow-dark-sweet` — Osmotic Flow · Dark Roast Caramel 3-Pour (Omni, 16g/224mL, 68 / 60 RPM)
- `recipe-fast-two-pour-sweet-1-14` — 1:14 Fast 2-Pour · Rich Smooth Everyday (Omni, 15g/210mL, 56 / 90 RPM)
- `recipe-nordic-ultra-light-1-18-six-pour` — 1:18 Nordic Ultra-Light · High-Extraction 6-Pour (Omni, 15g/270mL, 52 / 120 RPM)

## 2. Origin, Varietal & Process Profiles (`knowledge/recipes/origins/` — 10)
- `recipe-ethiopia-yirgacheffe-floral` — Ethiopia Yirgacheffe Washed · Jasmine & White Peach (15g · 1:16 · 4p)
- `recipe-ethiopia-guji-natural-berry` — Ethiopia Guji Natural · Strawberry & Berry 1:17 5-Pour (15g · 1:17 · 5p)
- `recipe-kenya-sl28-juicy-berry` — Kenya SL28 Washed · Juicy Blackcurrant & Sweetness (15g · 1:16 · 4p)
- `recipe-panama-geisha-tea-clarity` — Panama Washed Geisha · 120 RPM Tea-Like Clarity (15g · 1:16 · 4p)
- `recipe-panama-geisha-natural-1-17-wave` — Panama Natural Geisha · 1:17 5-Pour Wave Floral (15g · 1:17 · 5p)
- `recipe-colombia-pink-bourbon-juicy` — Colombia Pink Bourbon · Juicy Citrus & Caramel (16g · 1:15 · 4p)
- `recipe-colombia-anaerobic-coferment-18g` — Colombia Anaerobic / CM · 18g 5-Pour Candy Fruit (18g · 1:15 · 5p)
- `recipe-costa-rica-honey-caramel` — Costa Rica Red/Black Honey · Caramel & Stone Fruit 4-Pour (15g · 1:15 · 4p)
- `recipe-yunnan-specialty-natural-sweet` — Yunnan Specialty Natural/Anaerobic · Clean Tropical Sweet (15g · 1:16 · 4p)
- `recipe-indonesia-mandheling-wet-hulled` — Indonesia Mandheling Wet-Hulled · Creamy Cocoa 3-Pour (16g · 1:14 · 3p)

## 3. Iced & Flash-Brew Recipes (`knowledge/recipes/iced/` — 5)
- `recipe-omni-iced-1-12-five-pour` — Omni 1:12 Iced Coffee 5-Pour over 100g Ice (15g · 180mL · 5p)
- `recipe-xpod-iced-1-10-five-pour` — xPod 1:10 Iced Coffee 5-Pour over 100g Ice (15g · 150mL · 5p)
- `recipe-omni-iced-1-10-bright-three-pour` — Omni 1:10 Iced 3-Pour · Bright Floral Flash Brew (15g · 150mL · 3p)
- `recipe-omni-iced-1-9-intense-milk-ready` — Omni 1:9 Intense Iced Concentrate / Milk-Ready (15g · 135mL · 3p)
- `recipe-japanese-iced-v60-flash` — Japanese Flash Iced V60 · Crisp Citrus over 100g Ice (`other`, 16g · 160mL · 3p)

## 4. Drippers, Share Carafe & xPod (`knowledge/recipes/drippers/` — 4)
- `recipe-v60-1-17-five-pour-clarity` — V60 Conical · 1:17 5-Pour High-Clarity (`other`, 15g · 255mL · 5p)
- `recipe-kalita-wave-sweet-four-pour` — Kalita Wave Flat-Bottom · Velvety Sweet 4-Pour (`other`, 15g · 240mL · 4p)
- `recipe-share-carafe-two-cups-24g` — Two-Cup Share Carafe · 24g / 384mL 4-Pour (`other`, 24g · 384mL · 4p)
- `recipe-xpod-fast-two-pour-1-14` — xPod 1:14 Fast 2-Pour · Concentrated Sweet (`xpod`, 15g · 210mL · 2p)

## 5. Generic Starter Archetypes (`knowledge/archetypes/` — 10)
Run `xbar kb archetypes --lang en` to inspect all 10 baseline archetypes covering washed, natural, honey, anaerobic, dark, iced, V60, decaf, external grinder (no-grind `8004`), and xPod.
