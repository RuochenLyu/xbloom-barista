# xBloom Studio Curated Recipe Catalog (`CATALOG.md`)

[简体中文](../CATALOG.md) | English

Complete index of all **60** Git-tracked, CI L1–L4 & `float32` commit-gate validated local YAML recipes (10 starter archetypes + 50 curated recipes). In addition, `xbar community search / show / import` provides live unauthenticated access to **2,000+ official & community xBloom Studio recipes**.

> Quick filtering examples:
> ```bash
> xbar kb recipes --ratio 17 --pours 5 --lang en
> xbar kb recipes --group iced --lang en
> xbar kb recipes --dripper other --lang en
> xbar community search "1:17" --source official --lang en --json
> ```

---

## 1. Brewing Methods, Classics & Champion-Inspired (`knowledge/recipes/methods/` — 26)

| ID | Recipe Name | Dripper | Dose / Ratio / Water | Pours | Grind / RPM | Style & Profile |
|---|---|---|---|---|---|---|
| `recipe-1-17-five-pour-balanced` | [1:17 Classic 5-Pour · Balanced Aromatic Baseline](../recipes/methods/ratio-1-17-five-pour-balanced.yaml) | omni | 15g · 1:17 · 255mL | 5 | 56 / 100 RPM | Open aromatics, layered sweetness & acidity; flagship 1:17 baseline |
| `recipe-1-17-five-pour-sweet-coarse` | [1:17 5-Pour · Coarse Grind & Long-Bloom Sweet](../recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) | omni | 15g · 1:17 · 255mL | 5 | 66 / 60 RPM | 95→89°C taper + 50s long bloom; reduces fines clogging for high sweetness |
| `recipe-1-17-five-pour-clarity-120rpm` | [1:17 5-Pour · 120 RPM Bright Floral Clarity](../recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) | omni | 15g · 1:17 · 255mL | 5 | 54 / 120 RPM | High heat 94→92°C + 120 RPM for crisp floral and citrus transparency |
| `recipe-1-17-four-pour-standard` | [1:17 Classic 4-Pour · Smooth Sweet Standard](../recipes/methods/ratio-1-17-four-pour-standard.yaml) | omni | 15g · 1:17 · 255mL | 4 | 55 / 80 RPM | Lower agitation, rounder cohesive 1:17 everyday alternative |
| `recipe-1-17-double-bloom-single-main` | [1:17 Double Bloom · Single Main Pour](../recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | omni | 15g · 1:17 · 255mL | 3 | 48 / 110 RPM | 50+50+155 mL structure built for ultra-fresh high-CO2 light roasts |
| `recipe-1-16-three-pour-classic` | [1:16 Classic 3-Pour · Clean Daily Baseline](../recipes/methods/ratio-1-16-three-pour-classic.yaml) | omni | 15g · 1:16 · 240mL | 3 | 56 / 90 RPM | Low-agitation 45+100+95 mL forgiving daily baseline |
| `recipe-1-16-five-pour-balanced` | [1:16 Classic 5-Pour · Balanced Sweet & Bright](../recipes/methods/ratio-1-16-five-pour-balanced.yaml) | omni | 15g · 1:16 · 240mL | 5 | 56 / 100 RPM | Fuller-bodied 1:16 five-pour anchor with crisp aromatic layering |
| `recipe-1-15-three-pour-sweet` | [1:15 Sweet 3-Pour · Rich Smooth Everyday](../recipes/methods/ratio-1-15-three-pour-sweet.yaml) | omni | 15g · 1:15 · 225mL | 3 | 58 / 80 RPM | Calm 45+90+90 mL three-pour for round caramel sweetness & body |
| `recipe-1-15-five-pour-equal-pulse` | [1:15 Equal 5-Pour · Rich Uniform Sweetness](../recipes/methods/ratio-1-15-five-pour-equal-pulse.yaml) | omni | 15g · 1:15 · 225mL | 5 | 64 / 120 RPM | 5×45 mL equal pulses; denser and richer than 1:17 |
| `recipe-four-six-sweet-5pour` | [4:6 Method Adapted · Sweet 5-Pour](../recipes/methods/four-six-sweet-5pour.yaml) | omni | 15g · 1:15 · 225mL | 5 | 58 / 80 RPM | First 40% split 35+55 mL to emphasize sweetness |
| `recipe-four-six-bright-5pour` | [4:6 Method Adapted · Bright Acidity 5-Pour](../recipes/methods/four-six-bright-5pour.yaml) | omni | 15g · 1:15 · 225mL | 5 | 58 / 90 RPM | First 40% split 55+35 mL to emphasize lively fruit acidity |
| `recipe-samo-bloom-low-temp-aroma` | [Samo Bloom (65°C Low-Temp Bloom) · Aroma Lock 4-Pour](../recipes/methods/samo-bloom-low-temp-aroma.yaml) | omni | 15g · 1:16 · 240mL | 4 | 54 / 100 RPM | 65°C bloom + 92°C main extraction leveraging instant heater stepping |
| `recipe-osmotic-flow-dark-sweet` | [Osmotic Flow · Dark Roast Caramel 3-Pour](../recipes/methods/osmotic-flow-dark-sweet.yaml) | omni | 16g · 1:14 · 224mL | 3 | 68 / 60 RPM | Center-only 85→83°C gentle dark-roast extraction to keep bitterness low |
| `recipe-fast-two-pour-sweet-1-14` | [1:14 Fast 2-Pour · Rich Smooth Everyday](../recipes/methods/fast-two-pour-sweet-1-14.yaml) | omni | 15g · 1:14 · 210mL | 2 | 56 / 90 RPM | ~2-minute fast cup; rich, smooth, low bitterness |
| `recipe-nordic-ultra-light-1-18-six-pour` | [1:18 Nordic Ultra-Light · High-Extraction 6-Pour](../recipes/methods/nordic-ultra-light-1-18-six-pour.yaml) | omni | 15g · 1:18 · 270mL | 6 | 52 / 120 RPM | Built for ultra-dense Nordic roasts; 6×45 mL high-temp tea-like clarity |
| `recipe-anaerobic-washed-clean-four-pour` | [Anaerobic Washed & Light Ferment · Controlled-Temp 4-Pour](../recipes/methods/anaerobic-washed-clean-four-pour.yaml) | omni | 15g · 1:16 · 240mL | 4 | 60 / 80 RPM | 90→86°C clean taper for 15g anaerobic washed & thermal-shock lots |
| `recipe-hoffmann-one-cup-five-pulse` | [Hoffmann 1-Cup Five Pulse · High-Temp Clarity (Adapted)](../recipes/methods/hoffmann-one-cup-five-pulse.yaml) | other | 15g · 1:16.6 · 249mL | 5 | 50 / 90 RPM | Constant 95°C + 10 s pauses; high-extraction crisp V60 |
| `recipe-hedrick-1-2-1-long-bloom` | [Hedrick 1-2-1 Two-Minute Long Bloom (Adapted)](../recipes/methods/hedrick-1-2-1-long-bloom.yaml) | other | 15g · 1:17 · 255mL | 3 | 49 / 90 RPM | ~2-minute chained bloom + single 210 mL pour; minimal agitation |
| `recipe-rao-two-pour-22g` | [Rao Large-Dose Two-Pour · 22g (Adapted)](../recipes/methods/rao-two-pour-22g.yaml) | other | 22g · 1:16.5 · 363mL | 3 | 56 / 90 RPM | High thermal mass 22g bed + two 148 mL main pours |
| `recipe-april-two-stage-12g` | [April Circle-Center Small Dose · 12g (Adapted)](../recipes/methods/april-two-stage-12g.yaml) | omni | 12g · 1:16.7 · 200mL | 4 | 52 / 90 RPM | Small 12g flat-bottom cup alternating circular and center pours |
| `recipe-peng-2025-hot-to-cool` | [George Peng 2025 Inspired · Hot-to-Cool 3-Pour](../recipes/methods/peng-2025-hot-to-cool.yaml) | omni | 15g · 1:14 · 210mL | 3 | 60 / 90 RPM | 95°C floral front + 80°C cool 90 mL finish to lock sweetness |
| `recipe-wolfl-2024-back-loaded-17g` | [Martin Wölfl 2024 Inspired · Back-Loaded 4-Pour](../recipes/methods/wolfl-2024-back-loaded-17g.yaml) | omni | 17g · 1:15.9 · 270mL | 4 | 57 / 90 RPM | Steady 93°C with a calm 100 mL final wave on flat-bottom bed |
| `recipe-du-2019-no-bloom-fast` | [Du Jianing 2019 Inspired · No-Bloom Fast 3-Pour](../recipes/methods/du-2019-no-bloom-fast.yaml) | other | 16g · 1:15 · 240mL | 3 | 54 / 100 RPM | 1 s transition at 3.5 mL/s for brisk, sweet aromatics |
| `recipe-kasuya-devil-temp-drop-20g` | [Tetsu Kasuya Devil-Inspired · 90→70°C Temp Drop 4-Pour](../recipes/methods/kasuya-devil-temp-drop-20g.yaml) | other | 20g · 1:14 · 280mL | 4 | 54 / 80 RPM | 57% of water at 70°C (percolation-only temp-drop adaptation) |
| `recipe-disuanco-2022-light-bypass-17g` | [Light Roast Manual Bypass (Add Water) · Disuanco-Inspired](../recipes/methods/disuanco-2022-light-bypass-17g.yaml) | omni | 17g · 1:12 · 204mL | 3 | 50 / 100 RPM | 88°C clean concentrate; manually add ~41 mL hot water post-brew |
| `recipe-matsuya-dark-concentrate-dilute` | [Matsuya-Style Dark Concentrate (Add Water) · 25g Coarse](../recipes/methods/matsuya-dark-concentrate-dilute.yaml) | other | 25g · 1:8 · 200mL | 5 | 74 / 60 RPM | Extra-coarse 82°C concentrate; manually dilute ~1:1 with hot water |

---

## 2. Origin, Varietal & Process Profiles (`knowledge/recipes/origins/` — 12)

| ID | Recipe Name | Dripper | Dose / Ratio / Water | Pours | Grind / RPM | Ideal Bean Profile |
|---|---|---|---|---|---|---|
| `recipe-ethiopia-yirgacheffe-floral` | [Ethiopia Yirgacheffe Washed · Jasmine & White Peach](../recipes/origins/ethiopia-yirgacheffe-floral.yaml) | omni | 15g · 1:16 · 240mL | 4 | 54 / 100 RPM | Light washed Yirgacheffe / Worka / Kochere |
| `recipe-ethiopia-guji-natural-berry` | [Ethiopia Guji Natural · Strawberry & Berry 1:17 5-Pour](../recipes/origins/ethiopia-guji-natural-berry.yaml) | omni | 15g · 1:17 · 255mL | 5 | 58 / 90 RPM | Ethiopian Guji / Sidama natural berry lots |
| `recipe-kenya-sl28-juicy-berry` | [Kenya SL28 Washed · Juicy Blackcurrant & Sweetness](../recipes/origins/kenya-sl28-juicy-berry.yaml) | omni | 15g · 1:16 · 240mL | 4 | 53 / 90 RPM | High-density Kenyan AA/AB & East African washed |
| `recipe-panama-geisha-tea-clarity` | [Panama Washed Geisha · 120 RPM Tea-Like Clarity](../recipes/origins/panama-geisha-tea-clarity.yaml) | omni | 15g · 1:16 · 240mL | 4 | 55 / 120 RPM | Light / ultra-light washed Geisha |
| `recipe-panama-geisha-natural-1-17-wave` | [Panama Natural Geisha · 1:17 5-Pour Wave Floral](../recipes/origins/panama-geisha-natural-1-17-wave.yaml) | omni | 15g · 1:17 · 255mL | 5 | 57 / 120 RPM | Natural / honey Geisha lots |
| `recipe-colombia-pink-bourbon-juicy` | [Colombia Pink Bourbon · Juicy Citrus & Caramel](../recipes/origins/colombia-pink-bourbon-juicy.yaml) | omni | 16g · 1:15 · 240mL | 4 | 56 / 90 RPM | Washed / honey Colombian Pink Bourbon |
| `recipe-colombia-anaerobic-coferment-18g` | [Colombia Anaerobic / CM · 18g 5-Pour Candy Fruit](../recipes/origins/colombia-anaerobic-coferment-18g.yaml) | omni | 18g · 1:15 · 270mL | 5 | 56 / 120 RPM | Carbonic maceration, thermal shock & co-ferment |
| `recipe-costa-rica-honey-caramel` | [Costa Rica Red/Black Honey · Caramel & Stone Fruit 4-Pour](../recipes/origins/costa-rica-honey-caramel.yaml) | omni | 15g · 1:15 · 225mL | 4 | 58 / 80 RPM | Light-medium red / black honey lots |
| `recipe-central-america-washed-balanced` | [Central America Washed · Guatemala / Honduras / Nicaragua 4-Pour](../recipes/origins/central-america-washed-balanced.yaml) | omni | 15g · 1:16 · 240mL | 4 | 56 / 90 RPM | Guatemala, Honduras, Nicaragua, El Salvador washed & honey |
| `recipe-brazil-medium-dark-nutty-chocolate` | [Brazil & Latin Medium-Dark · Nutty Cocoa 3-Pour](../recipes/origins/brazil-medium-dark-nutty-chocolate.yaml) | omni | 16g · 1:15 · 240mL | 3 | 63 / 80 RPM | Medium-dark Brazil/Guatemala nutty cocoa beans & daily blends |
| `recipe-yunnan-specialty-natural-sweet` | [Yunnan Specialty Natural/Anaerobic · Clean Tropical Sweet](../recipes/origins/yunnan-specialty-natural-sweet.yaml) | omni | 15g · 1:16 · 240mL | 4 | 59 / 90 RPM | Baoshan / Pu'er / Menglian specialty naturals & anaerobics |
| `recipe-indonesia-mandheling-wet-hulled` | [Indonesia Mandheling Wet-Hulled · Creamy Cocoa 3-Pour](../recipes/origins/indonesia-mandheling-wet-hulled.yaml) | omni | 16g · 1:14 · 224mL | 3 | 67 / 60 RPM | Golden / Lintong Mandheling & dark cocoa roasts |

---

## 3. Iced & Flash-Brew Recipes (`knowledge/recipes/iced/` — 8)

| ID | Recipe Name | Dripper | Dose / Ratio / Hot Water | Pours | Grind / RPM | Recommended Server Ice |
|---|---|---|---|---|---|---|
| `recipe-omni-iced-1-12-five-pour` | [Omni 1:12 Iced Coffee 5-Pour](../recipes/iced/omni-iced-1-12-five-pour.yaml) | omni | 15g · 1:12 · 180mL | 5 | 50 / 100 RPM | 100 g solid ice (popular 5-pour iced) |
| `recipe-omni-iced-1-11-sweet-four-pour` | [Omni 1:11 Flash Iced 4-Pour · Balanced Fruit Sweetness](../recipes/iced/omni-iced-1-11-sweet-four-pour.yaml) | omni | 15g · 1:11 · 165mL | 4 | 49 / 100 RPM | 100 g solid ice (balanced everyday 4-pour flash brew) |
| `recipe-xpod-iced-1-10-five-pour` | [xPod 1:10 Iced Coffee 5-Pour](../recipes/iced/xpod-iced-1-10-five-pour.yaml) | xpod | 15g · 1:10 · 150mL | 5 | 48 / 100 RPM | 100 g solid ice (popular xPod 5-pour iced) |
| `recipe-omni-iced-1-10-bright-three-pour` | [Omni 1:10 Iced 3-Pour · Bright Floral Flash Brew](../recipes/iced/omni-iced-1-10-bright-three-pour.yaml) | omni | 15g · 1:10 · 150mL | 3 | 48 / 110 RPM | 100 g solid ice |
| `recipe-omni-iced-1-9-intense-milk-ready` | [Omni 1:9 Intense Iced Concentrate (Iced / Milk-Ready)](../recipes/iced/omni-iced-1-9-intense-milk-ready.yaml) | omni | 15g · 1:9 · 135mL | 3 | 44 / 100 RPM | 80 g ice (or 60 g + cold milk/coconut) |
| `recipe-japanese-iced-v60-flash` | [Japanese Flash Iced V60 · Crisp Citrus](../recipes/iced/japanese-iced-v60-flash.yaml) | other | 16g · 1:10 · 160mL | 3 | 47 / 100 RPM | 100 g solid ice |
| `recipe-hoffmann-iced-large-20g` | [Hoffmann Large Flash Iced · 20g (Adapted)](../recipes/iced/hoffmann-iced-large-20g.yaml) | other | 20g · 1:9.2 · 184mL | 2 | 50 / 90 RPM | 120 g solid ice (60/40 full-mug flash iced) |
| `recipe-dark-iced-low-bitter-18g` | [Dark Roast Low-Bitter Iced · 18g 3-Pour](../recipes/iced/dark-iced-low-bitter-18g.yaml) | omni | 18g · 1:9 · 162mL | 3 | 58 / 70 RPM | 110 g solid ice (88→84°C dark-roast iced black or milk base) |

---

## 4. Drippers, Share Carafe & xPod (`knowledge/recipes/drippers/` — 4)

| ID | Recipe Name | Dripper | Dose / Ratio / Water | Pours | Grind / RPM | Notes |
|---|---|---|---|---|---|---|
| `recipe-v60-1-17-five-pour-clarity` | [V60 Conical · 1:17 5-Pour High-Clarity](../recipes/drippers/v60-1-17-five-pour-clarity.yaml) | other | 15g · 1:17 · 255mL | 5 | 51 / 100 RPM | Hario V60 / Origami conical filters |
| `recipe-kalita-wave-sweet-four-pour` | [Kalita Wave Flat-Bottom · Velvety Sweet 4-Pour](../recipes/drippers/kalita-wave-sweet-four-pour.yaml) | other | 15g · 1:16 · 240mL | 4 | 57 / 80 RPM | Kalita Wave 155/185 flat-bottom filters |
| `recipe-share-carafe-two-cups-24g` | [Two-Cup Share Carafe · 24g / 384mL 4-Pour](../recipes/drippers/share-carafe-two-cups-24g.yaml) | other | 24g · 1:16 · 384mL | 4 | 64 / 90 RPM | Size 02+ third-party dripper (within tank limit) |
| `recipe-xpod-fast-two-pour-1-14` | [xPod 1:14 Fast 2-Pour · Concentrated Sweet](../recipes/drippers/xpod-fast-two-pour-1-14.yaml) | xpod | 15g · 1:14 · 210mL | 2 | 55 / 110 RPM | Official 15g xPod fast sweet brew |

---

## 5. Generic Starter Archetypes (`knowledge/archetypes/` — 10)

Run `xbar kb archetypes --lang en` to inspect all 10 baseline archetypes: `washed-light-bright`, `natural-fruity-sweet`, `honey-balanced-medium`, `anaerobic-controlled`, `dark-low-bitterness`, `iced-pour-over`, `v60-washed-light`, `decaf-gentle-sweet`, `external-grinder-no-grind`, and `xpod-balanced-15g`.
