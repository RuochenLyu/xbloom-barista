"""Bean catalog, agent context assembly, tasting log, and deterministic refinement engine."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from ..config import AppConfig
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import (
    Bean,
    BrewRecord,
    Recipe,
    RefinementChange,
    RefinementSuggestion,
    TastingFeedback,
)
from ..knowledge_base.loader import KnowledgeBase
from ..storage.journal import JournalStore, generate_ulid


def add_bean(config: AppConfig, raw_bean: dict[str, Any]) -> Bean:
    data = dict(raw_bean)
    if not data.get("id"):
        data["id"] = generate_ulid("bean")
    if not data.get("created_at"):
        data["created_at"] = datetime.now(UTC).isoformat()
    bean = Bean.model_validate(data)
    JournalStore(config).save_bean(bean)
    return bean


def build_agent_context(
    config: AppConfig,
    *,
    bean_id: str | None = None,
    iced: bool = False,
    include_simulated: bool = False,
) -> dict[str, Any]:
    """Assemble everything an AI barista needs in one structured call."""
    store = JournalStore(config)
    kb = KnowledgeBase()

    bean: Bean | None = None
    bean_brews: list[BrewRecord] = []
    if bean_id is not None:
        bean = store.get_bean(bean_id)
        bean_brews = store.list_brews(
            bean_id=bean_id, include_simulated=include_simulated, limit=10
        )

    recent_brews = store.list_brews(include_simulated=include_simulated, limit=10)
    similar_brews: list[dict[str, Any]] = []
    if bean is not None:
        beans_by_id = {b.id: b for b in store.list_beans()}
        for brew in recent_brews:
            if brew.bean_id == bean.id or brew.bean_id not in beans_by_id:
                continue
            other = beans_by_id[brew.bean_id]
            score = 0
            if bean.process and other.process and bean.process.lower() == other.process.lower():
                score += 2
            if bean.roast_level != "unknown" and bean.roast_level == other.roast_level:
                score += 2
            if bean.origin and other.origin and bean.origin.lower() == other.origin.lower():
                score += 1
            if score > 0 and (brew.tasting is None or (brew.tasting.overall or 0) >= 4):
                similar_brews.append(
                    {
                        "brew_id": brew.id,
                        "bean_name": other.name,
                        "recipe_id": brew.recipe_id,
                        "overall": brew.tasting.overall if brew.tasting else None,
                        "similarity_score": score,
                    }
                )

    archetypes = kb.recommend_archetypes(
        process=bean.process if bean else None,
        roast_level=bean.roast_level if bean else None,
        iced=iced,
    )

    return {
        "bean": (
            {
                **bean.model_dump(mode="json"),
                "days_off_roast": bean.days_off_roast(date.today()),
            }
            if bean
            else None
        ),
        "bean_brew_history": [
            {
                "brew_id": b.id,
                "created_at": b.created_at.isoformat(),
                "days_off_roast": b.days_off_roast,
                "recipe_id": b.recipe_id,
                "status": b.execution.status,
                "simulated": b.execution.simulated,
                "tasting": b.tasting.model_dump(mode="json") if b.tasting else None,
            }
            for b in bean_brews
        ],
        "similar_high_rated_brews": similar_brews[:5],
        "recommended_archetypes": archetypes,
        "device_constraints": {
            "default_dripper": config.default_dripper,
            "water_source": config.water_source,
            "max_water_ml": (
                spec.WATER_PLUMBED_MAX_ML
                if config.water_source == "plumbed"
                else spec.WATER_TANK_HARD_MAX_ML
            ),
            "grind_range": [spec.GRIND_MIN, spec.GRIND_MAX],
            "rpm_range": [spec.RPM_MIN, spec.RPM_MAX, spec.RPM_STEP],
            "temp_domain": "RT | 40..95 | BP (96 and 97 invalid)",
            "flow_range_ml_s": [spec.FLOW_MIN_ML_S, spec.FLOW_MAX_ML_S],
            "pause_range_s": [spec.PAUSE_MIN_S, spec.PAUSE_MAX_S],
            "commit_gate": "trunc(f32(ratio_byte/10) * dose_g) == sum(pours)",
        },
    }


def record_tasting_feedback(
    config: AppConfig,
    brew_id: str,
    raw_feedback: dict[str, Any],
) -> BrewRecord:
    tasting = TastingFeedback.model_validate(raw_feedback)
    return JournalStore(config).record_tasting(brew_id, tasting)


def suggest_refinement(config: AppConfig, brew_id: str) -> RefinementSuggestion:
    """Deterministic single-variable extraction refinement engine.

    Produces bounded, explainable candidate adjustments (grind +/-2..4, temp +/-1..2 °C,
    RPM +/-10, or ratio +/-1.0) so the agent chooses and explains instead of improvising wildly.
    """
    store = JournalStore(config)
    brew = store.get_brew(brew_id)
    if brew.tasting is None:
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Brew '{brew_id}' has no tasting feedback recorded yet.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint=f"Record tasting notes first via `xbar journal feedback {brew_id}`.",
        )

    recipe = Recipe.model_validate(brew.recipe_snapshot)
    t = brew.tasting
    defects = set(t.defects)
    bal = t.balance

    is_under = "sour" in defects or "under_extracted" in defects or bal.acidity >= 1
    is_over = "bitter" in defects or "astringent" in defects or bal.bitterness >= 1
    is_muddy = "muddy" in defects
    is_watery = "watery" in defects or bal.body <= -1
    is_strong = "too_strong" in defects or bal.body >= 1

    grind = recipe.grinder.size if recipe.grinder.enabled and recipe.grinder.size else None
    rpm = recipe.grinder.rpm if recipe.grinder.enabled and recipe.grinder.rpm else None
    last_pour_idx = len(recipe.pours) - 1
    last_temp = recipe.pours[last_pour_idx].temperature

    # Case 1: Mixed sour + bitter/astringent -> likely uneven extraction / channeling!
    if is_under and is_over:
        if grind is not None:
            new_grind = min(spec.GRIND_MAX, grind + 2)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=f"+{new_grind - grind} steps coarser",
                reason="Coarsen slightly to reduce channeling and fines-driven astringency before chasing higher extraction.",
            )
        else:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].pattern",
                current=recipe.pours[last_pour_idx].pattern,
                proposed="center",
                delta_desc="switch final pour to center",
                reason="Reduce late-stage agitation to calm uneven extraction/astringency.",
            )
        alts: list[RefinementChange] = []
        if isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
            alts.append(
                RefinementChange(
                    parameter=f"pours[{last_pour_idx}].temperature",
                    current=last_temp,
                    proposed=last_temp - 2,
                    delta_desc="-2 °C on final pour",
                    reason="Lower late-extraction temperature to curb dry astringent finish.",
                )
            )
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Mixed sourness and bitterness/astringency points to uneven extraction or channeling rather than simple under-extraction.",
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=["dose_g", "ratio", "bloom_volume_and_pause"],
            caution="Do NOT blindly grind finer or raise overall water temperature when sourness and astringency coexist.",
        )

    # Case 2: Clear over-extraction / bitterness / astringency
    if is_over:
        alts = []
        if grind is not None and grind < spec.GRIND_MAX:
            new_grind = min(spec.GRIND_MAX, grind + 3)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=f"+{new_grind - grind} steps coarser",
                reason="Reduce surface area and contact time to eliminate dry bitterness/astringency.",
            )
            if isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
                alts.append(
                    RefinementChange(
                        parameter=f"pours[{last_pour_idx}].temperature",
                        current=last_temp,
                        proposed=last_temp - 2,
                        delta_desc="-2 °C on final pour",
                        reason="Taper late-stage water temperature while preserving early aroma.",
                    )
                )
        elif isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current=last_temp,
                proposed=last_temp - 2,
                delta_desc="-2 °C on final pour",
                reason="Lower extraction temperature when external grind is fixed.",
            )
        else:
            new_ratio = max(spec.RATIO_MIN, round(recipe.ratio - 1.0, 1))
            primary = RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=f"1:{recipe.ratio} -> 1:{new_ratio}",
                reason="Shorten total water volume to avoid tail over-extraction.",
            )
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Over-extraction or late-stage astringency.",
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=["dose_g", "ratio", "pour_count"],
        )

    # Case 3: Clear under-extraction / sharp acidity / hollow sweetness
    if is_under or "hollow" in defects or bal.sweetness <= -1:
        alts = []
        if grind is not None and grind > spec.GRIND_MIN:
            new_grind = max(spec.GRIND_MIN, grind - 3)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=f"-{grind - new_grind} steps finer",
                reason="Increase extraction yield to round out sharp acidity and lift sweetness.",
            )
            first_temp = recipe.pours[0].temperature
            if isinstance(first_temp, int) and first_temp <= spec.TEMP_MAX_C - 2:
                alts.append(
                    RefinementChange(
                        parameter="pours[0..1].temperature",
                        current=first_temp,
                        proposed=first_temp + 2,
                        delta_desc="+2 °C on bloom & second pour",
                        reason="Raise early thermal energy to boost sweetness without extending grind fines.",
                    )
                )
        else:
            first_temp = recipe.pours[0].temperature
            new_temp = min(spec.TEMP_MAX_C, first_temp + 2) if isinstance(first_temp, int) else 93
            primary = RefinementChange(
                parameter="pours[0].temperature",
                current=first_temp,
                proposed=new_temp,
                delta_desc="+2 °C",
                reason="Raise extraction temperature when grinder is disabled.",
            )
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Under-extraction (sharp acidity or underdeveloped sweetness).",
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=["dose_g", "ratio", "rpm"],
        )

    # Case 4: Muddy clarity -> RPM up or calmer late pour
    if is_muddy:
        if rpm is not None and rpm <= spec.RPM_MAX - spec.RPM_STEP:
            primary = RefinementChange(
                parameter="grinder.rpm",
                current=rpm,
                proposed=rpm + spec.RPM_STEP,
                delta_desc=f"+{spec.RPM_STEP} RPM",
                reason="Higher RPM on xBloom Studio's 48mm conical burrs tends to improve cup clarity.",
            )
        else:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].pattern",
                current=recipe.pours[last_pour_idx].pattern,
                proposed="center",
                delta_desc="calm final pour to center",
                reason="Reduce slurry agitation to minimize fines migration.",
            )
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Clarity muted by excessive agitation or fines.",
            confidence="medium",
            primary_change=primary,
            keep_unchanged=["dose_g", "ratio", "grinder.size"],
        )

    # Case 5: Watery / light body vs too strong
    if is_watery:
        new_ratio = max(spec.RATIO_MIN, round(recipe.ratio - 1.0, 1))
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Cup tastes thin/watery with acceptable flavor balance.",
            confidence="medium",
            primary_change=RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=f"tighten ratio 1:{recipe.ratio} -> 1:{new_ratio}",
                reason="Increase beverage strength (TDS) while keeping extraction profile intact (remember to run `xbar recipe scale`).",
            ),
            keep_unchanged=["grinder.size", "temperatures"],
        )

    if is_strong:
        new_ratio = min(spec.RATIO_MAX, round(recipe.ratio + 1.0, 1))
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis="Cup tastes overly concentrated/intense.",
            confidence="medium",
            primary_change=RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=f"lengthen ratio 1:{recipe.ratio} -> 1:{new_ratio}",
                reason="Open up clarity and lower TDS (run `xbar recipe scale` to re-align commit gate).",
            ),
            keep_unchanged=["grinder.size", "temperatures"],
        )

    # Default: Already balanced! Suggest saving or tiny exploratory polish
    return RefinementSuggestion(
        brew_id=brew_id,
        base_recipe_id=recipe.id,
        diagnosis="Cup is well-balanced; consider locking this recipe as your baseline for this bean.",
        confidence="medium",
        primary_change=RefinementChange(
            parameter="none",
            current="baseline",
            proposed="keep",
            delta_desc="keep current recipe",
            reason="No strong extraction defects reported; optionally test +/-10 RPM to compare clarity vs body.",
        ),
        keep_unchanged=["all"],
    )
