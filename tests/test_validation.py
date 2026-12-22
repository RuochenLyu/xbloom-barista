"""Boundary and 4-layer offline validation tests for xBloom Studio recipes."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from xbloom_barista.domain.errors import ErrorCode, XBarError
from xbloom_barista.validation.validator import (
    normalize_recipe,
    parse_recipe_text,
    validate_recipe_dict,
)


def _base_recipe() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "test-washed-v1",
        "name": "Test Washed",
        "device": "xbloom-studio",
        "dripper": "omni",
        "dose_g": 15,
        "ratio": 16.0,
        "bypass_ml": 0,
        "grinder": {"enabled": True, "size": 55, "rpm": 90},
        "pours": [
            {
                "volume_ml": 45,
                "temperature": 93,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 35,
            },
            {
                "volume_ml": 65,
                "temperature": 93,
                "flow_ml_s": 3.2,
                "pattern": "circular",
                "pause_s": 15,
            },
            {
                "volume_ml": 70,
                "temperature": 92,
                "flow_ml_s": 3.2,
                "pattern": "spiral",
                "pause_s": 15,
            },
            {
                "volume_ml": 60,
                "temperature": 91,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 0,
            },
        ],
    }


def test_valid_baseline_recipe_passes_all_4_layers() -> None:
    recipe, report = validate_recipe_dict(_base_recipe())
    assert recipe is not None
    assert report.ok is True
    assert report.commit_gate_passed is True
    assert report.ratio_byte == 160
    assert report.wire_total_ml == 240
    assert report.expected_gate_ml == 240


@pytest.mark.parametrize(
    "size,expected_ok", [(1, True), (80, True), (0, False), (-1, False), (81, False)]
)
def test_grind_size_bounds(size: int, expected_ok: bool) -> None:
    raw = _base_recipe()
    raw["grinder"]["size"] = size
    _, report = validate_recipe_dict(raw)
    assert report.ok is expected_ok


def test_no_grind_mode_valid() -> None:
    raw = _base_recipe()
    raw["grinder"] = {"enabled": False, "size": None, "rpm": None}
    recipe, report = validate_recipe_dict(raw)
    assert recipe is not None
    assert report.ok is True


@pytest.mark.parametrize(
    "rpm,expected_ok", [(60, True), (90, True), (120, True), (50, False), (65, False), (125, False)]
)
def test_rpm_bounds_and_step(rpm: int, expected_ok: bool) -> None:
    raw = _base_recipe()
    raw["grinder"]["rpm"] = rpm
    _, report = validate_recipe_dict(raw)
    assert report.ok is expected_ok


@pytest.mark.parametrize(
    "temp,expected_ok",
    [
        ("RT", True),
        (20, True),
        (40, True),
        (95, True),
        ("BP", True),
        (98, True),
        (21, False),
        (39, False),
        (96, False),
        (97, False),
        (99, False),
        (True, False),
    ],
)
def test_discrete_temperature_domain(temp: Any, expected_ok: bool) -> None:
    raw = _base_recipe()
    raw["pours"][0]["temperature"] = temp
    _, report = validate_recipe_dict(raw)
    assert report.ok is expected_ok


@pytest.mark.parametrize(
    "flow,expected_ok", [(3.0, True), (3.5, True), (2.9, False), (3.55, False), (3.6, False)]
)
def test_flow_rate_bounds(flow: float, expected_ok: bool) -> None:
    raw = _base_recipe()
    raw["pours"][0]["flow_ml_s"] = flow
    _, report = validate_recipe_dict(raw)
    assert report.ok is expected_ok


@pytest.mark.parametrize("pause,expected_ok", [(0, True), (59, True), (-1, False), (60, False)])
def test_pause_bounds(pause: int, expected_ok: bool) -> None:
    raw = _base_recipe()
    raw["pours"][0]["pause_s"] = pause
    _, report = validate_recipe_dict(raw)
    assert report.ok is expected_ok


def test_single_pour_chunk_boundary_and_max() -> None:
    # 16g * 1:15 = 240 mL in a single 240 mL pour (chunks into 127 + 113)
    raw = _base_recipe()
    raw["dose_g"] = 16
    raw["ratio"] = 15.0
    raw["pours"] = [
        {"volume_ml": 240, "temperature": 92, "flow_ml_s": 3.0, "pattern": "spiral", "pause_s": 0}
    ]
    _, report = validate_recipe_dict(raw)
    assert report.ok is True
    assert any(w.code == "W_POUR_CHUNKED" for w in report.warnings)

    # 241 mL single pour must fail
    raw2 = copy.deepcopy(raw)
    raw2["pours"][0]["volume_ml"] = 241
    _, report2 = validate_recipe_dict(raw2)
    assert report2.ok is False


def test_water_tank_500ml_hard_limit_and_plumbed_override() -> None:
    # 25g * 1:20 = 500 mL on 'other' dripper passes tank limit
    raw = _base_recipe()
    raw["dripper"] = "other"
    raw["dose_g"] = 25
    raw["ratio"] = 20.0
    raw["pours"] = [
        {"volume_ml": 100, "temperature": 92, "flow_ml_s": 3.0, "pattern": "center", "pause_s": 30},
        {"volume_ml": 200, "temperature": 92, "flow_ml_s": 3.0, "pattern": "spiral", "pause_s": 10},
        {"volume_ml": 200, "temperature": 91, "flow_ml_s": 3.0, "pattern": "center", "pause_s": 0},
    ]
    _, rep_500 = validate_recipe_dict(raw, water_source="tank")
    assert rep_500.ok is True

    # 25g * 1:20.4 -> 510 mL must fail in tank mode (and unknown mode)
    raw_over = copy.deepcopy(raw)
    raw_over["ratio"] = 20.4
    raw_over["pours"][2]["volume_ml"] = 210
    _, rep_tank = validate_recipe_dict(raw_over, water_source="tank")
    assert rep_tank.ok is False
    assert any(e.code == ErrorCode.E_WATER_TANK_LIMIT.value for e in rep_tank.errors)

    _, rep_unknown = validate_recipe_dict(raw_over, water_source="unknown")
    assert rep_unknown.ok is False

    _, rep_plumbed = validate_recipe_dict(raw_over, water_source="plumbed")
    assert rep_plumbed.ok is True


def test_bypass_rejected_in_v01() -> None:
    raw = _base_recipe()
    raw["bypass_ml"] = 20
    _, report = validate_recipe_dict(raw)
    assert report.ok is False
    assert any(e.code == ErrorCode.E_BYPASS_UNSUPPORTED.value for e in report.errors)


def test_duplicate_yaml_key_and_unknown_field_rejected() -> None:
    dup_yaml = """
