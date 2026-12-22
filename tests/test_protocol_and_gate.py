"""Protocol cross-check, CRC16, pattern mapping, chunking, and Hypothesis float32 commit gate tests."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from xbloom import ble as upstream_ble

from xbloom_barista.domain import spec
from xbloom_barista.domain.errors import ErrorCode, XBarError
from xbloom_barista.domain.models import GrinderConfig, PourStep, Recipe
from xbloom_barista.protocol import inspector, xbloom_adapter
from xbloom_barista.validation.validator import compile_recipe, normalize_recipe


def test_independent_crc16_matches_upstream() -> None:
    samples = [
        b"X\x01\x01\xa4\x1f\x14\x00\x00\x00\x01\xb9\x00\x00\x00\x01\x00\x00\x00",
        b"\x58\x02\x07\x49\x9e\x0c\x00\x00\x00\x01",
        b"xbloom-studio-j15-crc-check",
    ]
    for data in samples:
        assert inspector.crc16_kermit(data) == upstream_ble._crc16(data)


def test_pattern_wire_mapping_exact_and_distinct_from_cloud_api() -> None:
    recipe = Recipe(
        id="pattern-check",
        name="Pattern Check",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=50, rpm=110),
        pours=[
            PourStep(
                volume_ml=40,
                temperature=93,
                flow_ml_s=3.0,
                pattern="center",
                pause_s=30,
                agitate_before=True,
            ),
            PourStep(
                volume_ml=100,
                temperature=92,
                flow_ml_s=3.3,
                pattern="circular",
                pause_s=15,
                agitate_after=True,
            ),
            PourStep(
                volume_ml=100,
                temperature=91,
                flow_ml_s=3.5,
                pattern="spiral",
                pause_s=0,
                agitate_before=True,
                agitate_after=True,
            ),
        ],
    )
    blob = xbloom_adapter.encode_recipe_blob(recipe)
    decoded = inspector.decode_recipe_blob(blob)
    assert [p["pattern_wire"] for p in decoded["pours"]] == [0, 1, 2]
    assert [p["pattern"] for p in decoded["pours"]] == ["center", "circular", "spiral"]
    assert [(p["agitate_before"], p["agitate_after"]) for p in decoded["pours"]] == [
        (True, False),
        (False, True),
        (True, True),
    ]
    # RPM only in first pour timing block, 0 in rest
    assert [p["rpm"] for p in decoded["pours"]] == [110, 0, 0]
    assert decoded["grinder_byte"] == 50
    assert decoded["ratio_byte"] == 160


def test_chunked_pour_over_127ml_decodes_as_single_logical_pour() -> None:
    # 15g * 1:16 = 240 mL -> [60, 180] where 180 splits into [127, 53]
    recipe = Recipe(
        id="chunk-check",
        name="Chunk Check",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=55, rpm=80),
        pours=[
            PourStep(volume_ml=60, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=180, temperature=91, flow_ml_s=3.2, pattern="spiral", pause_s=0),
        ],
    )
    compiled, plan = compile_recipe(recipe)
    assert compiled.commit_gate_passed is True
    assert len(compiled.wire_pours) == 2
    assert compiled.wire_pours[1]["volume_ml"] == 180
    assert compiled.wire_pours[1]["chunks_ml"] == [127, 53]
    assert plan.contains_start_opcode is False


def test_no_grind_uses_cmd_8004_and_zero_grinder_byte() -> None:
    recipe = Recipe(
        id="no-grind",
        name="Pre-Ground",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=False, size=None, rpm=None),
        pours=[
            PourStep(volume_ml=60, temperature=92, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=90, temperature=92, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=90, temperature=90, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )
    compiled, plan = compile_recipe(recipe)
    assert compiled.recipe_cmd == spec.CMD_RECIPE_NO_GRIND
    assert compiled.grind_wire_byte == 0
    assert compiled.rpm_wire_byte == 0
    assert [f.opcode for f in plan.frames] == [8100, 8102, 8104, 8004]


def test_firewall_blocks_upstream_build_brew_frames_execute_opcode() -> None:
    """Upstream xbloom.ble.build_brew_frames includes 8002 (EXECUTE); our firewall MUST block it."""
    recipe = Recipe(
        id="safety-upstream-check",
        name="Safety Upstream Check",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=55, rpm=90),
        pours=[
            PourStep(volume_ml=80, temperature=92, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=80, temperature=92, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=80, temperature=90, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )
    upstream_frames = upstream_ble.build_brew_frames(xbloom_adapter.recipe_to_upstream_dict(recipe))
    # Confirm upstream indeed appends 8002
    assert inspector.parse_frame(upstream_frames[-1]).opcode == spec.CMD_EXECUTE

    with pytest.raises(XBarError) as exc_info:
        inspector.assert_safe_frames(
            upstream_frames,
            allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
            operation="load",
        )
    assert exc_info.value.code == ErrorCode.E_SAFETY_FORBIDDEN_OPCODE


@settings(max_examples=80, deadline=None)
@given(
    dose=st.integers(min_value=10, max_value=18),
    ratio_half=st.integers(min_value=20, max_value=36),  # 10.0..18.0 in 0.5 steps
    pour_count=st.integers(min_value=2, max_value=5),
    grind_size=st.integers(min_value=1, max_value=80),
    rpm=st.sampled_from([60, 70, 80, 90, 100, 110, 120]),
)
def test_hypothesis_normalized_recipes_always_satisfy_float32_commit_gate(
    dose: int,
    ratio_half: int,
    pour_count: int,
    grind_size: int,
    rpm: int,
) -> None:
    ratio = ratio_half / 2.0
    approx_total = int(round(dose * ratio))
    if approx_total > 480:
        return
    base = max(1, approx_total // pour_count)
    pours = [
        PourStep(
            volume_ml=min(240, base),
            temperature=92,
            flow_ml_s=3.0,
            pattern="spiral",
            pause_s=10 if i < pour_count - 1 else 0,
        )
        for i in range(pour_count)
    ]
    raw_recipe = Recipe(
        id="prop-test",
        name="Property Test",
        dripper="omni",
        dose_g=dose,
        ratio=ratio,
        grinder=GrinderConfig(enabled=True, size=grind_size, rpm=rpm),
        pours=pours,
    )
    normalized, _ = normalize_recipe(raw_recipe)
    compiled, plan = compile_recipe(normalized)
    assert compiled.commit_gate_passed is True
    assert compiled.wire_total_ml == inspector.firmware_gate_target_ml(
        compiled.ratio_byte, normalized.dose_g
    )
    assert plan.contains_start_opcode is False
    for p in compiled.wire_pours:
        assert all(1 <= c <= 127 for c in p["chunks_ml"])
