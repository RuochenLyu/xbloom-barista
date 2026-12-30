"""Bean catalog, agent context assembly, tasting log, and deterministic refinement engine."""

from __future__ import annotations

import contextlib
import re
from datetime import UTC, date, datetime
from typing import Any, Literal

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
from ..validation.validator import normalize_recipe, validate_recipe
from . import recipe_service

TasteGoal = Literal["balanced", "sweet", "bright", "body"]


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


_BEAN_FIELD_ALIASES: dict[str, str] = {
    "variety": "varietal",
    "cultivar": "varietal",
    "品种": "varietal",
    "flavor_notes": "tasting_notes",
    "flavors": "tasting_notes",
    "flavor": "tasting_notes",
    "风味": "tasting_notes",
    "country": "origin",
    "产地": "origin",
    "处理法": "process",
    "烘焙商": "roaster",
    "烘焙日期": "roast_date",
    "生产日期": "roast_date",
    "烘焙度": "roast_level",
}

_ALLOWED_BEAN_FIELDS: frozenset[str] = frozenset(Bean.model_fields.keys())


def normalize_bean_input(raw_bean: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Map common LLM bean aliases (e.g. variety -> varietal) and warn on conflicts / unknown keys.

    Canonical fields always take precedence over aliases regardless of key order.
    """
    data: dict[str, Any] = {}
    warnings: list[dict[str, Any]] = []
    ignored: list[str] = []
    alias_entries: list[tuple[str, str, Any]] = []

    # Pass 1: collect canonical fields first so aliases can never overwrite them
    for raw_k, val in raw_bean.items():
        key = str(raw_k).strip()
        if key in _ALLOWED_BEAN_FIELDS:
            data[key] = val
            continue
        mapped = _BEAN_FIELD_ALIASES.get(key.lower(), _BEAN_FIELD_ALIASES.get(key))
        if mapped is not None and mapped in _ALLOWED_BEAN_FIELDS:
            alias_entries.append((key, mapped, val))
        else:
            ignored.append(key)

    # Pass 2: apply aliases only when canonical field is missing/None; warn on conflicting values
    for alias_key, canonical_key, val in alias_entries:
        existing = data.get(canonical_key)
        if existing is None or existing == "" or existing == []:
            data[canonical_key] = val
        elif val not in (None, "", []) and val != existing:
            warnings.append(
                {
                    "code": "W_BEAN_ALIAS_CONFLICT",
                    "message": (
                        f"Both '{canonical_key}' and alias '{alias_key}' were provided; "
                        f"kept canonical '{canonical_key}'."
                    ),
                }
            )

    # Split slash/comma-separated tasting_notes string if an agent passed raw bag text
    if isinstance(data.get("tasting_notes"), str):
        raw_notes = data["tasting_notes"]
        data["tasting_notes"] = [
            tok.strip() for tok in re.split(r"[/,，、;；]+", raw_notes) if tok.strip()
        ]

    if ignored:
        warnings.append(
            {
                "code": "W_BEAN_UNKNOWN_FIELDS_IGNORED",
                "message": f"Ignored unrecognized bean field(s): {', '.join(sorted(ignored))}",
            }
        )
    return data, warnings


def add_bean(
    config: AppConfig,
    raw_bean: dict[str, Any],
    *,
    warnings_out: list[dict[str, Any]] | None = None,
) -> Bean:
    """Create or deduplicate-merge a Bean in XBAR_HOME.

    Maps common aliases (``variety`` -> ``varietal``) and warns instead of failing on harmless
    extra fields. When no explicit ``id`` is provided, matches existing beans by normalized
    ``(name, roaster, roast_date)`` so repeated photo scans reuse the same ``bean_id``.
    """
    data, norm_warnings = normalize_bean_input(raw_bean)
    if warnings_out is not None:
        warnings_out.extend(norm_warnings)
    explicit_id = bool(data.get("id"))
    if not explicit_id:
        data["id"] = generate_ulid("bean")
    if not data.get("created_at"):
        data["created_at"] = datetime.now(UTC).isoformat()
    candidate = Bean.model_validate(data)
    store = JournalStore(config)

    if not explicit_id:
        existing = store.find_matching_bean(
            name=candidate.name,
            roaster=candidate.roaster,
            roast_date=candidate.roast_date,
            process=candidate.process,
            warnings_out=warnings_out,
        )
        if existing is not None:
            merged = existing.model_dump()
            for fld in (
                "roaster",
                "origin",
                "region",
                "producer",
                "varietal",
                "process",
                "altitude_m",
                "roast_date",
                "notes",
            ):
                if getattr(candidate, fld) and not getattr(existing, fld):
                    merged[fld] = getattr(candidate, fld)
            if candidate.roast_level != "unknown" and existing.roast_level == "unknown":
                merged["roast_level"] = candidate.roast_level
            if candidate.tasting_notes and not existing.tasting_notes:
                merged["tasting_notes"] = list(candidate.tasting_notes)
            if candidate.confidence:
                merged["confidence"] = {**existing.confidence, **candidate.confidence}
            bean = Bean.model_validate(merged)
            store.save_bean(bean)
            return bean

    store.save_bean(candidate)
    return candidate


def _describe_match_reasons(reasons: list[str], eff_lang: Language) -> str:
    roast_zh = {
        "ultra_light": "极浅烘",
        "light": "浅烘",
        "light_medium": "中浅烘",
        "medium": "中烘",
        "medium_dark": "中深烘",
        "dark": "深烘",
    }
    proc_zh = {
        "washed": "水洗",
        "natural": "日晒",
        "honey": "蜜处理",
        "anaerobic": "厌氧/发酵",
        "infused": "窨制/增香",
        "wet_hulled": "湿刨",
        "decaf": "低因",
    }
    labels: list[str] = []
    for r in reasons:
        if r.startswith(("roast:", "roast_adjacent:")):
            val = r.split(":", 1)[1]
            labels.append(roast_zh.get(val, val) if eff_lang == "zh" else f"{val} roast")
        elif r.startswith("process:"):
            val = r.split(":", 1)[1].split(",")[0]
            labels.append(proc_zh.get(val, val) if eff_lang == "zh" else val)
        elif r.startswith("origin:"):
            labels.append("产区" if eff_lang == "zh" else "origin")
        elif r.startswith("varietal:"):
            labels.append("品种" if eff_lang == "zh" else "varietal")
    # Deduplicate preserving order
    uniq = list(dict.fromkeys(labels))
    if not uniq:
        return "按默认均衡方案匹配" if eff_lang == "zh" else "Matched default balanced baseline"
    if eff_lang == "zh":
        return f"按{'、'.join(uniq)}自动匹配"
    return f"Matched by {', '.join(uniq)}"


def _build_ready_plan(
    config: AppConfig,
    store: JournalStore,
    kb: KnowledgeBase,
    *,
    bean: Bean | None,
    recommended_recipes: list[dict[str, Any]],
    recommended_archetypes: list[dict[str, Any]],
    goal: TasteGoal | None,
    dose_g: int | None,
    iced: bool,
    eff_lang: Language,
    include_recipe_blob: bool = True,
) -> dict[str, Any] | None:
    """Build, tune, normalize, validate, and save a ready-to-brew recipe plan."""
    pool = recommended_recipes or recommended_archetypes
    if not pool:
        return None
    top = pool[0]
    base_item = kb.get_recipe(top["id"])
    base = base_item.recipe

    drip_spec = spec.DRIPPERS[base.dripper]
    default_dose = 15 if drip_spec.dose_min_g <= 15 <= drip_spec.dose_max_g else base.dose_g
    target_dose = dose_g if dose_g is not None else default_dose
    if not (drip_spec.dose_min_g <= target_dose <= drip_spec.dose_max_g):
        raise XBarError(
            ErrorCode.E_DRIPPER_DOSE_LIMIT,
            f"Requested dose {target_dose}g is outside {base.dripper} dripper range "
            f"[{drip_spec.dose_min_g}, {drip_spec.dose_max_g}]g.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )

    target_ratio = base.ratio
    grind_delta = 0
    reason_parts: list[str] = []
    tag_set = {tk.lower() for tk in base.tags}

    if iced:
        reason_parts.append(
            f"选用冰手冲方案（需提前在壶底放入 {base.ice_g or 100}g 冰块）"
            if eff_lang == "zh"
            else f"Selected flash-iced baseline (prepare {base.ice_g or 100}g ice in server)"
        )
    elif goal == "sweet":
        if "sweet" not in tag_set and "甜" not in base.name and target_ratio >= 15.0:
            target_ratio = round(max(14.0, target_ratio - 1.0), 1)
            reason_parts.append(
                f"为增强甜感将粉水比收紧至 1:{target_ratio:g}"
                if eff_lang == "zh"
                else f"Tightened ratio to 1:{target_ratio:g} for fuller sweetness"
            )
        else:
            reason_parts.append(
                "匹配甜感优先基准方案" if eff_lang == "zh" else "Matched sweetness-focused baseline"
            )
    elif goal == "bright":
        if target_ratio < 16.5:
            target_ratio = round(min(17.0, target_ratio + 1.0), 1)
            reason_parts.append(
                f"为突出明亮通透感将粉水比拉开至 1:{target_ratio:g}"
                if eff_lang == "zh"
                else f"Opened ratio to 1:{target_ratio:g} for brighter clarity"
            )
        elif (
            base.grinder.enabled
            and base.grinder.size is not None
            and "bright" not in tag_set
            and "clarity" not in tag_set
            and base.grinder.size <= spec.GRIND_MAX - 2
        ):
            grind_delta = 2
            reason_parts.append(
                f"已是 1:{target_ratio:g}，调粗 2 格提升清澈度"
                if eff_lang == "zh"
                else f"Already at 1:{target_ratio:g}; coarsened grind +2 clicks for clarity"
            )
        else:
            reason_parts.append(
                "匹配高香清澈基准方案" if eff_lang == "zh" else "Matched bright-clarity baseline"
            )
    elif goal == "body":
        if target_ratio > 15.0:
            target_ratio = 15.0
            reason_parts.append(
                "为增强醇厚度将粉水比收紧至 1:15"
                if eff_lang == "zh"
                else "Tightened ratio to 1:15 for fuller body"
            )
        else:
            reason_parts.append(
                "匹配醇厚低酸基准方案" if eff_lang == "zh" else "Matched full-body baseline"
            )
    else:
        reason_parts.append(_describe_match_reasons(list(top.get("reasons") or []), eff_lang))

    if target_dose != base.dose_g:
        reason_parts.append(
            f"已按 {target_dose}g 粉量等比换算各段水量"
            if eff_lang == "zh"
            else f"Scaled pour volumes proportionally to {target_dose}g dose"
        )

    # Deterministic plan ID so repeated context calls for the same bean+goal keep identical hash
    bean_slug = bean.id[-8:].lower() if bean else "any"
    goal_slug = "iced" if iced else (goal or "std")
    ratio_slug = str(target_ratio).replace(".", "_")
    plan_id = f"plan-{bean_slug}-{base.id[:32]}-{goal_slug}-{target_dose}g-r{ratio_slug}"
    plan_id = re.sub(r"[^A-Za-z0-9._-]+", "-", plan_id).strip("-")[:128]

    if target_dose != base.dose_g or abs(target_ratio - base.ratio) >= 0.05:
        tuned, _ = recipe_service.scale_recipe(
            base,
            dose_g=target_dose,
            ratio=target_ratio,
            water_source=config.water_source,
            new_id=plan_id,
        )
    else:
        tuned = base.model_copy(
            update={"id": plan_id, "parent_id": base.id},
            deep=True,
        )

    data = tuned.model_dump()
    if bean is not None:
        data["bean_id"] = bean.id
    if grind_delta and data["grinder"]["enabled"] and data["grinder"]["size"] is not None:
        data["grinder"]["size"] = min(spec.GRIND_MAX, int(data["grinder"]["size"]) + grind_delta)
    # Prevent stale ratio text in method_name if ratio was tuned away from base ratio
    if abs(target_ratio - base.ratio) >= 0.05:
        if data.get("method_name") and re.search(r"1:\d", data["method_name"]):
            data["method_name"] = (
                re.sub(r"1:\d+(?:\.\d+)?\s*", "", data["method_name"]).strip() or None
            )
        en_loc = (data.get("i18n") or {}).get("en")
        if (
            isinstance(en_loc, dict)
            and en_loc.get("method_name")
            and re.search(r"1:\d", en_loc["method_name"])
        ):
            en_loc["method_name"] = (
                re.sub(r"1:\d+(?:\.\d+)?\s*", "", en_loc["method_name"]).strip() or None
            )

    candidate = Recipe.model_validate(data)
    normalized, _ = normalize_recipe(candidate, water_source=config.water_source)
    report = validate_recipe(normalized, water_source=config.water_source)
    if not report.ok:
        return None

    import yaml

    plans_dir = config.home_dir / ".plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    recipe_path = plans_dir / f"{normalized.id}.yaml"
    recipe_path.write_text(
        yaml.safe_dump(normalized.model_dump(mode="json"), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    plan_dict: dict[str, Any] = {
        "recipe_path": str(recipe_path),
        "recipe_id": normalized.id,
        "base_recipe_id": base.id,
        "name": normalized.localized_name(eff_lang),
        "method_name": normalized.localized_method_name(eff_lang),
        "dripper": normalized.dripper,
        "dose_g": normalized.dose_g,
        "ratio": normalized.ratio,
        "total_water_ml": normalized.total_pour_water_ml,
        "ice_g": normalized.ice_g,
        "grind_size": normalized.grinder.size if normalized.grinder.enabled else None,
        "rpm": normalized.grinder.rpm if normalized.grinder.enabled else None,
        "estimated_duration_s": normalized.estimated_pour_time_s,
        "estimated_total_s": normalized.estimated_brew_time_s,
        "pours": [p.model_dump(mode="json") for p in normalized.pours],
        "adjustment_reason": ("；" if eff_lang == "zh" else "; ").join(reason_parts),
    }
    if include_recipe_blob:
        plan_dict["recipe"] = normalized.model_dump(mode="json")
    return plan_dict


def build_agent_context(
    config: AppConfig,
    *,
    bean_id: str | None = None,
    raw_bean: dict[str, Any] | None = None,
    goal: TasteGoal | None = None,
    dose_g: int | None = None,
    iced: bool = False,
    include_simulated: bool = False,
    verbose: bool = True,
    lang: Language | None = None,
) -> dict[str, Any]:
    """Assemble everything an AI barista needs in one structured call (bean upsert + ready plan)."""
    from .brew_service import reconcile_stale_brew_record

    eff_lang = resolve_lang(lang, config.language)
    store = JournalStore(config)
    kb = KnowledgeBase()
    ctx_warnings: list[dict[str, Any]] = []

    bean: Bean | None = None
    bean_brews: list[BrewRecord] = []
    if raw_bean is not None:
        bean = add_bean(config, raw_bean, warnings_out=ctx_warnings)
        bean_id = bean.id
    elif bean_id is not None:
        bean = store.get_bean(bean_id)

    if bean is not None:
        bean_brews = store.list_brews(
            bean_id=bean.id, include_simulated=include_simulated, limit=10
        )

    days_off = bean.days_off_roast(date.today()) if bean else None

    recent_brews = store.list_brews(include_simulated=include_simulated, limit=50)
    similar_brews: list[dict[str, Any]] = []
    same_name_prev_brews: list[dict[str, Any]] = []
    if bean is not None:
        beans_by_id = {b.id: b for b in store.list_beans()}
        bean_norm_name = " ".join(bean.name.strip().lower().split())
        bean_norm_roaster = " ".join(bean.roaster.strip().lower().split()) if bean.roaster else None
        for brew in recent_brews:
            if brew.bean_id == bean.id or brew.bean_id not in beans_by_id:
                continue
            other = beans_by_id[brew.bean_id]
            # Carry forward prior-batch history when the user buys a new roast batch of the same bean
            other_norm_name = " ".join(other.name.strip().lower().split())
            other_norm_roaster = (
                " ".join(other.roaster.strip().lower().split()) if other.roaster else None
            )
            if other_norm_name == bean_norm_name and (
                not bean_norm_roaster
                or not other_norm_roaster
                or other_norm_roaster == bean_norm_roaster
            ):
                same_name_prev_brews.append(
                    {
                        "brew_id": brew.id,
                        "bean_id": other.id,
                        "batch_roast_date": (
                            other.roast_date.isoformat() if other.roast_date else None
                        ),
                        "created_at": brew.created_at.isoformat(),
                        "days_off_roast": brew.days_off_roast,
                        "recipe_id": brew.recipe_id,
                        "status": brew.execution.status,
                        "tasting": brew.tasting.model_dump(mode="json") if brew.tasting else None,
                    }
                )
            # Strictly require a recorded high rating (>= 4/5); never treat untasted brews as high-rated
            if brew.tasting is None or (brew.tasting.overall or 0) < 4:
                continue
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
        goal=goal,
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
        goal=goal,
        iced=iced,
        lang=eff_lang,
        limit=5,
    )

    active_brew = store.find_active_or_uncertain_brew(
        within_s=900.0,
        simulated=None if include_simulated else (config.default_transport != "ble"),
    )
    if active_brew is not None:
        active_brew = reconcile_stale_brew_record(config, store, active_brew)
    last_brew = recent_brews[0] if recent_brews else None
    if last_brew is not None and last_brew.execution.status in ("brewing", "paused", "unknown"):
        last_brew = reconcile_stale_brew_record(config, store, last_brew)
    plan = _build_ready_plan(
        config,
        store,
        kb,
        bean=bean,
        recommended_recipes=curated_recipes,
        recommended_archetypes=archetypes,
        goal=goal,
        dose_g=dose_g,
        iced=iced,
        eff_lang=eff_lang,
        include_recipe_blob=verbose,
    )
    alternatives = [
        {
            "id": item["id"],
            "name": item["name"],
            "method_name": item.get("method_name"),
            "ratio": item["ratio"],
            "pour_count": item["pour_count"],
            "grind_size": item["grind_size"],
        }
        for item in curated_recipes[1:3]
    ]

    result: dict[str, Any] = {
        "language": eff_lang,
        "ready": {
            "allow_remote_start": config.allow_remote_start,
            "auto_switch_pro": config.auto_switch_pro,
            "post_brew_mode": config.post_brew_mode,
            "default_transport": config.default_transport,
            "active_brew": (
                {
                    "brew_id": active_brew.id,
                    "status": active_brew.execution.status,
                    "watch_end_reason": active_brew.execution.watch_end_reason,
                    "bean_id": active_brew.bean_id,
                    "created_at": active_brew.created_at.isoformat(),
                }
                if active_brew
                else None
            ),
            "last_brew": (
                {
                    "brew_id": last_brew.id,
                    "status": last_brew.execution.status,
                    "watch_end_reason": last_brew.execution.watch_end_reason,
                    "bean_id": last_brew.bean_id,
                    "recipe_id": last_brew.recipe_id,
                    "created_at": last_brew.created_at.isoformat(),
                }
                if last_brew
                else None
            ),
        },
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
        "plan": plan,
        "alternatives": alternatives,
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
    }
    if same_name_prev_brews:
        result["previous_batch_brews"] = same_name_prev_brews[:5]
    if ctx_warnings:
        result["input_warnings"] = ctx_warnings
    if verbose:
        result["recommended_archetypes"] = archetypes
        result["recommended_recipes"] = curated_recipes
        result["device_constraints"] = {
            "default_dripper": config.default_dripper,
            "water_source": config.water_source,
            "max_water_ml": spec.effective_water_limit_ml(config.water_source),
            "grind_range": [spec.GRIND_MIN, spec.GRIND_MAX],
            "rpm_range": [spec.RPM_MIN, spec.RPM_MAX, spec.RPM_STEP],
            "temp_domain": "RT | 40..95 | BP (96 and 97 invalid)",
            "flow_range_ml_s": [spec.FLOW_MIN_ML_S, spec.FLOW_MAX_ML_S],
            "pause_range_s": [spec.PAUSE_MIN_S, spec.PAUSE_MAX_S],
            "commit_gate": "trunc(f32(ratio_byte/10) * dose_g) == sum(pours)",
        }
    return result


def _relative_age_label(dt: datetime, *, now: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    delta_s = max(0.0, (now - dt).total_seconds())
    if delta_s < 3600:
        return f"{max(1, round(delta_s / 60))}m"
    if delta_s < 86400:
        return f"{round(delta_s / 3600)}h"
    return f"{round(delta_s / 86400)}d"


def _format_cup_history_item(
    brew: BrewRecord,
    *,
    now: datetime,
    lang: Language = "zh",
    batch_roast_date: str | None = None,
) -> dict[str, Any]:
    from ..knowledge_base.loader import format_recipe_compact_params

    params_s = None
    try:
        snap = Recipe.model_validate(brew.recipe_snapshot)
        params_s = format_recipe_compact_params(
            snap, include_dripper=(snap.dripper != "omni"), lang=lang
        )
    except Exception:
        params_s = None

    t_pair: str | None = None
    if (
        brew.summary is not None
        and brew.summary.curve_complete
        and brew.summary.actual_duration_s is not None
        and brew.summary.estimated_duration_s is not None
    ):
        t_pair = f"{round(brew.summary.actual_duration_s)}/{brew.summary.estimated_duration_s}"

    item: dict[str, Any] = {
        "brew": brew.id,
        "when": _relative_age_label(brew.created_at, now=now),
        "days_off_roast": brew.days_off_roast,
        "status": brew.execution.status,
        "sim": True if brew.execution.simulated else None,
        "base": (
            brew.decision.base
            if (brew.decision and brew.decision.base)
            else (
                brew.recipe_snapshot.get("parent_id")
                if isinstance(brew.recipe_snapshot, dict)
                else None
            )
        ),
        "intent": brew.decision.intent if brew.decision else None,
        "p": params_s,
        "diff": brew.decision.diff if brew.decision else None,
        "why": brew.decision.why if brew.decision else None,
        "t": t_pair,
        "said": (
            (brew.tasting.raw_feedback or "").strip() or None if brew.tasting is not None else None
        ),
        "overall": brew.tasting.overall if brew.tasting is not None else None,
    }
    if brew.tasting and brew.tasting.defects:
        item["defects"] = list(brew.tasting.defects)
    if batch_roast_date is not None:
        item["roast_date"] = batch_roast_date
    return {k: v for k, v in item.items() if v is not None}


def build_menu_context(
    config: AppConfig,
    *,
    bean_id: str | None = None,
    raw_bean: dict[str, Any] | None = None,
    dripper: str | None = None,
    grinder_enabled: bool = True,
    include_simulated: bool = False,
    verbose: bool = False,
    lang: Language | None = None,
) -> dict[str, Any]:
    """Build v3 LLM-first barista context: parameter-rich memory + baseline + unbiased method menu.

    Keeps the default serialized JSON compact (<=10 KB UTF-8 unless `verbose=True` or `dripper='all'`)
    by trimming long quotes and older history first while ALWAYS preserving `ready`, `bean`,
    `baseline`, and the full `menu`.
    """
    import json

    from ..knowledge_base.loader import format_recipe_compact_params
    from .brew_service import reconcile_stale_brew_record
    from .decision_service import _select_reliable_baseline

    eff_lang = resolve_lang(lang, config.language)
    eff_dripper = (dripper or config.default_dripper or "omni").strip().lower()
    store = JournalStore(config)
    kb = KnowledgeBase()
    ctx_warnings: list[dict[str, Any]] = []
    now = datetime.now(UTC)

    bean: Bean | None = None
    if raw_bean is not None:
        bean = add_bean(config, raw_bean, warnings_out=ctx_warnings)
        bean_id = bean.id
    elif bean_id is not None:
        bean = store.get_bean(bean_id)

    days_off = bean.days_off_roast(date.today()) if bean else None

    active_brew = store.find_active_or_uncertain_brew(
        within_s=900.0,
        simulated=None if include_simulated else (config.default_transport != "ble"),
    )
    if active_brew is not None:
        active_brew = reconcile_stale_brew_record(config, store, active_brew)

    # 1. Current batch cups + reliable baseline + streak
    cups: list[dict[str, Any]] = []
    baseline_block: dict[str, Any] | None = None
    other_batches: list[dict[str, Any]] = []
    streak = 0
    same_family_bean_ids: set[str] = set()

    if bean is not None:
        same_family_bean_ids.add(bean.id)
        batch_brews = store.list_brews(
            bean_id=bean.id, include_simulated=include_simulated, limit=12
        )
        real_batch_brews = [b for b in batch_brews if not b.execution.simulated]
        max_cups = 6 if verbose else 3
        cups = [_format_cup_history_item(b, now=now, lang=eff_lang) for b in batch_brews[:max_cups]]

        # Baseline and streak ALWAYS come from real completed brews (never polluted by simulated runs)
        base_drip = eff_dripper if eff_dripper != "all" else config.default_dripper
        base_rec, skipped = _select_reliable_baseline(
            store,
            bean.id,
            dripper=base_drip,
            grinder_enabled=grinder_enabled,
            is_iced=False,
            include_simulated=False,
        )
        if base_rec is None:
            base_rec, skipped_iced = _select_reliable_baseline(
                store,
                bean.id,
                dripper=base_drip,
                grinder_enabled=grinder_enabled,
                is_iced=True,
                include_simulated=False,
            )
            if base_rec is not None:
                skipped = skipped_iced

        if base_rec is not None:
            base_snap = Recipe.model_validate(base_rec.recipe_snapshot)
            baseline_block = {
                "brew": base_rec.id,
                "p": format_recipe_compact_params(
                    base_snap, include_dripper=(base_snap.dripper != "omni"), lang=eff_lang
                ),
                "from": "same_batch",
            }
            if skipped:
                baseline_block["skipped"] = skipped[:3]
            target_root = (
                (base_rec.decision.root if base_rec.decision else None)
                or base_snap.parent_id
                or base_rec.recipe_id
            )
            for b in real_batch_brews:
                if b.execution.status != "completed":
                    continue
                if b.tasting and (b.tasting.defects or (b.tasting.overall or 5) <= 2):
                    break
                b_root = (
                    (b.decision.root if b.decision else None)
                    or (
                        b.recipe_snapshot.get("parent_id")
                        if isinstance(b.recipe_snapshot, dict)
                        else None
                    )
                    or b.recipe_id
                )
                if b_root == target_root:
                    streak += 1
                else:
                    break

        # 2. Other roast batches of the exact same bean & compatible process (direct bean_id index)
        sibling_beans = store.list_same_name_beans(
            name=bean.name,
            roaster=bean.roaster,
            process=bean.process,
            exclude_bean_id=bean.id,
        )
        sibling_by_id = {b.id: b for b in sibling_beans}
        same_family_bean_ids.update(sibling_by_id.keys())
        if sibling_beans:
            sib_brews = store.list_brews_for_bean_ids(
                list(sibling_by_id.keys()),
                include_simulated=False,
                limit=6 if verbose else 3,
            )
            max_other = 3 if verbose else 1
            for sb in sib_brews:
                if sb.execution.status != "completed":
                    continue
                sbean = sibling_by_id.get(sb.bean_id or "")
                other_batches.append(
                    _format_cup_history_item(
                        sb,
                        now=now,
                        lang=eff_lang,
                        batch_roast_date=(
                            sbean.roast_date.isoformat() if (sbean and sbean.roast_date) else None
                        ),
                    )
                )
                if len(other_batches) >= max_other:
                    break

    # 3. Cross-bean tasting quotes (ALL real completed feedback including unrated & negative)
    all_beans_by_id = {b.id: b for b in store.list_beans()}
    fb_brews = store.list_brews_with_feedback(
        exclude_bean_ids=same_family_bean_ids,
        include_simulated=False,
        limit=16,
    )
    taste_notes: list[dict[str, Any]] = []
    per_bean_fb_count: dict[str, int] = {}
    max_notes = 8 if verbose else 3
    for fb in fb_brews:
        if fb.execution.status != "completed":
            continue
        key_b = fb.bean_id or fb.recipe_id
        if per_bean_fb_count.get(key_b, 0) >= 2:
            continue
        per_bean_fb_count[key_b] = per_bean_fb_count.get(key_b, 0) + 1
        ob = all_beans_by_id.get(fb.bean_id or "")
        bean_desc = (
            " · ".join(
                p
                for p in (
                    ob.name,
                    ob.origin,
                    ob.process,
                    ob.roast_level if ob.roast_level != "unknown" else None,
                )
                if p
            )
            if ob is not None
            else fb.recipe_id
        )
        p_compact = None
        with contextlib.suppress(Exception):
            p_compact = format_recipe_compact_params(
                Recipe.model_validate(fb.recipe_snapshot), lang=eff_lang
            )
        note_item: dict[str, Any] = {
            "brew": fb.id,
            "bean": bean_desc,
            "when": _relative_age_label(fb.created_at, now=now),
            "p": p_compact,
            "said": (fb.tasting.raw_feedback or "").strip() if fb.tasting else None,
            "overall": fb.tasting.overall if fb.tasting else None,
        }
        if fb.tasting and fb.tasting.defects:
            note_item["defects"] = list(fb.tasting.defects)
        taste_notes.append({k: v for k, v in note_item.items() if v is not None})
        if len(taste_notes) >= max_notes:
            break

    # 4. Recent brews (lookup table so casual tasting remarks bind to the exact brew_id)
    recent_real_raw = store.list_brews(include_simulated=include_simulated, limit=4)
    recent_real_brews = [
        {
            k: v
            for k, v in {
                "brew": b.id,
                "bean": (
                    all_beans_by_id[b.bean_id].name
                    if (b.bean_id and b.bean_id in all_beans_by_id)
                    else b.recipe_id
                ),
                "when": _relative_age_label(b.created_at, now=now),
                "status": b.execution.status,
                "sim": True if b.execution.simulated else None,
            }.items()
            if v is not None
        }
        for b in recent_real_raw
    ]

    menu = kb.build_menu(
        dripper=eff_dripper,
        grinder_enabled=grinder_enabled,
        water_source=config.water_source,
        lang=eff_lang,
    )

    result: dict[str, Any] = {
        "language": eff_lang,
        "ready": {
            "allow_remote_start": config.allow_remote_start,
            "auto_switch_pro": config.auto_switch_pro,
            "post_brew_mode": config.post_brew_mode,
            "default_transport": config.default_transport,
            "active_brew": (
                {
                    "brew_id": active_brew.id,
                    "status": active_brew.execution.status,
                    "watch_end_reason": active_brew.execution.watch_end_reason,
                    "bean_id": active_brew.bean_id,
                    "created_at": active_brew.created_at.isoformat(),
                }
                if active_brew
                else None
            ),
        },
        "user_preferences": {
            "default_dripper": config.default_dripper,
            "water_source": config.water_source,
            "preferred_ratio": config.preferred_ratio,
            "preferred_pours": config.preferred_pours,
        },
        "bean": (
            {
                k: v
                for k, v in {
                    "id": bean.id,
                    "name": bean.name,
                    "roaster": bean.roaster,
                    "origin": bean.origin,
                    "region": bean.region,
                    "varietal": bean.varietal,
                    "process": bean.process,
                    "roast_level": bean.roast_level,
                    "roast_date": bean.roast_date.isoformat() if bean.roast_date else None,
                    "days_off_roast": days_off,
                    "tasting_notes": bean.tasting_notes,
                }.items()
                if v is not None and v != []
            }
            if bean
            else None
        ),
        "cups": cups,
        "baseline": baseline_block,
        "other_batches": other_batches,
        "taste_notes": taste_notes,
        "recent_brews": recent_real_brews,
        "streak": streak,
        "menu": menu,
    }
    if ctx_warnings:
        result["input_warnings"] = ctx_warnings

    # Enforce <= 10,240 byte UTF-8 cap on the ACTUAL pretty-printed CLI JSON envelope
    # (preserves ready, bean, baseline, and full menu; trims quotes/older history first and recent_brews LAST)
    if not verbose and eff_dripper != "all":
        budget = 10240

        def _envelope_bytes() -> int:
            env_sim = {
                "schema_version": "1.0",
                "ok": True,
                "command": "context",
                "request_id": "req_00000000",
                "data": result,
                "warnings": ctx_warnings,
                "errors": [],
            }
            return len(json.dumps(env_sim, ensure_ascii=False, indent=2).encode("utf-8"))

        if _envelope_bytes() > budget:
            truncated = False
            # 1. Trim overly verbose bean display metadata if extremely long
            b_obj = result.get("bean")
            if isinstance(b_obj, dict):
                for fld, cap in (
                    ("name", 80),
                    ("roaster", 48),
                    ("origin", 48),
                    ("region", 48),
                    ("process", 48),
                ):
                    if isinstance(b_obj.get(fld), str) and len(b_obj[fld]) > cap:
                        b_obj[fld] = b_obj[fld][: cap - 3] + "..."
                        truncated = True
                if isinstance(b_obj.get("tasting_notes"), list) and len(b_obj["tasting_notes"]) > 6:
                    b_obj["tasting_notes"] = b_obj["tasting_notes"][:6]
                    truncated = True
            # 2. Truncate long quotes & rationales
            for lst in (result["taste_notes"], result["cups"], result["other_batches"]):
                for item in lst:
                    for fld in ("said", "why", "bean"):
                        if isinstance(item.get(fld), str) and len(item[fld]) > 60:
                            item[fld] = item[fld][:57] + "..."
                            truncated = True
            # 3. Drop cross-bean notes, then other_batches, then oldest cups (keep >= 1)
            while _envelope_bytes() > budget and result["taste_notes"]:
                result["taste_notes"].pop()
                truncated = True
            while _envelope_bytes() > budget and result["other_batches"]:
                result["other_batches"].pop()
                truncated = True
            while _envelope_bytes() > budget and len(result["cups"]) > 1:
                result["cups"].pop()
                truncated = True
            # 4. Drop recent_brews LAST (keeps brew_id feedback lookup table intact as long as possible)
            while _envelope_bytes() > budget and result["recent_brews"]:
                result["recent_brews"].pop()
                truncated = True
            while _envelope_bytes() > budget and result["cups"]:
                result["cups"].pop()
                truncated = True
            if truncated:
                result["truncated"] = True

    return result


def record_tasting_feedback(
    config: AppConfig,
    brew_id: str,
    raw_feedback: dict[str, Any],
    *,
    explicit_balance_keys: set[str] | None = None,
    explicit_defects: bool | None = None,
) -> BrewRecord:
    tasting = TastingFeedback.model_validate(raw_feedback)
    if explicit_balance_keys is None and isinstance(raw_feedback.get("balance"), dict):
        explicit_balance_keys = set(raw_feedback["balance"].keys())
    if explicit_defects is None and "defects" in raw_feedback:
        explicit_defects = bool(raw_feedback["defects"]) or (
            raw_feedback.get("overall") is not None
        )
    return JournalStore(config).record_tasting(
        brew_id,
        tasting,
        explicit_balance_keys=explicit_balance_keys,
        explicit_defects=explicit_defects,
    )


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
