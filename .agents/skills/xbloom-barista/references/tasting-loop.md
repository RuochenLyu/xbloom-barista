# Tasting Feedback & Iterative Refinement Reference

## Asking for Feedback
After a cup, ask at most 2–3 lightweight directional questions (or let the user reply freely in natural language):
- Acidity / bitterness / sweetness balance?
- Any dry astringency, hollowness, or muddiness?
- Overall rating (`1–5`) if they want to give one (omit `--overall` if they did not state a number; do not invent fake scores).

## Recording & Refining
1. Translate natural language into directional balance (`-2..+2`) + defect tags (`sour`, `under_extracted`, `bitter`, `astringent`, `hollow`, `muddy`, `watery`, `too_strong`, `channeling`) while preserving the exact quote in `--notes`.
2. Call `xbar journal feedback <brew_id> ... --json`.
3. Call `xbar refine <brew_id> --json`.
4. Create a child recipe (`parent_id: <old_recipe_id>`) applying **one primary variable change** within bounded step sizes (`grind ±2–4`, `temp ±1–2 °C`, `rpm ±10`, `ratio ±1.0`), then re-validate with `xbar recipe validate`.
5. If both sourness and astringency appear together, heed `caution`: diagnose channeling/unevenness and coarsen slightly rather than grinding finer.