schema_version: 1
id: dup
id: dup2
name: Test
"""
    with pytest.raises(XBarError) as exc_info:
        parse_recipe_text(dup_yaml)
    assert exc_info.value.code == ErrorCode.E_DUPLICATE_KEY

    raw = _base_recipe()
    raw["unexpected_extra_field"] = 123
    _, report = validate_recipe_dict(raw)
    assert report.ok is False


def test_validate_does_not_mutate_and_normalize_fixes_commit_gate() -> None:
    # Classic 15g @ 1:15 = 225 mL, truncated pours sum to 224 mL -> MUST fail validate
    raw = _base_recipe()
    raw["ratio"] = 15.0
    raw["pours"] = [
        {"volume_ml": 22, "temperature": 93, "flow_ml_s": 3.0, "pattern": "center", "pause_s": 35},
        {"volume_ml": 67, "temperature": 93, "flow_ml_s": 3.0, "pattern": "spiral", "pause_s": 15},
        {
            "volume_ml": 45,
            "temperature": 92,
            "flow_ml_s": 3.0,
            "pattern": "circular",
            "pause_s": 10,
        },
        {
            "volume_ml": 45,
            "temperature": 91,
            "flow_ml_s": 3.0,
            "pattern": "circular",
            "pause_s": 10,
        },
        {"volume_ml": 45, "temperature": 90, "flow_ml_s": 3.0, "pattern": "center", "pause_s": 0},
    ]
    recipe, report = validate_recipe_dict(raw)
    assert recipe is not None
    assert report.ok is False
    assert any(e.code == ErrorCode.E_GRIND_COMMIT_GATE.value for e in report.errors)
    # Verify original untouched
    assert recipe.total_pour_water_ml == 224

    # Explicit normalize aligns to 225 mL and reports diff
    normalized, adjustments = normalize_recipe(recipe)
    assert normalized.total_pour_water_ml == 225
    assert len(adjustments) >= 1
    assert recipe.total_pour_water_ml == 224  # Original still untouched


def test_null_ratio_precision_and_unsafe_ids_rejected_cleanly() -> None:
    # ratio: null must return structured L1 validation error, never crash with TypeError
    raw_null = _base_recipe()
    raw_null["ratio"] = None
    recipe, report = validate_recipe_dict(raw_null)
    assert recipe is None
    assert report.ok is False
    assert any(e.code == ErrorCode.E_SCHEMA.value for e in report.errors)

    # ratio with >1 decimal place (16.04) must be rejected
    raw_prec = _base_recipe()
    raw_prec["ratio"] = 16.04
    _, rep_prec = validate_recipe_dict(raw_prec)
    assert rep_prec.ok is False

    # Path traversal ID must be rejected
    raw_trav = _base_recipe()
    raw_trav["id"] = "../../etc/passwd"
    _, rep_trav = validate_recipe_dict(raw_trav)
    assert rep_trav.ok is False


def test_bounded_allocator_and_scale_recipe_do_not_overflow_240ml() -> None:
    from pathlib import Path

    from xbloom_barista.domain.models import Recipe
    from xbloom_barista.services import recipe_service

    # Extreme uneven pours [10, 240] normalized to 400 mL (20g * 1:20) -> must stay within [1..240]
    raw = _base_recipe()
    raw["dripper"] = "other"
    raw["dose_g"] = 20
    raw["ratio"] = 20.0
    raw["pours"] = [
        {"volume_ml": 10, "temperature": 93, "flow_ml_s": 3.0, "pattern": "center", "pause_s": 30},
        {"volume_ml": 240, "temperature": 92, "flow_ml_s": 3.0, "pattern": "spiral", "pause_s": 0},
    ]
    base_recipe = Recipe.model_validate(raw)
    normalized, adjustments = normalize_recipe(base_recipe)
    assert normalized.total_pour_water_ml == 400
    assert all(1 <= p.volume_ml <= 240 for p in normalized.pours)
    assert len(adjustments) >= 1

    # Scaling 2-pour 1:14 recipe up to 18g / 1:18 (324 mL) must not crash on 240 mL per-pour cap
    fast_path = (
        Path(__file__).resolve().parents[1]
        / "knowledge/recipes/methods/fast-two-pour-sweet-1-14.yaml"
    )
    fast_recipe = Recipe.model_validate(parse_recipe_text(fast_path.read_text(encoding="utf-8")))
    scaled, scale_adj = recipe_service.scale_recipe(fast_recipe, dose_g=18, ratio=18.0)
    assert scaled.dose_g == 18
    assert scaled.ratio == 18.0
    assert scaled.total_pour_water_ml == 324
    assert all(1 <= p.volume_ml <= 240 for p in scaled.pours)
    assert scaled.parent_id == fast_recipe.id
    assert scaled.id != fast_recipe.id
    assert len(scale_adj) >= 1
