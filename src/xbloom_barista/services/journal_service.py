"""Bean catalog, LLM-first barista context assembly, and tasting feedback logging."""

from __future__ import annotations

import contextlib
import json
import re
from datetime import UTC, date, datetime
from typing import Any

from ..config import AppConfig
from ..domain.models import Bean, BrewRecord, Recipe, TastingFeedback
from ..i18n import Language, resolve_lang
from ..knowledge_base.loader import KnowledgeBase, format_recipe_compact_params
from ..storage.journal import JournalStore, generate_ulid

# Only canonical English schema aliases (zero Chinese coffee-word dictionaries)
_BEAN_FIELD_ALIASES: dict[str, str] = {
    "variety": "varietal",
    "cultivar": "varietal",
    "flavor_notes": "tasting_notes",
    "flavors": "tasting_notes",
    "flavor": "tasting_notes",
    "country": "origin",
}

_ALLOWED_BEAN_FIELDS: frozenset[str] = frozenset(Bean.model_fields.keys())


def normalize_bean_input(raw_bean: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Map common English schema aliases (e.g. variety -> varietal) and warn on unknown keys.

    Canonical fields always take precedence over aliases regardless of key order.
    """
    data: dict[str, Any] = {}
    warnings: list[dict[str, Any]] = []
    ignored: list[str] = []
    alias_entries: list[tuple[str, str, Any]] = []

    for raw_k, val in raw_bean.items():
        key = str(raw_k).strip()
        if key == "fork":
            continue
        if key in _ALLOWED_BEAN_FIELDS:
            data[key] = val
            continue
        mapped = _BEAN_FIELD_ALIASES.get(key.lower())
        if mapped is not None and mapped in _ALLOWED_BEAN_FIELDS:
            alias_entries.append((key, mapped, val))
        else:
            ignored.append(key)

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

    Matches existing beans by normalized ``(name, roaster[, roast_date])`` unless ``id`` is
    explicitly supplied or ``fork: true`` is set to force a separate bean record.
    """
    force_fork = bool(raw_bean.get("fork") is True)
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

    if not explicit_id and not force_fork:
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
    """Assemble LLM-first barista context: unbiased full method menu + parameter-rich memory.

    Keeps the final CLI JSON envelope strictly <= 10,240 UTF-8 bytes in default compact mode
    by trimming long quotes and older history first (and ``recent_brews`` last) while ALWAYS
    preserving ``ready``, ``bean``, ``baseline``, and the full unbiased ``menu``.
    """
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

    # 1. Current batch cups + reliable hot/iced baselines + streak
    cups: list[dict[str, Any]] = []
    baseline_block: dict[str, Any] | None = None
    baseline_iced_block: dict[str, Any] | None = None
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

        base_drip = eff_dripper if eff_dripper != "all" else config.default_dripper
        hot_rec, hot_skipped = _select_reliable_baseline(
            store,
            bean.id,
            dripper=base_drip,
            grinder_enabled=grinder_enabled,
            is_iced=False,
            include_simulated=False,
        )
        iced_rec, iced_skipped = _select_reliable_baseline(
            store,
            bean.id,
            dripper=base_drip,
            grinder_enabled=grinder_enabled,
            is_iced=True,
            include_simulated=False,
        )

        def _fmt_baseline(rec: BrewRecord, skipped: list[str]) -> dict[str, Any]:
            snap = Recipe.model_validate(rec.recipe_snapshot)
            blk: dict[str, Any] = {
                "brew": rec.id,
                "p": format_recipe_compact_params(
                    snap, include_dripper=(snap.dripper != "omni"), lang=eff_lang
                ),
                "from": "same_batch",
            }
            if skipped:
                blk["skipped"] = skipped[:3]
            return blk

        primary_rec: BrewRecord | None = None
        if hot_rec is not None:
            baseline_block = _fmt_baseline(hot_rec, hot_skipped)
            primary_rec = hot_rec
            if iced_rec is not None:
                baseline_iced_block = _fmt_baseline(iced_rec, iced_skipped)
        elif iced_rec is not None:
            baseline_block = _fmt_baseline(iced_rec, iced_skipped)
            primary_rec = iced_rec

        if primary_rec is not None:
            base_snap = Recipe.model_validate(primary_rec.recipe_snapshot)
            target_root = (
                (primary_rec.decision.root if primary_rec.decision else None)
                or base_snap.parent_id
                or primary_rec.recipe_id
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

        # 2. Other roast batches sharing normalized (name, roaster)
        sibling_beans = store.list_same_name_beans(
            name=bean.name,
            roaster=bean.roaster,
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
                    "producer": bean.producer,
                    "varietal": bean.varietal,
                    "process": bean.process,
                    "altitude_m": bean.altitude_m,
                    "roast_level": bean.roast_level,
                    "roast_date": bean.roast_date.isoformat() if bean.roast_date else None,
                    "days_off_roast": days_off,
                    "tasting_notes": bean.tasting_notes,
                    "notes": bean.notes,
                    "confidence": bean.confidence or None,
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
    if baseline_iced_block is not None:
        result["baseline_iced"] = baseline_iced_block
    if ctx_warnings:
        result["input_warnings"] = ctx_warnings

    # Enforce <= 10,240 byte UTF-8 cap on the ACTUAL pretty-printed CLI JSON envelope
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
            b_obj = result.get("bean")
            if isinstance(b_obj, dict):
                for fld, cap in (
                    ("name", 80),
                    ("roaster", 48),
                    ("origin", 48),
                    ("region", 48),
                    ("process", 48),
                    ("notes", 80),
                ):
                    if isinstance(b_obj.get(fld), str) and len(b_obj[fld]) > cap:
                        b_obj[fld] = b_obj[fld][: cap - 3] + "..."
                        truncated = True
                if isinstance(b_obj.get("tasting_notes"), list) and len(b_obj["tasting_notes"]) > 6:
                    b_obj["tasting_notes"] = b_obj["tasting_notes"][:6]
                    truncated = True
            for lst in (result["taste_notes"], result["cups"], result["other_batches"]):
                for item in lst:
                    for fld in ("said", "why", "bean"):
                        if isinstance(item.get(fld), str) and len(item[fld]) > 60:
                            item[fld] = item[fld][:57] + "..."
                            truncated = True
            while _envelope_bytes() > budget and result["taste_notes"]:
                result["taste_notes"].pop()
                truncated = True
            while _envelope_bytes() > budget and result["other_batches"]:
                result["other_batches"].pop()
                truncated = True
            while _envelope_bytes() > budget and len(result["cups"]) > 1:
                result["cups"].pop()
                truncated = True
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
