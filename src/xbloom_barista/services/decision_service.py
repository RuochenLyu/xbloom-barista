"""Unified LLM barista decision resolver, soft guardrails, and frozen preview plans.

Separates coffee reasoning (LLM chooses method + targeted overrides or custom pours) from
deterministic hardware guarantees (scaling, ±2 mL surgical float32 gate alignment, L1–L4
compilation, explore structural-diff check, soft outlier confirmation, and immutable plans).
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import yaml

from ..config import AppConfig, WaterSource
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import (
    BrewDecisionRecord,
    BrewRecord,
    GrinderConfig,
    PourStep,
    Recipe,
    RecipeProvenance,
)
from ..i18n import Language, resolve_lang
from ..knowledge_base.loader import KnowledgeBase, format_recipe_compact_params
from ..storage.journal import JournalStore, generate_ulid
from ..validation.validator import (
    allocate_pour_volumes,
    compile_recipe,
    physical_recipe_hash,
    solve_commit_gate_alignment,
)

DecisionIntent = Literal["new", "repeat", "adjust", "explore"]

_ALLOWED_REQUEST_KEYS: frozenset[str] = frozenset(
    {
        "bean",
        "base",
        "set",
        "recipe",
        "intent",
        "why",
        "confirm_outliers",
        "card_copy",
    }
)
_ALLOWED_SET_KEYS: frozenset[str] = frozenset(
    {"dose_g", "ratio", "grind", "rpm", "temp_shift", "at", "pours"}
)
_ALLOWED_AT_FIELDS: frozenset[str] = frozenset(
    {
        "volume_ml",
        "temperature",
        "flow_ml_s",
        "pattern",
        "pause_s",
        "agitate_before",
        "agitate_after",
    }
)
_VALID_INTENTS: frozenset[str] = frozenset({"new", "repeat", "adjust", "explore"})
_VALID_OUTLIER_CODES: frozenset[str] = frozenset(
    {"grind", "ratio", "temp", "structure", "chunk", "dose"}
)
PLAN_TTL_HOURS = 24


@dataclass
class ResolvedPlan:
    plan_id: str
    recipe: Recipe
    bean_id: str | None
    base_ref: str | None
    root_id: str | None
    root_grind_size: int | None
    intent: DecisionIntent
    why: str | None
    diff: str | None
    adjustments: list[str]
    outliers: list[dict[str, Any]]
    confirm_outliers: list[str]
    physical_hash: str
    wire_plan_hash: str
    estimated_pour_s: int
    estimated_total_s: int
    ice_g: int | None
    ice_ready: bool
    card_copy: str | None
    compact_params: str
    warnings: list[dict[str, str]] = field(default_factory=list)

    def to_decision_record(self) -> BrewDecisionRecord:
        return BrewDecisionRecord(
            base=self.base_ref,
            root=self.root_id,
            root_grind_size=self.root_grind_size,
            intent=self.intent,
            why=self.why,
            confirm_outliers=list(self.confirm_outliers),
            diff=self.diff,
            physical_hash=self.physical_hash,
        )

    def to_public_dict(self, *, lang: Language = "zh") -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "bean_id": self.bean_id,
            "base": self.base_ref,
            "root": self.root_id,
            "intent": self.intent,
            "why": self.why,
            "method_name": self.recipe.localized_method_name(lang)
            or self.recipe.localized_name(lang),
            "p": self.compact_params,
            "diff": self.diff,
            "adjustments": list(self.adjustments),
            "outliers": list(self.outliers),
            "physical_hash": self.physical_hash,
            "wire_plan_hash": self.wire_plan_hash,
            "estimated_pour_s": self.estimated_pour_s,
            "estimated_total_s": self.estimated_total_s,
            "ice_g": self.ice_g,
        }


def _reject_bool(val: Any, field_name: str) -> None:
    if isinstance(val, bool):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}' must not be a boolean.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )


def _parse_strict_int(
    val: Any,
    field_name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    _reject_bool(val, field_name)
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Field '{field_name}' must be an exact integer, got {val!r}.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path=field_name,
            )
        out = int(val)
    elif isinstance(val, int):
        out = val
    else:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}' must be an integer, got {val!r}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    if min_val is not None and out < min_val:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}'={out} is below minimum {min_val}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    if max_val is not None and out > max_val:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}'={out} exceeds maximum {max_val}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    return out


def _parse_strict_ratio(val: Any, field_name: str) -> float:
    _reject_bool(val, field_name)
    if not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}' must be a finite number in 0.1 steps (e.g. 16.0), got {val!r}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    fval = float(val)
    tenths = round(fval * 10)
    if abs(fval * 10 - tenths) > 1e-6:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}'={val} must use 0.1 steps (e.g. {round(fval, 1):.1f}).",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    r = round(tenths / 10.0, 1)
    if not (spec.RATIO_MIN <= r <= spec.RATIO_MAX):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Field '{field_name}'={r} out of xBloom Studio range [{spec.RATIO_MIN}, {spec.RATIO_MAX}].",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=field_name,
        )
    return r


def _is_meaningfully_different_structure(prev: Recipe, final: Recipe) -> bool:
    """Return True iff ``final`` represents a genuine method/structure change vs ``prev``.

    Pure grind/RPM changes, proportional dose/ratio scaling (same pour distribution),
    or trivial ±1–2 °C / ±1–9 s tweaks are ``adjust``, NOT ``explore``.
    """
    if prev.dripper != final.dripper:
        return True
    if bool(prev.grinder.enabled) != bool(final.grinder.enabled):
        return True
    if len(prev.pours) != len(final.pours):
        return True
    if tuple(p.pattern for p in prev.pours) != tuple(p.pattern for p in final.pours):
        return True
    if tuple((p.agitate_before, p.agitate_after) for p in prev.pours) != tuple(
        (p.agitate_before, p.agitate_after) for p in final.pours
    ):
        return True

    # Compare pour split using the exact same proportional allocator so dose/ratio scaling matches
    final_vols = [p.volume_ml for p in final.pours]
    final_total = max(1, sum(final_vols))
    scaled_prev = allocate_pour_volumes([p.volume_ml for p in prev.pours], final_total)
    max_share_diff = max(
        abs(a - b) / final_total for a, b in zip(scaled_prev, final_vols, strict=True)
    )
    if max_share_diff >= 0.05:
        return True

    for bp, fp in zip(prev.pours, final.pours, strict=True):
        if type(bp.temperature) is not type(fp.temperature):
            return True
        if isinstance(bp.temperature, str):
            if bp.temperature != fp.temperature:
                return True
        elif abs(int(bp.temperature) - int(fp.temperature)) >= 3:
            return True
        if abs(int(bp.pause_s) - int(fp.pause_s)) >= 10:
            return True
    return False


def describe_recipe_diff(base: Recipe | None, final: Recipe) -> str | None:
    """Compact human-readable delta between base and final recipe."""
    if base is None:
        return "custom"
    parts: list[str] = []
    if final.dose_g != base.dose_g:
        parts.append(f"dose {base.dose_g}→{final.dose_g}g")
    if abs(final.ratio - base.ratio) >= 0.05:
        parts.append(f"ratio 1:{base.ratio:g}→1:{final.ratio:g}")
    if (final.ice_g or 0) != (base.ice_g or 0):
        parts.append(f"ice {base.ice_g or 0}→{final.ice_g or 0}g")
    if final.grinder.enabled != base.grinder.enabled:
        parts.append("grinder on" if final.grinder.enabled else "grinder off")
    elif final.grinder.enabled:
        if final.grinder.size != base.grinder.size:
            parts.append(f"grind {base.grinder.size}→{final.grinder.size}")
        if final.grinder.rpm != base.grinder.rpm:
            parts.append(f"rpm {base.grinder.rpm}→{final.grinder.rpm}")
    if len(final.pours) != len(base.pours):
        parts.append(f"pours {len(base.pours)}→{len(final.pours)}")
    else:
        for i, (bp, fp) in enumerate(zip(base.pours, final.pours, strict=True), start=1):
            p_changes: list[str] = []
            if fp.volume_ml != bp.volume_ml:
                p_changes.append(f"{bp.volume_ml}→{fp.volume_ml}mL")
            if fp.temperature != bp.temperature:
                p_changes.append(f"{bp.temperature}→{fp.temperature}°C")
            if fp.pause_s != bp.pause_s:
                p_changes.append(f"pause {bp.pause_s}→{fp.pause_s}s")
            if fp.pattern != bp.pattern:
                p_changes.append(f"{bp.pattern}→{fp.pattern}")
            if abs(fp.flow_ml_s - bp.flow_ml_s) >= 0.05:
                p_changes.append(f"{bp.flow_ml_s:g}→{fp.flow_ml_s:g}mL/s")
            if fp.agitate_before != bp.agitate_before or fp.agitate_after != bp.agitate_after:
                p_changes.append("agitate")
            if p_changes:
                parts.append(f"P{i}({', '.join(p_changes)})")
    return ", ".join(parts) if parts else None


def _resolve_base_source(
    store: JournalStore,
    kb: KnowledgeBase,
    base_ref: str,
) -> tuple[Recipe, str, str | None, int | None, bool, str | None]:
    """Resolve ``base_ref`` -> (recipe, canonical_ref, root_id, root_grind, is_curated, source_bean_id)."""
    ref = base_ref.strip()
    if not ref:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "`base` must be a non-empty recipe ID or brew ID.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="base",
        )
    if ref == "last":
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "Dynamic `base: last` is disabled to prevent concurrent drift; pass the explicit `context.baseline.brew` ID instead.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="base",
            hint="Call `xbar context --menu` and pass `baseline.brew` (or a menu recipe ID) as `base`.",
        )

    source_hint: str | None = None
    lookup_id = ref
    for prefix in ("kb:", "personal:", "brew:"):
        if ref.startswith(prefix):
            source_hint = prefix[:-1]
            lookup_id = ref[len(prefix) :].strip()
            break

    if not lookup_id:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Empty ID after prefix in base '{base_ref}'.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="base",
        )

    def _from_brew(bid: str) -> tuple[Recipe, str, str | None, int | None, bool, str | None]:
        rec = store.get_brew(bid)
        snap = Recipe.model_validate(rec.recipe_snapshot)
        root_id = rec.decision.root if (rec.decision and rec.decision.root) else snap.parent_id
        root_grind = rec.decision.root_grind_size if rec.decision else None
        if root_grind is None and root_id:
            with contextlib.suppress(XBarError):
                root_r = kb.get_recipe(root_id).recipe
                root_grind = root_r.grinder.size if root_r.grinder.enabled else None
        return snap, rec.id, root_id, root_grind, False, rec.bean_id

    if source_hint == "brew":
        return _from_brew(lookup_id)
    if source_hint == "kb":
        item = kb.get_recipe(lookup_id)
        r = item.recipe
        return r, r.id, r.id, (r.grinder.size if r.grinder.enabled else None), True, None
    if source_hint == "personal":
        r = store.get_recipe(lookup_id)
        root_id = r.parent_id or r.id
        root_grind = r.grinder.size if r.grinder.enabled else None
        if r.parent_id:
            with contextlib.suppress(XBarError):
                rr = kb.get_recipe(r.parent_id).recipe
                root_grind = rr.grinder.size if rr.grinder.enabled else None
        return r, f"personal:{r.id}", root_id, root_grind, False, r.bean_id

    # Auto-resolve without prefix
    if lookup_id.startswith("brew_"):
        return _from_brew(lookup_id)

    kb_hit: Recipe | None = None
    personal_hit: Recipe | None = None
    with contextlib.suppress(XBarError):
        kb_hit = kb.get_recipe(lookup_id).recipe
    with contextlib.suppress(XBarError):
        personal_hit = store.get_recipe(lookup_id)

    if kb_hit is not None and personal_hit is not None:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Ambiguous base ID '{lookup_id}' exists in both curated KB and personal recipes.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="base",
            hint=f"Disambiguate using `kb:{lookup_id}` or `personal:{lookup_id}`.",
        )
    if kb_hit is not None:
        return (
            kb_hit,
            kb_hit.id,
            kb_hit.id,
            (kb_hit.grinder.size if kb_hit.grinder.enabled else None),
            True,
            None,
        )
    if personal_hit is not None:
        root_id = personal_hit.parent_id or personal_hit.id
        root_grind = personal_hit.grinder.size if personal_hit.grinder.enabled else None
        if personal_hit.parent_id:
            with contextlib.suppress(XBarError):
                rr = kb.get_recipe(personal_hit.parent_id).recipe
                root_grind = rr.grinder.size if rr.grinder.enabled else None
        return (
            personal_hit,
            f"personal:{personal_hit.id}",
            root_id,
            root_grind,
            False,
            personal_hit.bean_id,
        )

    # Last fallback: check brews in case a custom brew_id doesn't start with brew_
    with contextlib.suppress(XBarError):
        return _from_brew(lookup_id)

    raise XBarError(
        ErrorCode.E_NOT_FOUND,
        f"Base recipe or brew '{base_ref}' not found in KB, personal recipes, or brew journal.",
        exit_code=ExitCode.VALIDATION_ERROR,
        path="base",
        hint="Pick a recipe ID from `xbar context --menu` or a brew ID from `cups`/`baseline`.",
    )


def _detect_soft_outliers(
    final: Recipe,
    *,
    base: Recipe | None,
    is_curated_base: bool,
    curated_root: Recipe | None = None,
    root_grind_size: int | None,
) -> list[dict[str, Any]]:
    """Detect extreme-but-legally-encodable parameters on modified/custom fields (pre-BLE guardrail)."""
    outliers: list[dict[str, Any]] = []
    check_all = (base is None) or (not is_curated_base and curated_root is None)
    ref = base if is_curated_base else curated_root
    is_iced = bool(final.ice_g and final.ice_g > 0)

    def _changed(val_final: Any, val_ref: Any) -> bool:
        return True if (check_all or ref is None) else (val_final != val_ref)

    # 1. dose: Omni < 10g
    if (
        final.dripper == "omni"
        and final.dose_g < 10
        and _changed(final.dose_g, ref.dose_g if ref else None)
    ):
        outliers.append(
            {
                "code": "dose",
                "field": "dose_g",
                "value": final.dose_g,
                "bound": "Omni recommended >= 10g (hardware min 5g)",
            }
        )

    # 2. grind: out of usual band OR jumped >6 from base OR >10 from root
    if final.grinder.enabled and final.grinder.size is not None:
        g = int(final.grinder.size)
        base_g = base.grinder.size if (base and base.grinder.enabled) else None
        ref_g = ref.grinder.size if (ref and ref.grinder.enabled) else None
        if _changed(g, ref_g) or (base_g is not None and g != int(base_g)):
            lo, hi = (40, 64) if is_iced else (44, 72)
            reasons: list[str] = []
            if g < lo or g > hi:
                reasons.append(f"outside typical [{lo}, {hi}]")
            if base_g is not None and abs(g - int(base_g)) > 6:
                reasons.append(f"shifted {g - int(base_g):+d} clicks from base ({base_g})")
            if root_grind_size is not None and abs(g - int(root_grind_size)) > 10:
                reasons.append(
                    f"shifted {g - int(root_grind_size):+d} clicks from root ({root_grind_size})"
                )
            if reasons:
                outliers.append(
                    {
                        "code": "grind",
                        "field": "grinder.size",
                        "value": g,
                        "bound": "; ".join(reasons),
                    }
                )

    # 3. ratio: out of usual hot/iced band
    ref_ratio = ref.ratio if ref else None
    if check_all or ref_ratio is None or abs(final.ratio - ref_ratio) >= 0.05:
        r_lo, r_hi = (8.0, 13.0) if is_iced else (12.0, 18.5)
        if final.ratio < r_lo or final.ratio > r_hi:
            outliers.append(
                {
                    "code": "ratio",
                    "field": "ratio",
                    "value": final.ratio,
                    "bound": f"outside typical [1:{r_lo:g}, 1:{r_hi:g}]",
                }
            )

    # 4. temp: pour 1 < 60°C, pour 2+ < 78°C, or newly introduced RT/BP
    temp_issues: list[str] = []
    for idx, p in enumerate(final.pours):
        ref_t = ref.pours[idx].temperature if (ref and idx < len(ref.pours)) else None
        if not _changed(p.temperature, ref_t):
            continue
        if isinstance(p.temperature, str):
            temp_issues.append(f"P{idx + 1}={p.temperature}")
        elif idx == 0 and p.temperature < 60:
            temp_issues.append(f"P1={p.temperature}°C (<60°C)")
        elif idx > 0 and p.temperature < 78:
            temp_issues.append(f"P{idx + 1}={p.temperature}°C (<78°C)")
    if temp_issues:
        outliers.append(
            {
                "code": "temp",
                "field": "pours[].temperature",
                "value": temp_issues,
                "bound": "P1 >= 60°C, P2+ >= 78°C, no unconfirmed RT/BP",
            }
        )

    # 5. structure: pour count outside 2..6 or bloom outside 1.5..4.5x dose
    struct_issues: list[str] = []
    if _changed(len(final.pours), len(ref.pours) if ref else None) and not (
        2 <= len(final.pours) <= 6
    ):
        struct_issues.append(f"pour_count={len(final.pours)} (typical 2..6)")
    bloom_ml = final.pours[0].volume_ml
    ref_bloom = ref.pours[0].volume_ml if ref else None
    bloom_ratio = bloom_ml / max(1, final.dose_g)
    if (check_all or ref is None or bloom_ml != ref_bloom or final.dose_g != ref.dose_g) and not (
        1.5 <= bloom_ratio <= 4.5
    ):
        struct_issues.append(f"bloom={bloom_ml}mL ({bloom_ratio:.1f}x dose, typical 1.5x..4.5x)")
    if struct_issues:
        outliers.append(
            {
                "code": "structure",
                "field": "pours",
                "value": struct_issues,
                "bound": "2..6 pours and bloom 1.5x..4.5x dose",
            }
        )

    # 6. chunk: newly introduced >127 mL single pour (unverified on real firmware)
    new_chunks: list[str] = []
    for idx, p in enumerate(final.pours):
        ref_v = ref.pours[idx].volume_ml if (ref and idx < len(ref.pours)) else None
        if p.volume_ml > 127 and (check_all or ref is None or ref_v is None or ref_v <= 127):
            new_chunks.append(f"P{idx + 1}={p.volume_ml}mL")
    if new_chunks:
        outliers.append(
            {
                "code": "chunk",
                "field": "pours[].volume_ml",
                "value": new_chunks,
                "bound": "<= 127 mL per pour (>127 mL wire chunking unverified on hardware)",
            }
        )

    return outliers


def _select_reliable_baseline(
    store: JournalStore,
    bean_id: str,
    *,
    dripper: str,
    grinder_enabled: bool,
    is_iced: bool,
    include_simulated: bool = False,
) -> tuple[BrewRecord | None, list[dict[str, str]]]:
    """Find the most recent reliable completed cup for ``bean_id`` matching brew context."""
    brews = store.list_brews(bean_id=bean_id, include_simulated=include_simulated, limit=25)
    skipped: list[dict[str, str]] = []
    for b in brews:
        if b.execution.status != "completed":
            continue
        if b.execution.watch_end_reason == "host_restarted" and not (
            b.summary and b.summary.curve_complete
        ):
            skipped.append({"brew": b.id, "reason": "incomplete_telemetry"})
            continue
        if not b.execution.start_command_sent and b.execution.watch_end_reason is None:
            skipped.append({"brew": b.id, "reason": "arm_only"})
            continue
        try:
            snap = Recipe.model_validate(b.recipe_snapshot)
        except Exception:
            continue
        if snap.dripper != dripper or bool(snap.grinder.enabled) != grinder_enabled:
            continue
        if bool(snap.ice_g and snap.ice_g > 0) != is_iced:
            continue
        if b.tasting is not None:
            if b.tasting.overall is not None and b.tasting.overall <= 2:
                skipped.append({"brew": b.id, "reason": "low_rating"})
                continue
            if b.tasting.defects:
                skipped.append({"brew": b.id, "reason": f"defects:{','.join(b.tasting.defects)}"})
                continue
        if (
            b.decision is not None
            and b.decision.intent == "explore"
            and not (b.tasting and (b.tasting.overall or 0) >= 4)
        ):
            skipped.append({"brew": b.id, "reason": "explore_unrated"})
            continue
        return b, skipped
    return None, skipped


def resolve_request(
    config: AppConfig,
    raw: dict[str, Any],
    *,
    ice_ready_override: bool | None = None,
    card_copy_override: str | None = None,
    water_source: WaterSource | None = None,
    lang: Language | None = None,
) -> ResolvedPlan:
    """Resolve an LLM barista decision request into a verified, compiled ``ResolvedPlan``."""
    eff_lang = resolve_lang(lang, config.language)
    eff_water_source: WaterSource = water_source or config.water_source
    if not isinstance(raw, dict):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "Brew request payload must be a YAML/JSON mapping.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )

    unknown_top = sorted(set(raw.keys()) - _ALLOWED_REQUEST_KEYS)
    if unknown_top:
        hint = f"Allowed fields: {', '.join(sorted(_ALLOWED_REQUEST_KEYS))}."
        if "ice_ready" in unknown_top:
            hint = "Pass `--ice-ready` (or MCP `ice_ready=true`) on `brew start` instead of inside the request payload."
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Unknown field(s) in brew request: {', '.join(unknown_top)}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint=hint,
        )

    has_base = raw.get("base") is not None
    has_set = raw.get("set") is not None
    has_recipe = raw.get("recipe") is not None
    if has_recipe and (has_base or has_set):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "`recipe` (full custom) is mutually exclusive with `base` and `set`.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    if not has_recipe and not has_base:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "Provide either `base` (curated/personal/brew ID) or `recipe` (full custom recipe).",
            exit_code=ExitCode.VALIDATION_ERROR,
        )

    why_raw = raw.get("why")
    why: str | None = None
    if why_raw is not None:
        if not isinstance(why_raw, str):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`why` must be a string.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="why",
            )
        why = why_raw.strip() or None
        if why and len(why) > 160:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`why` must be <= 160 characters.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="why",
            )

    raw_intent = raw.get("intent")
    if raw_intent is not None and str(raw_intent) not in _VALID_INTENTS:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Invalid intent '{raw_intent}'. Allowed: new | repeat | adjust | explore.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="intent",
        )

    raw_confirm = raw.get("confirm_outliers") or []
    if not isinstance(raw_confirm, list) or not all(isinstance(x, str) for x in raw_confirm):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "`confirm_outliers` must be a list of outlier codes (e.g. ['temp', 'grind']).",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="confirm_outliers",
        )
    bad_codes = [c for c in raw_confirm if c not in _VALID_OUTLIER_CODES]
    if bad_codes:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Unknown outlier code(s) in `confirm_outliers`: {', '.join(bad_codes)}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="confirm_outliers",
        )
    confirm_outliers = list(dict.fromkeys(raw_confirm))

    # Ice readiness is NEVER read from the request payload; only top-level start confirmation counts.
    eff_ice_ready = bool(ice_ready_override is True)
    eff_card_copy = card_copy_override if card_copy_override is not None else raw.get("card_copy")
    if eff_card_copy is not None and not isinstance(eff_card_copy, str):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "`card_copy` must be a string.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="card_copy",
        )

    store = JournalStore(config)
    kb = KnowledgeBase()
    warnings: list[dict[str, str]] = []

    req_bean_id = raw.get("bean")
    if req_bean_id is not None:
        if not isinstance(req_bean_id, str) or not req_bean_id.strip():
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`bean` must be a valid bean ID string.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="bean",
            )
        req_bean_id = req_bean_id.strip()
        store.get_bean(req_bean_id)  # Validate exists

    base_recipe: Recipe | None = None
    base_ref: str | None = None
    root_id: str | None = None
    root_grind_size: int | None = None
    is_curated_base = False
    base_is_brew = False
    source_bean_id: str | None = None

    ratio_explicit = False
    pours_explicit = False
    locked_pour_indices: set[int] = set()

    if has_base:
        if not isinstance(raw["base"], str):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`base` must be a string ID.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="base",
            )
        (
            base_recipe,
            base_ref,
            root_id,
            root_grind_size,
            is_curated_base,
            source_bean_id,
        ) = _resolve_base_source(store, kb, raw["base"])
        base_is_brew = bool(base_ref and base_ref.startswith("brew_"))
        data = base_recipe.model_dump()

        overrides = raw.get("set") or {}
        if not isinstance(overrides, dict):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`set` must be a mapping.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="set",
            )
        unknown_set = sorted(set(overrides.keys()) - _ALLOWED_SET_KEYS)
        if unknown_set:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Unknown field(s) in `set`: {', '.join(unknown_set)}.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="set",
                hint=f"Allowed `set` fields: {', '.join(sorted(_ALLOWED_SET_KEYS))}.",
            )
        if "pours" in overrides and ("at" in overrides or "temp_shift" in overrides):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`set.pours` cannot be combined with `set.at` or `set.temp_shift`.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="set",
            )

        orig_dose = int(base_recipe.dose_g)
        target_dose = orig_dose
        target_ratio = float(base_recipe.ratio)

        # Guard against accidentally pouring 20g water onto a default 15g dose when picking a
        # non-15g curated menu recipe without explicitly confirming `set.dose_g`.
        if (
            is_curated_base
            and orig_dose != 15
            and "dose_g" not in overrides
            and "pours" not in overrides
        ):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                (
                    f"Curated base '{base_ref}' uses {orig_dose}g (not default 15g); "
                    f"explicitly pass `set.dose_g: 15` to scale or `set.dose_g: {orig_dose}` "
                    "to keep its native dose."
                ),
                exit_code=ExitCode.VALIDATION_ERROR,
                path="set.dose_g",
                hint=(
                    f"Add `set: {{dose_g: 15}}` for a standard 15g cup, "
                    f"or `set: {{dose_g: {orig_dose}}}` to brew the native {orig_dose}g recipe."
                ),
            )

        if "dose_g" in overrides:
            target_dose = _parse_strict_int(
                overrides["dose_g"], "set.dose_g", min_val=1, max_val=25
            )
            data["dose_g"] = target_dose

        if "ratio" in overrides:
            target_ratio = _parse_strict_ratio(overrides["ratio"], "set.ratio")
            data["ratio"] = target_ratio
            ratio_explicit = True

        if "grind" in overrides:
            g_val = _parse_strict_int(
                overrides["grind"], "set.grind", min_val=spec.GRIND_MIN, max_val=spec.GRIND_MAX
            )
            if not data["grinder"]["enabled"]:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "Cannot set `grind` on a no-grind recipe.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path="set.grind",
                )
            data["grinder"]["size"] = g_val

        if "rpm" in overrides:
            rpm_val = _parse_strict_int(
                overrides["rpm"], "set.rpm", min_val=spec.RPM_MIN, max_val=spec.RPM_MAX
            )
            if (rpm_val - spec.RPM_MIN) % spec.RPM_STEP != 0:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    f"`set.rpm`={rpm_val} must be 60..120 in steps of 10.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path="set.rpm",
                )
            if not data["grinder"]["enabled"]:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "Cannot set `rpm` on a no-grind recipe.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path="set.rpm",
                )
            data["grinder"]["rpm"] = rpm_val

        # Parse & strictly validate `set.at` before volume scaling so locked pours are respected
        parsed_at: dict[int, dict[str, Any]] = {}
        if "at" in overrides:
            raw_at = overrides["at"]
            if not isinstance(raw_at, dict):
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "`set.at` must be a mapping keyed by 1-based pour index.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path="set.at",
                )
            n_pours = len(data["pours"])
            for raw_k, patch in raw_at.items():
                _reject_bool(raw_k, f"set.at.{raw_k}")
                try:
                    if isinstance(raw_k, float) and not raw_k.is_integer():
                        raise ValueError("non-int")
                    p_num = int(raw_k)
                except (TypeError, ValueError) as exc:
                    raise XBarError(
                        ErrorCode.E_SCHEMA,
                        f"Invalid pour index '{raw_k}' in `set.at`; expected integer 1..{n_pours}.",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path="set.at",
                    ) from exc
                if not (1 <= p_num <= n_pours):
                    raise XBarError(
                        ErrorCode.E_SCHEMA,
                        f"Pour index {p_num} in `set.at` is out of range 1..{n_pours}.",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path=f"set.at.{p_num}",
                    )
                idx0 = p_num - 1
                if idx0 in parsed_at:
                    raise XBarError(
                        ErrorCode.E_DUPLICATE_KEY,
                        f"Duplicate pour index {p_num} in `set.at` (e.g. both int and string key).",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path=f"set.at.{p_num}",
                    )
                if not isinstance(patch, dict):
                    raise XBarError(
                        ErrorCode.E_SCHEMA,
                        f"`set.at.{p_num}` must be a mapping of pour fields.",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path=f"set.at.{p_num}",
                    )
                bad_pf = sorted(set(patch.keys()) - _ALLOWED_AT_FIELDS)
                if bad_pf:
                    raise XBarError(
                        ErrorCode.E_SCHEMA,
                        f"Unknown field(s) in `set.at.{p_num}`: {', '.join(bad_pf)}.",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path=f"set.at.{p_num}",
                    )
                norm_patch = dict(patch)
                if "volume_ml" in norm_patch:
                    norm_patch["volume_ml"] = _parse_strict_int(
                        norm_patch["volume_ml"],
                        f"set.at.{p_num}.volume_ml",
                        min_val=spec.POUR_VOLUME_MIN_ML,
                        max_val=spec.POUR_VOLUME_MAX_ML,
                    )
                    locked_pour_indices.add(idx0)
                if "pause_s" in norm_patch:
                    norm_patch["pause_s"] = _parse_strict_int(
                        norm_patch["pause_s"],
                        f"set.at.{p_num}.pause_s",
                        min_val=spec.PAUSE_MIN_S,
                        max_val=spec.PAUSE_MAX_S,
                    )
                parsed_at[idx0] = norm_patch

        # Apply dose/ratio proportional scaling (respecting `at`-locked pour volumes)
        dose_or_ratio_changed = (target_dose != orig_dose) or (
            abs(target_ratio - float(base_recipe.ratio)) >= 0.05
        )
        should_scale_volumes = dose_or_ratio_changed or (
            ratio_explicit and bool(locked_pour_indices)
        )
        if "pours" in overrides:
            if not isinstance(overrides["pours"], list) or not overrides["pours"]:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "`set.pours` must be a non-empty list of pour steps.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path="set.pours",
                )
            validated_pours: list[dict[str, Any]] = []
            for idx_p, raw_p in enumerate(overrides["pours"]):
                try:
                    validated_pours.append(PourStep.model_validate(raw_p).model_dump())
                except Exception as exc:
                    raise XBarError(
                        ErrorCode.E_SCHEMA,
                        f"Invalid pour at `set.pours[{idx_p}]`: {exc}",
                        exit_code=ExitCode.VALIDATION_ERROR,
                        path=f"set.pours[{idx_p}]",
                        hint="Each pour needs valid volume_ml (1..240), temperature (40..95/RT/BP), flow_ml_s (3.0..3.5), pattern, pause_s (0..59).",
                    ) from exc
            data["pours"] = validated_pours
            pours_explicit = True
            if not ratio_explicit:
                data["ratio"] = round(sum(p["volume_ml"] for p in data["pours"]) / target_dose, 1)
        else:
            if should_scale_volumes:
                target_water = round(target_dose * target_ratio)
                if target_water > spec.effective_water_limit_ml(eff_water_source):
                    raise XBarError(
                        ErrorCode.E_WATER_TANK_LIMIT,
                        f"Requested water {target_water} mL exceeds {eff_water_source} limit.",
                        exit_code=ExitCode.VALIDATION_ERROR,
                    )
                if locked_pour_indices:
                    locked_sum = sum(
                        int(parsed_at[idx0]["volume_ml"]) for idx0 in locked_pour_indices
                    )
                    unlocked = [
                        i for i in range(len(data["pours"])) if i not in locked_pour_indices
                    ]
                    if unlocked:
                        rem_water = target_water - locked_sum
                        if rem_water < len(unlocked) * spec.POUR_VOLUME_MIN_ML:
                            raise XBarError(
                                ErrorCode.E_RECIPE_INCONSISTENT,
                                f"Locked pour volumes ({locked_sum} mL) leave insufficient water ({rem_water} mL) for remaining pours to hit {target_water} mL.",
                                exit_code=ExitCode.VALIDATION_ERROR,
                            )
                        w_unlocked = [data["pours"][i]["volume_ml"] for i in unlocked]
                        alloc = allocate_pour_volumes(w_unlocked, rem_water)
                        for idx0, vol in zip(unlocked, alloc, strict=True):
                            data["pours"][idx0]["volume_ml"] = vol
                else:
                    orig_vols = [p["volume_ml"] for p in data["pours"]]
                    alloc = allocate_pour_volumes(orig_vols, target_water)
                    for idx0, vol in enumerate(alloc):
                        data["pours"][idx0]["volume_ml"] = vol

            # Apply `temp_shift` to numeric temps (never touches RT/BP)
            if "temp_shift" in overrides:
                t_shift = _parse_strict_int(
                    overrides["temp_shift"], "set.temp_shift", min_val=-55, max_val=55
                )
                for p in data["pours"]:
                    if isinstance(p["temperature"], int):
                        p["temperature"] = p["temperature"] + t_shift

            # Apply `set.at` per-pour overrides
            for idx0, patch in parsed_at.items():
                for k, v in patch.items():
                    if k in ("volume_ml", "pause_s", "flow_ml_s", "temperature"):
                        _reject_bool(v, f"set.at.{idx0 + 1}.{k}")
                    data["pours"][idx0][k] = v

            # If `at` modified volume_ml without explicit ratio, infer ratio from new sum
            if locked_pour_indices and not ratio_explicit and not dose_or_ratio_changed:
                pours_explicit = True
                new_sum = sum(int(p["volume_ml"]) for p in data["pours"])
                data["ratio"] = round(new_sum / target_dose, 1)

        # Scale server ice proportionally with final dose regardless of whether `set.pours` was passed
        if base_recipe.ice_g and target_dose != orig_dose:
            data["ice_g"] = max(10, round(base_recipe.ice_g * (target_dose / orig_dose)))

        # Prevent stale ratio text inside method_name if ratio or structure changed
        if abs(float(data["ratio"]) - float(base_recipe.ratio)) >= 0.05 or "pours" in overrides:
            if data.get("method_name") and re.search(r"1:\d", str(data["method_name"])):
                data["method_name"] = (
                    re.sub(r"1:\d+(?:\.\d+)?\s*", "", str(data["method_name"])).strip() or None
                )
            en_loc = (data.get("i18n") or {}).get("en")
            if (
                isinstance(en_loc, dict)
                and en_loc.get("method_name")
                and re.search(r"1:\d", str(en_loc["method_name"]))
            ):
                en_loc["method_name"] = (
                    re.sub(r"1:\d+(?:\.\d+)?\s*", "", str(en_loc["method_name"])).strip() or None
                )
            if "pours" in overrides:
                data["method_name"] = f"自定义 {len(data['pours'])} 段手冲"
                if isinstance(en_loc, dict):
                    en_loc["method_name"] = f"Custom {len(data['pours'])}-Pour"
    else:
        # Full custom recipe path (`recipe` block)
        raw_rec = raw["recipe"]
        if not isinstance(raw_rec, dict):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "`recipe` must be a mapping.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="recipe",
            )
        data = dict(raw_rec)
        data.setdefault("schema_version", 1)
        data.setdefault("device", "xbloom-studio")
        data.setdefault("dripper", config.default_dripper)
        data.setdefault("bypass_ml", 0)
        if "pours" not in data or not isinstance(data["pours"], list) or not data["pours"]:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "Custom `recipe` requires a non-empty `pours` list.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="recipe.pours",
            )
        if "dose_g" not in data:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "Custom `recipe` requires `dose_g`.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path="recipe.dose_g",
            )
        custom_dose = _parse_strict_int(data["dose_g"], "recipe.dose_g", min_val=1, max_val=25)
        data["dose_g"] = custom_dose
        validated_custom_pours: list[dict[str, Any]] = []
        for idx_p, raw_p in enumerate(data["pours"]):
            try:
                validated_custom_pours.append(PourStep.model_validate(raw_p).model_dump())
            except Exception as exc:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    f"Invalid pour at `recipe.pours[{idx_p}]`: {exc}",
                    exit_code=ExitCode.VALIDATION_ERROR,
                    path=f"recipe.pours[{idx_p}]",
                    hint="Each pour needs valid volume_ml (1..240), temperature (40..95/RT/BP), flow_ml_s (3.0..3.5), pattern, pause_s (0..59).",
                ) from exc
        data["pours"] = validated_custom_pours
        pours_explicit = True
        if "ratio" in data and data["ratio"] is not None:
            data["ratio"] = _parse_strict_ratio(data["ratio"], "recipe.ratio")
            ratio_explicit = True
        else:
            p_sum = sum(int(p["volume_ml"]) for p in validated_custom_pours)
            data["ratio"] = round(p_sum / custom_dose, 1)
        if "grinder" not in data or data["grinder"] is None:
            data["grinder"] = GrinderConfig(enabled=False, size=None, rpm=None).model_dump()
        data.setdefault("method_name", f"自定义 {len(data['pours'])} 段手冲")
        data.setdefault("name", data["method_name"])

    eff_bean_id = req_bean_id or source_bean_id
    # Program always owns id / parent_id / bean_id / provenance (full 80-bit random ULID)
    plan_id = generate_ulid("p")
    data["id"] = f"dec-{plan_id.lower()}"
    data["parent_id"] = base_recipe.id if base_recipe is not None else None
    data["bean_id"] = eff_bean_id
    data["provenance"] = RecipeProvenance(
        source="agent",
        author="ai-barista",
        method=root_id or data.get("method_name"),
        rationale=why,
        verified_on_hardware=False,
    ).model_dump()

    try:
        candidate = Recipe.model_validate(data)
    except Exception as exc:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Resolved recipe failed schema validation: {exc}",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Check dripper dose limits, grinder size (1..80)/rpm (60..120 step 10), and pour ranges.",
        ) from exc

    # Surgical float32 commit-gate alignment (max ±2 mL, never silent distortion!)
    aligned, adjustments = solve_commit_gate_alignment(
        candidate,
        water_source=eff_water_source,
        ratio_explicit=ratio_explicit,
        pours_explicit=pours_explicit,
        locked_pour_indices=locked_pour_indices,
        max_shift_ml=2,
    )

    # Full L1–L4 compilation & independent frame verification
    _compiled, cmd_plan = compile_recipe(aligned, water_source=eff_water_source)
    phys_hash = physical_recipe_hash(aligned)
    base_phys_hash = physical_recipe_hash(base_recipe) if base_recipe is not None else None

    # Track root grind size even for brand-new custom recipes so chained custom adjustments catch drift
    if base_recipe is None and root_grind_size is None and aligned.grinder.enabled:
        root_grind_size = aligned.grinder.size

    # Infer or enforce intent
    if raw_intent is not None:
        intent: DecisionIntent = raw_intent  # type: ignore[assignment]
    elif base_is_brew:
        intent = "repeat" if phys_hash == base_phys_hash else "adjust"
    else:
        intent = "new"

    if intent == "repeat" and base_is_brew and phys_hash != base_phys_hash:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "`intent: repeat` cannot modify physical parameters relative to the base cup; use `intent: adjust`.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="intent",
        )
    if base_is_brew and phys_hash == base_phys_hash and raw_intent in ("adjust", "new"):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"`intent: {raw_intent}` has identical physical parameters to base cup '{base_ref}'; omit `intent` or use `intent: repeat`.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="intent",
        )

    # Enforce real structural novelty for `intent: explore` (prevent same-frame "new name" exploration)
    if intent == "explore":
        is_iced_final = bool(aligned.ice_g and aligned.ice_g > 0)
        compare_snaps: list[tuple[str, Recipe]] = []
        seen_ids: set[str] = set()
        if eff_bean_id is not None:
            baseline_rec, _ = _select_reliable_baseline(
                store,
                eff_bean_id,
                dripper=aligned.dripper,
                grinder_enabled=aligned.grinder.enabled,
                is_iced=is_iced_final,
            )
            if baseline_rec is not None:
                with contextlib.suppress(Exception):
                    compare_snaps.append(
                        (baseline_rec.id, Recipe.model_validate(baseline_rec.recipe_snapshot))
                    )
                    seen_ids.add(baseline_rec.id)
            recent_for_bean = store.list_brews(
                bean_id=eff_bean_id, include_simulated=False, limit=10
            )
            for rb in recent_for_bean:
                if rb.id in seen_ids or rb.execution.status != "completed":
                    continue
                try:
                    snap_rb = Recipe.model_validate(rb.recipe_snapshot)
                except Exception:
                    continue
                if bool(snap_rb.ice_g and snap_rb.ice_g > 0) != is_iced_final:
                    continue
                compare_snaps.append((rb.id, snap_rb))
                seen_ids.add(rb.id)
                if len(compare_snaps) >= 5:
                    break
        elif base_recipe is not None and base_ref:
            compare_snaps.append((base_ref, base_recipe))

        for prev_id, prev_snap in compare_snaps:
            if not _is_meaningfully_different_structure(prev_snap, aligned):
                raise XBarError(
                    ErrorCode.E_RECIPE_INCONSISTENT,
                    (
                        f"`intent: explore` is structurally equivalent to '{prev_id}' "
                        "(grind/RPM, proportional scaling, or tiny temp/pause tweaks are `adjust`, not `explore`)."
                    ),
                    exit_code=ExitCode.VALIDATION_ERROR,
                    hint="Choose a genuinely different brewing method/pour structure for `explore`, or set `intent: adjust`.",
                    details={"compared_brew_id": prev_id},
                )

    # Pre-BLE soft guardrails:
    # - Exact repeat of an already-brewed cup skips re-nagging.
    # - Untouched curated recipes (or untouched inherited fields of a curated root) pass silently.
    curated_root_recipe: Recipe | None = None
    if not is_curated_base and root_id:
        with contextlib.suppress(XBarError):
            curated_root_recipe = kb.get_recipe(root_id).recipe

    if base_is_brew and phys_hash == base_phys_hash:
        outliers: list[dict[str, Any]] = []
    else:
        outliers = _detect_soft_outliers(
            aligned,
            base=base_recipe,
            is_curated_base=is_curated_base,
            curated_root=curated_root_recipe,
            root_grind_size=root_grind_size,
        )
    triggered_codes = {o["code"] for o in outliers}
    unconfirmed = [o for o in outliers if o["code"] not in confirm_outliers]
    if unconfirmed or (outliers and not why):
        missing_codes = sorted(triggered_codes)
        raise XBarError(
            ErrorCode.E_NEEDS_REASON,
            (
                "Recipe parameters fall outside typical xBloom Studio ranges; "
                "confirm these intentional outliers with `confirm_outliers` and a clear `why` before touching hardware."
            ),
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Adjust the flagged parameter(s), or re-submit with `confirm_outliers` and `why`.",
            details={
                "outliers": outliers,
                "retry_with": {
                    "confirm_outliers": missing_codes,
                    "why": why or "<brief barista rationale>",
                },
            },
        )

    unused_confirms = [c for c in confirm_outliers if c not in triggered_codes]
    if unused_confirms:
        warnings.append(
            {
                "code": "W_OUTLIER_CONFIRM_UNUSED",
                "message": f"Unused confirm_outliers code(s): {', '.join(unused_confirms)}.",
            }
        )

    diff_str = describe_recipe_diff(base_recipe, aligned)
    compact_p = format_recipe_compact_params(
        aligned, include_dripper=(aligned.dripper != "omni"), lang=eff_lang
    )

    return ResolvedPlan(
        plan_id=plan_id,
        recipe=aligned,
        bean_id=eff_bean_id,
        base_ref=base_ref,
        root_id=root_id,
        root_grind_size=root_grind_size,
        intent=intent,
        why=why,
        diff=diff_str,
        adjustments=adjustments,
        outliers=outliers,
        confirm_outliers=[c for c in confirm_outliers if c in triggered_codes],
        physical_hash=phys_hash,
        wire_plan_hash=cmd_plan.plan_hash,
        estimated_pour_s=aligned.estimated_pour_time_s,
        estimated_total_s=aligned.estimated_brew_time_s,
        ice_g=aligned.ice_g,
        ice_ready=eff_ice_ready,
        card_copy=eff_card_copy,
        compact_params=compact_p,
        warnings=warnings,
    )


def _plan_file_path(config: AppConfig, plan_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]{4,64}", plan_id) or ".." in plan_id:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Invalid plan_id '{plan_id}'.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    plans_dir = (config.home_dir / ".plans").resolve()
    plans_dir.mkdir(parents=True, exist_ok=True)
    candidate = (plans_dir / f"{plan_id}.yaml").resolve()
    if not candidate.is_relative_to(plans_dir):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Plan path escapes .plans directory: '{plan_id}'.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return candidate


def save_frozen_plan(
    config: AppConfig,
    resolved: ResolvedPlan,
    raw_request: dict[str, Any],
    *,
    water_source: WaterSource | None = None,
    ttl_hours: int = PLAN_TTL_HOURS,
) -> Path:
    """Atomically persist an immutable preview plan snapshot (never overwrites; prunes expired plans)."""
    path = _plan_file_path(config, resolved.plan_id)
    eff_ws: WaterSource = water_source or config.water_source

    # Best-effort pruning of expired plans (> ttl_hours)
    now_ts = time.time()
    cutoff_s = float(ttl_hours) * 3600.0
    for old in path.parent.glob("*.yaml"):
        with contextlib.suppress(OSError):
            if old.is_file() and (now_ts - old.stat().st_mtime) > cutoff_s:
                old.unlink()

    payload = {
        "schema_version": 1,
        "plan_id": resolved.plan_id,
        "created_at": datetime.now(UTC).isoformat(),
        "water_source": eff_ws,
        "bean_id": resolved.bean_id,
        "ice_g": resolved.ice_g,
        "base_ref": resolved.base_ref,
        "root_id": resolved.root_id,
        "root_grind_size": resolved.root_grind_size,
        "intent": resolved.intent,
        "why": resolved.why,
        "diff": resolved.diff,
        "adjustments": list(resolved.adjustments),
        "outliers": list(resolved.outliers),
        "confirm_outliers": list(resolved.confirm_outliers),
        "physical_hash": resolved.physical_hash,
        "wire_plan_hash": resolved.wire_plan_hash,
        "card_copy": resolved.card_copy,
        "warnings": list(resolved.warnings),
        "request": {k: v for k, v in raw_request.items() if k != "ice_ready"},
        "recipe": resolved.recipe.model_dump(mode="json"),
    }
    encoded = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{resolved.plan_id}' already exists; refusing overwrite.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        ) from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        with contextlib.suppress(OSError):
            path.unlink()
        raise
    return path


def load_frozen_plan(
    config: AppConfig,
    plan_id: str,
    *,
    ice_ready_override: bool | None = None,
    card_copy_override: str | None = None,
    ttl_hours: int = PLAN_TTL_HOURS,
    lang: Language | None = None,
) -> ResolvedPlan:
    """Load an immutable preview plan with strict integrity, identity, and 0 <= age <= TTL verification."""
    eff_lang = resolve_lang(lang, config.language)
    path = _plan_file_path(config, plan_id)
    if not path.is_file():
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Frozen plan '{plan_id}' not found or already cleaned up.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Generate a fresh preview via `xbar brew plan --request -`.",
        )
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Failed to parse frozen plan '{plan_id}': {exc}",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        ) from exc
    if not isinstance(doc, dict):
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' is malformed.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    if doc.get("schema_version") != 1:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' has unsupported or missing schema_version.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    if doc.get("plan_id") != plan_id:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' internal plan_id mismatch ({doc.get('plan_id')!r}).",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    for req_field in ("recipe", "created_at", "physical_hash", "wire_plan_hash"):
        if not doc.get(req_field):
            raise XBarError(
                ErrorCode.E_STORAGE,
                f"Frozen plan '{plan_id}' is missing required integrity field '{req_field}'.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )

    try:
        created = datetime.fromisoformat(str(doc["created_at"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' has invalid created_at timestamp.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        ) from exc
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    age = datetime.now(UTC) - created
    if age < timedelta(seconds=-60):
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' has a future created_at timestamp.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    if age > timedelta(hours=ttl_hours):
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Frozen plan '{plan_id}' expired (older than {ttl_hours}h).",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Generate a fresh plan via `xbar brew plan --request -`.",
        )

    try:
        recipe = Recipe.model_validate(doc["recipe"])
    except Exception as exc:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' recipe failed validation: {exc}",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        ) from exc

    if doc.get("bean_id") != recipe.bean_id:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' bean_id mismatch with frozen recipe.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    if "ice_g" in doc and doc.get("ice_g") != recipe.ice_g:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' ice_g mismatch with frozen recipe.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    plan_ws = doc.get("water_source") or config.water_source
    if plan_ws not in ("tank", "plumbed", "unknown"):
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' has invalid water_source {plan_ws!r}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )

    _, cmd_plan = compile_recipe(recipe, water_source=plan_ws)
    phys_hash = physical_recipe_hash(recipe)
    if not isinstance(doc["physical_hash"], str) or doc["physical_hash"] != phys_hash:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' failed physical hash integrity check.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    if not isinstance(doc["wire_plan_hash"], str) or doc["wire_plan_hash"] != cmd_plan.plan_hash:
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Frozen plan '{plan_id}' compiled frames no longer match frozen snapshot.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )

    eff_card_copy = card_copy_override if card_copy_override is not None else doc.get("card_copy")
    return ResolvedPlan(
        plan_id=str(doc["plan_id"]),
        recipe=recipe,
        bean_id=doc.get("bean_id"),
        base_ref=doc.get("base_ref"),
        root_id=doc.get("root_id"),
        root_grind_size=doc.get("root_grind_size"),
        intent=doc.get("intent", "new"),
        why=doc.get("why"),
        diff=doc.get("diff"),
        adjustments=list(doc.get("adjustments") or []),
        outliers=list(doc.get("outliers") or []),
        confirm_outliers=list(doc.get("confirm_outliers") or []),
        physical_hash=phys_hash,
        wire_plan_hash=cmd_plan.plan_hash,
        estimated_pour_s=recipe.estimated_pour_time_s,
        estimated_total_s=recipe.estimated_brew_time_s,
        ice_g=recipe.ice_g,
        ice_ready=bool(ice_ready_override is True),
        card_copy=eff_card_copy,
        compact_params=format_recipe_compact_params(
            recipe, include_dripper=(recipe.dripper != "omni"), lang=eff_lang
        ),
        warnings=list(doc.get("warnings") or []),
    )
