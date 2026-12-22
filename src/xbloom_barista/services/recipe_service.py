"""Recipe validation, normalization, compilation, scaling, and diffing service."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from ..config import WaterSource
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import CommandPlan, CompiledRecipe, Recipe, ValidationReport
from ..validation.validator import (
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
) -> tuple[Recipe, list[str]]:
    """Scale dose and/or ratio proportionally, then normalize onto the float32 commit gate."""
    data = recipe.model_dump()
    if dose_g is not None:
        data["dose_g"] = int(dose_g)
    if ratio is not None:
        data["ratio"] = round(float(ratio), 1)
    target_approx = int(round(data["dose_g"] * data["ratio"]))
    orig_total = sum(p["volume_ml"] for p in data["pours"])
    if orig_total > 0:
        for p in data["pours"]:
            p["volume_ml"] = max(1, int(round(p["volume_ml"] * target_approx / orig_total)))
    candidate = Recipe.model_validate(data)
    return normalize_recipe(candidate, water_source=water_source)


def diff_recipes(a: Recipe, b: Recipe) -> list[dict[str, Any]]:
    """Produce a concise structured parameter diff between two recipes."""
    changes: list[dict[str, Any]] = []
    for field in ("dripper", "dose_g", "ratio", "bypass_ml"):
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
