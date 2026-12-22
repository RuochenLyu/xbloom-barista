# Sensory Diagnosis & Single-Variable Refinement Guide

[简体中文](../../extraction/sensory-refinement.md) | English

Change **one primary variable per cup** (or at most two tightly coupled ones when scaling ratio), keeping step sizes bounded:
- Grind size: `±2–4` steps
- Water temperature: `±1–2 °C`
- RPM: `±10`
- Ratio: `±1.0` (always re-run `xbar recipe scale` or `normalize` to preserve the float32 commit gate!)

| Sensory Signal | Likely Cause | First Lever | Alternative Lever |
|---|---|---|---|
| Sharp/sour acidity, hollow sweetness, fast drawdown | Under-extraction | Grind **-3 steps** finer | Raise Pour 1–2 temp **+2 °C** |
| Bitter, dry/astringent finish, slow drawdown | Over-extraction | Grind **+3 steps** coarser | Drop final pour temp **-2 °C** |
| **Both sour AND bitter/astringent** | Channeling / uneven extraction | Grind **+2 steps** coarser & calm pours (do NOT go finer!) | Switch final pour to `center`, disable agitation |
| Muddy / muted clarity | Excess agitation or fines migration | Raise RPM **+10** or disable agitation | Switch late pours to `center` |
| Watery / thin body (flavor balanced) | Low TDS / long ratio | Tighten ratio **-1.0** (e.g. 1:16 → 1:15) | Lower RPM **-10** |
| Too intense / heavy (flavor balanced) | High TDS / tight ratio | Lengthen ratio **+1.0** (e.g. 1:15 → 1:16) | Raise RPM **+10** |
