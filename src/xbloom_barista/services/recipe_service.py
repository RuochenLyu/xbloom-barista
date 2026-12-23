"""Recipe validation, normalization, compilation, scaling, and diffing service."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from ..config import WaterSource
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import CommandPlan, CompiledRecipe, Recipe, ValidationReport
from ..validation.validator import (
    allocate_pour_volumes,
    compile_recipe,
    normalize_recipe,
    parse_recipe_text,
    validate_recipe,
    validate_recipe_dict,
)


def read_recipe_raw(source: str) -> dict[str, Any]:
    """Read YAML/JSON recipe from a file path or '-' (stdin)."""
    if source == "-":
        text = sys.stdin.read()
        if not text.strip():
            raise XBarError(
                ErrorCode.E_YAML_PARSE,
                "Stdin was empty when reading recipe.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        return parse_recipe_text(text)
    path = Path(source).expanduser()
    if not path.is_file():
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Recipe file not found: {path}",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    return parse_recipe_text(path.read_text(encoding="utf-8"))


def validate_from_raw(
    raw: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe | None, ValidationReport]:
    return validate_recipe_dict(raw, water_source=water_source)


def normalize_from_raw(
    raw: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe, list[str], ValidationReport]:
    recipe, report = validate_recipe_dict(raw, water_source=water_source)
    if recipe is None:
        first = report.errors[0]
        raise XBarError(
            ErrorCode.E_SCHEMA,
            first.message,
            exit_code=ExitCode.VALIDATION_ERROR,
            path=first.path,
            hint=first.hint,
        )
    normalized, adjustments = normalize_recipe(recipe, water_source=water_source)
    final_report = validate_recipe(normalized, water_source=water_source)
    return normalized, adjustments, final_report


def compile_from_raw(
    raw: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe, CompiledRecipe, CommandPlan]:
    recipe, report = validate_recipe_dict(raw, water_source=water_source)
    if recipe is None or not report.ok:
        first = report.errors[0]
        code = (
            ErrorCode(first.code)
            if first.code in ErrorCode._value2member_map_
            else ErrorCode.E_SCHEMA
        )
        raise XBarError(
            code,
            first.message,
            exit_code=ExitCode.VALIDATION_ERROR,
            path=first.path,
            hint=first.hint,
            details={"errors": [e.model_dump() for e in report.errors]},
        )
    compiled, plan = compile_recipe(recipe, water_source=water_source)
    return recipe, compiled, plan


def scale_recipe(
    recipe: Recipe,
    *,
    dose_g: int | None = None,
    ratio: float | None = None,
    water_source: WaterSource = "tank",
    new_id: str | None = None,
) -> tuple[Recipe, list[str]]:
    """Scale dose and/or ratio with exact bounded allocation, then align onto float32 commit gate."""
    data = recipe.model_dump()
    target_dose = int(dose_g) if dose_g is not None else recipe.dose_g
    target_ratio = round(float(ratio), 1) if ratio is not None else recipe.ratio
    data["dose_g"] = target_dose
    data["ratio"] = target_ratio

    # Keep recipe history immutable by deriving a child version ID when scaling
    if new_id:
        data["parent_id"] = recipe.id
        data["id"] = new_id
    elif dose_g is not None or ratio is not None:
        data["parent_id"] = recipe.id
        ratio_slug = str(target_ratio).replace(".", "_")
        candidate_id = f"{recipe.id}-s{target_dose}g-r{ratio_slug}"[:128]
        if candidate_id != recipe.id:
            data["id"] = candidate_id

    target_approx = round(target_dose * target_ratio)
    if recipe.ice_g is not None and target_dose != recipe.dose_g:
        scaled_ice = round((recipe.ice_g * target_dose / recipe.dose_g) / 5.0) * 5
        data["ice_g"] = max(10, min(300, int(scaled_ice)))
    orig_vols = [p["volume_ml"] for p in data["pours"]]
    # Pre-allocate within 1..240 mL per pour BEFORE constructing strict Recipe model
    allocated = allocate_pour_volumes(orig_vols, target_approx)
    for pour, vol in zip(data["pours"], allocated, strict=True):
        pour["volume_ml"] = vol

    candidate = Recipe.model_validate(data)
    normalized, norm_adj = normalize_recipe(candidate, water_source=water_source)
    adjustments: list[str] = []
    if allocated != orig_vols or target_dose != recipe.dose_g or target_ratio != recipe.ratio:
        adjustments.append(
            f"scaled recipe {recipe.dose_g}g/1:{recipe.ratio} -> {target_dose}g/1:{target_ratio}, pours {orig_vols} -> {allocated}"
        )
    adjustments.extend(norm_adj)
    return normalized, adjustments


def diff_recipes(a: Recipe, b: Recipe) -> list[dict[str, Any]]:
    """Produce a concise structured parameter diff between two recipes."""
    changes: list[dict[str, Any]] = []
    for field in ("dripper", "dose_g", "ratio", "bypass_ml", "ice_g"):
        va, vb = getattr(a, field), getattr(b, field)
        if va != vb:
            changes.append({"path": field, "from": va, "to": vb})
    for field in ("enabled", "size", "rpm"):
        va, vb = getattr(a.grinder, field), getattr(b.grinder, field)
        if va != vb:
            changes.append({"path": f"grinder.{field}", "from": va, "to": vb})
    if len(a.pours) != len(b.pours):
        changes.append({"path": "pours.length", "from": len(a.pours), "to": len(b.pours)})
    for idx, (pa, pb) in enumerate(zip(a.pours, b.pours, strict=False)):
        for field in (
            "volume_ml",
            "temperature",
            "flow_ml_s",
            "pattern",
            "pause_s",
            "agitate_before",
            "agitate_after",
        ):
            va, vb = getattr(pa, field), getattr(pb, field)
            if va != vb:
                changes.append({"path": f"pours[{idx}].{field}", "from": va, "to": vb})
    return changes
