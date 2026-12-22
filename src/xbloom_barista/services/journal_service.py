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
from ..i18n import Language, resolve_lang, t
from ..knowledge_base.loader import KnowledgeBase
from ..storage.journal import JournalStore, generate_ulid


def _keep_without(base: list[str], changed_param: str) -> list[str]:
    """Filter ``keep_unchanged`` so it never contradicts ``primary_change.parameter``."""
    out: list[str] = []
    for item in base:
        if item == changed_param:
            continue
        if item == "rpm" and changed_param == "grinder.rpm":
            continue
        if item == "temperatures" and "temperature" in changed_param:
            continue
        if item == "grinder.size" and changed_param == "grinder.size":
            continue
        out.append(item)
    return out


def _recipe_summary_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    grinder = snapshot.get("grinder") if isinstance(snapshot.get("grinder"), dict) else {}
    pours = snapshot.get("pours") if isinstance(snapshot.get("pours"), list) else []
    return {
        "dripper": snapshot.get("dripper"),
        "dose_g": snapshot.get("dose_g"),
        "ratio": snapshot.get("ratio"),
        "grind_size": grinder.get("size") if grinder.get("enabled") else None,
        "rpm": grinder.get("rpm") if grinder.get("enabled") else None,
        "pour_count": len(pours),
    }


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
    lang: Language | None = None,
) -> dict[str, Any]:
    """Assemble everything an AI barista needs in one structured call."""
    eff_lang = resolve_lang(lang, config.language)
    store = JournalStore(config)
    kb = KnowledgeBase()

    bean: Bean | None = None
    bean_brews: list[BrewRecord] = []
    if bean_id is not None:
        bean = store.get_bean(bean_id)
        bean_brews = store.list_brews(
            bean_id=bean_id, include_simulated=include_simulated, limit=10
        )

    days_off = bean.days_off_roast(date.today()) if bean else None

    recent_brews = store.list_brews(include_simulated=include_simulated, limit=50)
    similar_brews: list[dict[str, Any]] = []
    if bean is not None:
        beans_by_id = {b.id: b for b in store.list_beans()}
        for brew in recent_brews:
            if brew.bean_id == bean.id or brew.bean_id not in beans_by_id:
                continue
            # Strictly require a recorded high rating (>= 4/5); never treat untasted brews as high-rated
            if brew.tasting is None or (brew.tasting.overall or 0) < 4:
                continue
            other = beans_by_id[brew.bean_id]
            score = 0
            if bean.process and other.process and bean.process.lower() == other.process.lower():
                score += 2
            if bean.roast_level != "unknown" and bean.roast_level == other.roast_level:
                score += 2
            if bean.origin and other.origin and bean.origin.lower() == other.origin.lower():
                score += 1
            if bean.region and other.region and bean.region.lower() == other.region.lower():
                score += 1
            if bean.varietal and other.varietal and bean.varietal.lower() == other.varietal.lower():
                score += 1
            if score > 0:
                similar_brews.append(
                    {
                        "brew_id": brew.id,
                        "bean_name": other.name,
                        "recipe_id": brew.recipe_id,
                        "overall": brew.tasting.overall,
                        "similarity_score": score,
                        "recipe_summary": _recipe_summary_from_snapshot(brew.recipe_snapshot),
                    }
                )
        similar_brews.sort(
            key=lambda item: (item["similarity_score"], item["overall"] or 0),
            reverse=True,
        )

    archetypes = kb.recommend_archetypes(
        process=bean.process if bean else None,
        roast_level=bean.roast_level if bean else None,
        dripper=config.default_dripper,
        water_source=config.water_source,
        preferred_ratio=config.preferred_ratio,
        preferred_pours=config.preferred_pours,
        iced=iced,
        lang=eff_lang,
    )
    curated_recipes = kb.recommend_recipes(
        process=bean.process if bean else None,
        roast_level=bean.roast_level if bean else None,
        origin=bean.origin if bean else None,
        region=bean.region if bean else None,
        varietal=bean.varietal if bean else None,
        days_off_roast=days_off,
        dripper=config.default_dripper,
        water_source=config.water_source,
        preferred_ratio=config.preferred_ratio,
        preferred_pours=config.preferred_pours,
        iced=iced,
        lang=eff_lang,
        limit=5,
    )

    return {
        "language": eff_lang,
        "user_preferences": {
            "default_dripper": config.default_dripper,
            "preferred_ratio": config.preferred_ratio,
            "preferred_pours": config.preferred_pours,
        },
        "bean": (
            {
                **bean.model_dump(mode="json"),
                "days_off_roast": days_off,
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
        "recommended_recipes": curated_recipes,
        "device_constraints": {
            "default_dripper": config.default_dripper,
            "water_source": config.water_source,
            "max_water_ml": spec.effective_water_limit_ml(config.water_source),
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


def _baseline_suggestion(
    brew_id: str, recipe: Recipe, eff_lang: Language, *, high_score: bool
) -> RefinementSuggestion:
    return RefinementSuggestion(
        brew_id=brew_id,
        base_recipe_id=recipe.id,
        diagnosis=t(
            "refine.balanced_high_score.diagnosis" if high_score else "refine.balanced.diagnosis",
            eff_lang,
        ),
        confidence="high" if high_score else "medium",
        primary_change=RefinementChange(
            parameter="none",
            current="baseline",
            proposed="keep",
            delta_desc=t("refine.balanced.delta", eff_lang),
            reason=t("refine.balanced.reason", eff_lang),
        ),
        keep_unchanged=["all"],
    )


def suggest_refinement(
    config: AppConfig, brew_id: str, *, lang: Language | None = None
) -> RefinementSuggestion:
    """Deterministic single-variable extraction refinement engine.

    Produces bounded, non-zero-delta, explainable candidate adjustments (grind +/-2..3,
    temp +/-1..2 °C, RPM +10, pour pattern calming, or ratio +/-1.0) in the selected
    language (`zh` default, or `en`).
    """
    eff_lang = resolve_lang(lang, config.language)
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
    tasting = brew.tasting
    defects = set(tasting.defects)
    bal = tasting.balance

    # High-score cups with zero reported defects should be locked as baseline rather than over-tuned
    if not defects and (
        (tasting.overall or 0) >= 5
        or (
            (tasting.overall or 0) >= 4
            and bal.acidity == 0
            and bal.sweetness >= 0
            and bal.bitterness == 0
            and bal.body == 0
        )
    ):
        return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=True)

    is_channeling = "channeling" in defects
    is_under = "sour" in defects or "under_extracted" in defects or bal.acidity >= 1
    is_over = "bitter" in defects or "astringent" in defects or bal.bitterness >= 1
    is_muddy = "muddy" in defects
    is_watery = "watery" in defects or bal.body <= -1
    is_strong = "too_strong" in defects or bal.body >= 1

    grind = recipe.grinder.size if recipe.grinder.enabled and recipe.grinder.size else None
    rpm = recipe.grinder.rpm if recipe.grinder.enabled and recipe.grinder.rpm else None
    last_pour_idx = len(recipe.pours) - 1
    last_pour = recipe.pours[last_pour_idx]
    last_temp = last_pour.temperature
    first_temp = recipe.pours[0].temperature

    # Case 1: Mixed sour + bitter/astringent OR explicit channeling -> uneven extraction!
    if (is_under and is_over) or is_channeling:
        primary: RefinementChange | None = None
        alts: list[RefinementChange] = []
        if grind is not None and grind < spec.GRIND_MAX:
            new_grind = min(spec.GRIND_MAX, grind + 2)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=t("refine.mixed.grind_delta", eff_lang, delta=new_grind - grind),
                reason=t("refine.mixed.grind_reason", eff_lang),
            )
        elif last_pour.pattern != "center":
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].pattern",
                current=last_pour.pattern,
                proposed="center",
                delta_desc=t("refine.mixed.pattern_delta", eff_lang),
                reason=t("refine.mixed.pattern_reason", eff_lang),
            )
        elif isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current=last_temp,
                proposed=last_temp - 2,
                delta_desc=t("refine.mixed.temp_delta", eff_lang),
                reason=t("refine.mixed.temp_reason", eff_lang),
            )
        elif last_temp == "BP":
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current="BP",
                proposed=93,
                delta_desc="BP -> 93 °C",
                reason=t("refine.mixed.temp_reason", eff_lang),
            )
        elif recipe.ratio > spec.RATIO_MIN:
            new_ratio = max(spec.RATIO_MIN, round(recipe.ratio - 1.0, 1))
            primary = RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=t("refine.over.ratio_delta", eff_lang, old=recipe.ratio, new=new_ratio),
                reason=t("refine.mixed.grind_reason", eff_lang),
            )

        if primary is None:
            return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=False)

        if (
            primary.parameter != f"pours[{last_pour_idx}].temperature"
            and isinstance(last_temp, int)
            and last_temp > spec.TEMP_MIN_C + 2
        ):
            alts.append(
                RefinementChange(
                    parameter=f"pours[{last_pour_idx}].temperature",
                    current=last_temp,
                    proposed=last_temp - 2,
                    delta_desc=t("refine.mixed.temp_delta", eff_lang),
                    reason=t("refine.mixed.temp_reason", eff_lang),
                )
            )
        if primary.parameter != f"pours[{last_pour_idx}].pattern" and last_pour.pattern != "center":
            alts.append(
                RefinementChange(
                    parameter=f"pours[{last_pour_idx}].pattern",
                    current=last_pour.pattern,
                    proposed="center",
                    delta_desc=t("refine.mixed.pattern_delta", eff_lang),
                    reason=t("refine.mixed.pattern_reason", eff_lang),
                )
            )
        diag_key = (
            "refine.channeling.diagnosis"
            if is_channeling and not (is_under and is_over)
            else "refine.mixed.diagnosis"
        )
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t(diag_key, eff_lang),
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=_keep_without(
                ["dose_g", "ratio", "bloom_volume_and_pause"], primary.parameter
            ),
            caution=t("refine.mixed.caution", eff_lang),
        )

    # Case 2: Clear over-extraction / bitterness / astringency
    if is_over:
        alts = []
        primary = None
        if grind is not None and grind < spec.GRIND_MAX:
            new_grind = min(spec.GRIND_MAX, grind + 3)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=t("refine.over.grind_delta", eff_lang, delta=new_grind - grind),
                reason=t("refine.over.grind_reason", eff_lang),
            )
            if isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
                alts.append(
                    RefinementChange(
                        parameter=f"pours[{last_pour_idx}].temperature",
                        current=last_temp,
                        proposed=last_temp - 2,
                        delta_desc=t("refine.over.temp_delta", eff_lang),
                        reason=t("refine.over.temp_reason", eff_lang),
                    )
                )
            elif last_temp == "BP":
                alts.append(
                    RefinementChange(
                        parameter=f"pours[{last_pour_idx}].temperature",
                        current="BP",
                        proposed=93,
                        delta_desc="BP -> 93 °C",
                        reason=t("refine.over.temp_reason", eff_lang),
                    )
                )
        elif isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current=last_temp,
                proposed=last_temp - 2,
                delta_desc=t("refine.over.temp_delta", eff_lang),
                reason=t("refine.over.temp_no_grind_reason", eff_lang),
            )
        elif last_temp == "BP":
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current="BP",
                proposed=93,
                delta_desc="BP -> 93 °C",
                reason=t("refine.over.temp_no_grind_reason", eff_lang),
            )
        elif recipe.ratio > spec.RATIO_MIN:
            new_ratio = max(spec.RATIO_MIN, round(recipe.ratio - 1.0, 1))
            primary = RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=t("refine.over.ratio_delta", eff_lang, old=recipe.ratio, new=new_ratio),
                reason=t("refine.over.ratio_reason", eff_lang),
            )
        elif last_pour.pattern != "center":
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].pattern",
                current=last_pour.pattern,
                proposed="center",
                delta_desc=t("refine.mixed.pattern_delta", eff_lang),
                reason=t("refine.mixed.pattern_reason", eff_lang),
            )

        if primary is None:
            return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=False)

        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t("refine.over.diagnosis", eff_lang),
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=_keep_without(["dose_g", "ratio", "pour_count"], primary.parameter),
        )

    # Case 3: Clear under-extraction / sharp acidity / hollow sweetness
    if is_under or "hollow" in defects or bal.sweetness <= -1:
        alts = []
        primary = None
        if grind is not None and grind > spec.GRIND_MIN:
            new_grind = max(spec.GRIND_MIN, grind - 3)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=t("refine.under.grind_delta", eff_lang, delta=grind - new_grind),
                reason=t("refine.under.grind_reason", eff_lang),
            )
            if isinstance(first_temp, int) and first_temp <= spec.TEMP_MAX_C - 2:
                alts.append(
                    RefinementChange(
                        parameter="pours[0..1].temperature",
                        current=first_temp,
                        proposed=first_temp + 2,
                        delta_desc=t("refine.under.temp_delta", eff_lang),
                        reason=t("refine.under.temp_reason", eff_lang),
                    )
                )
        elif first_temp == "RT":
            primary = RefinementChange(
                parameter="pours[0].temperature",
                current="RT",
                proposed=90,
                delta_desc="RT -> 90 °C",
                reason=t("refine.temp_rt_reason", eff_lang),
            )
        elif isinstance(first_temp, int) and first_temp < spec.TEMP_MAX_C:
            new_temp = min(spec.TEMP_MAX_C, first_temp + 2)
            delta_c = new_temp - first_temp
            primary = RefinementChange(
                parameter="pours[0].temperature",
                current=first_temp,
                proposed=new_temp,
                delta_desc=f"+{delta_c} °C ({first_temp} -> {new_temp} °C)",
                reason=t("refine.under.temp_no_grind_reason", eff_lang),
            )
        elif recipe.ratio < spec.RATIO_MAX:
            new_ratio = min(spec.RATIO_MAX, round(recipe.ratio + 1.0, 1))
            primary = RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=t(
                    "refine.strong.ratio_delta", eff_lang, old=recipe.ratio, new=new_ratio
                ),
                reason=t("refine.temp_already_max_reason", eff_lang),
            )

        if primary is None:
            return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=False)

        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t("refine.under.diagnosis", eff_lang),
            confidence="high",
            primary_change=primary,
            alternative_changes=alts,
            keep_unchanged=_keep_without(["dose_g", "ratio", "rpm"], primary.parameter),
        )

    # Case 4: Muddy clarity -> RPM up, calmer late pour, or slight coarsening (never zero-delta)
    if is_muddy:
        primary = None
        if rpm is not None and rpm <= spec.RPM_MAX - spec.RPM_STEP:
            primary = RefinementChange(
                parameter="grinder.rpm",
                current=rpm,
                proposed=rpm + spec.RPM_STEP,
                delta_desc=t("refine.muddy.rpm_delta", eff_lang, delta=spec.RPM_STEP),
                reason=t("refine.muddy.rpm_reason", eff_lang),
            )
        elif last_pour.pattern != "center":
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].pattern",
                current=last_pour.pattern,
                proposed="center",
                delta_desc=t("refine.muddy.pattern_delta", eff_lang),
                reason=t("refine.muddy.pattern_reason", eff_lang),
            )
        elif grind is not None and grind < spec.GRIND_MAX:
            new_grind = min(spec.GRIND_MAX, grind + 2)
            primary = RefinementChange(
                parameter="grinder.size",
                current=grind,
                proposed=new_grind,
                delta_desc=t("refine.mixed.grind_delta", eff_lang, delta=new_grind - grind),
                reason=t("refine.muddy.pattern_reason", eff_lang),
            )
        elif isinstance(last_temp, int) and last_temp > spec.TEMP_MIN_C + 2:
            primary = RefinementChange(
                parameter=f"pours[{last_pour_idx}].temperature",
                current=last_temp,
                proposed=last_temp - 2,
                delta_desc=t("refine.mixed.temp_delta", eff_lang),
                reason=t("refine.muddy.pattern_reason", eff_lang),
            )

        if primary is None:
            return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=False)

        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t("refine.muddy.diagnosis", eff_lang),
            confidence="medium",
            primary_change=primary,
            keep_unchanged=_keep_without(["dose_g", "ratio", "grinder.size"], primary.parameter),
        )

    # Case 5: Watery / light body vs too strong (guard ratio bounds against zero-delta)
    if is_watery and recipe.ratio > spec.RATIO_MIN:
        new_ratio = max(spec.RATIO_MIN, round(recipe.ratio - 1.0, 1))
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t("refine.watery.diagnosis", eff_lang),
            confidence="medium",
            primary_change=RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=t(
                    "refine.watery.ratio_delta", eff_lang, old=recipe.ratio, new=new_ratio
                ),
                reason=t("refine.watery.ratio_reason", eff_lang),
            ),
            keep_unchanged=["grinder.size", "temperatures"],
        )

    if is_strong and recipe.ratio < spec.RATIO_MAX:
        new_ratio = min(spec.RATIO_MAX, round(recipe.ratio + 1.0, 1))
        return RefinementSuggestion(
            brew_id=brew_id,
            base_recipe_id=recipe.id,
            diagnosis=t("refine.strong.diagnosis", eff_lang),
            confidence="medium",
            primary_change=RefinementChange(
                parameter="ratio",
                current=recipe.ratio,
                proposed=new_ratio,
                delta_desc=t(
                    "refine.strong.ratio_delta", eff_lang, old=recipe.ratio, new=new_ratio
                ),
                reason=t("refine.strong.ratio_reason", eff_lang),
            ),
            keep_unchanged=["grinder.size", "temperatures"],
        )

    # Default: Already balanced
    return _baseline_suggestion(brew_id, recipe, eff_lang, high_score=False)
