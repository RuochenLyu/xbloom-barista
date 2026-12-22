"""4-layer deterministic offline validator + explicit normalizer for xBloom Studio recipes.

Layers:
  L1_SCHEMA   : Strict YAML (duplicate-key check) + Pydantic v2 schema validation
  L2_RECIPE   : Dripper dose range, pour count recommendations, bypass guard, ratio/water consistency
  L3_HARDWARE : Tank 500 mL hard cap, discrete temperature domain, flow/pause/grind/RPM bounds
  L4_WIRE     : Encode via xbloom_adapter -> independently decode via inspector -> verify
                exact field round-trip AND exact firmware float32 grind-size commit gate.

``validate_recipe`` NEVER mutates the input recipe. Use ``normalize_recipe`` explicitly
to compute an adjusted candidate recipe with a human-readable diff.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import yaml
from pydantic import ValidationError

from ..config import WaterSource
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import (
    CommandPlan,
    CompiledRecipe,
    FrameSpec,
    Recipe,
    ValidationIssue,
    ValidationReport,
)
from ..protocol import inspector, xbloom_adapter


class _StrictUniqueKeyLoader(yaml.SafeLoader):
    """YAML SafeLoader that raises on duplicate mapping keys."""


def _construct_mapping_unique(
    loader: _StrictUniqueKeyLoader,
    node: yaml.nodes.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise XBarError(
                ErrorCode.E_DUPLICATE_KEY,
                f"Duplicate YAML key '{key}'.",
                exit_code=ExitCode.VALIDATION_ERROR,
                path=str(key),
                hint="Remove the duplicate key before validating.",
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictUniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_unique,
)


def parse_recipe_text(text: str) -> dict[str, Any]:
    """Parse YAML or JSON recipe text while rejecting duplicate keys."""
    try:
        loaded = yaml.load(text, Loader=_StrictUniqueKeyLoader)
    except XBarError:
        raise
    except yaml.YAMLError as exc:
        raise XBarError(
            ErrorCode.E_YAML_PARSE,
            f"Failed to parse recipe YAML/JSON: {exc}",
            exit_code=ExitCode.VALIDATION_ERROR,
        ) from exc
    if not isinstance(loaded, dict):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            "Recipe document must be a YAML/JSON mapping object.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return loaded


def canonical_recipe_hash(recipe: Recipe) -> str:
    payload = json.dumps(recipe.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def validate_recipe_dict(
    raw: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe | None, ValidationReport]:
    """Validate raw mapping through L1 -> L4. Returns ``(Recipe | None, ValidationReport)``."""
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    # --- L1: Schema ---
    try:
        recipe = Recipe.model_validate(raw)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ()))
            msg = err.get("msg", "Invalid value")
            code = (
                ErrorCode.E_TEMP_DOMAIN.value
                if "temperature" in loc.lower()
                else ErrorCode.E_SCHEMA.value
            )
            errors.append(
                ValidationIssue(
                    severity="error",
                    layer="L1_SCHEMA",
                    code=code,
                    path=loc or None,
                    message=msg,
                    hint="Fix field types/values to satisfy xBloom Studio schema.",
                )
            )
        return None, ValidationReport(ok=False, errors=errors, warnings=warnings)

    report = validate_recipe(recipe, water_source=water_source)
    return recipe, report


def validate_recipe(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
) -> ValidationReport:
    """Validate a parsed ``Recipe`` through L2 (Recipe), L3 (Hardware), and L4 (Wire & Commit Gate)."""
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    # --- L2: Recipe & Dripper ---
    dripper_spec = spec.DRIPPERS[recipe.dripper]
    if not (dripper_spec.dose_min_g <= recipe.dose_g <= dripper_spec.dose_max_g):
        errors.append(
            ValidationIssue(
                severity="error",
                layer="L2_RECIPE",
                code=ErrorCode.E_HARDWARE_RANGE.value,
                path="dose_g",
                message=(
                    f"dose_g={recipe.dose_g} is outside {recipe.dripper} dripper range "
                    f"[{dripper_spec.dose_min_g}, {dripper_spec.dose_max_g}] g."
                ),
                expected=f"{dripper_spec.dose_min_g}..{dripper_spec.dose_max_g}",
                actual=recipe.dose_g,
                hint=f"Adjust dose_g into {dripper_spec.dose_min_g}..{dripper_spec.dose_max_g} g or switch dripper.",
            )
        )

    if recipe.bypass_ml != 0:
        errors.append(
            ValidationIssue(
                severity="error",
                layer="L2_RECIPE",
                code=ErrorCode.E_BYPASS_UNSUPPORTED.value,
                path="bypass_ml",
                message="bypass_ml > 0 is disabled in v0.1 because 8102 bypass encoding is unverified.",
                expected=0,
                actual=recipe.bypass_ml,
                hint="Set bypass_ml to 0 or add bypass water manually after brewing.",
            )
        )

    if (
        len(recipe.pours) < spec.POUR_RECOMMENDED_MIN
        or len(recipe.pours) > spec.POUR_RECOMMENDED_MAX
    ):
        warnings.append(
            ValidationIssue(
                severity="warning",
                layer="L2_RECIPE",
                code="W_POUR_COUNT_UNUSUAL",
                path="pours",
                message=(
                    f"Recipe has {len(recipe.pours)} pours (machine supports 1–9; "
                    f"3–5 pours are typically recommended for pour-over)."
                ),
            )
        )

    for idx, p in enumerate(recipe.pours):
        if p.temperature in ("RT", "BP"):
            warnings.append(
                ValidationIssue(
                    severity="warning",
                    layer="L3_HARDWARE",
                    code="W_SPECIAL_TEMP",
                    path=f"pours[{idx}].temperature",
                    message=(
                        f"Pour #{idx + 1} uses special temperature '{p.temperature}' "
                        f"(wire byte {p.wire_temperature}); verify intended brew style."
                    ),
                )
            )
        if p.volume_ml > spec.POUR_WIRE_CHUNK_MAX_ML:
            warnings.append(
                ValidationIssue(
                    severity="warning",
                    layer="L4_WIRE",
                    code="W_POUR_CHUNKED",
                    path=f"pours[{idx}].volume_ml",
                    message=(
                        f"Pour #{idx + 1} ({p.volume_ml} mL > 127 mL) will be wire-chunked into <=127 mL sub-blocks."
                    ),
                )
            )

    # --- L3: Hardware water capacity ---
    water_limit = (
        spec.WATER_PLUMBED_MAX_ML if water_source == "plumbed" else spec.WATER_TANK_HARD_MAX_ML
    )
    if recipe.planned_water_ml > water_limit:
        errors.append(
            ValidationIssue(
                severity="error",
                layer="L3_HARDWARE",
                code=ErrorCode.E_WATER_TANK_LIMIT.value,
                path="pours",
                message=(
                    f"Planned total water {recipe.planned_water_ml} mL exceeds "
                    f"{water_source} limit of {water_limit} mL (risks mid-brew error 40522)."
                ),
                expected=f"<= {water_limit}",
                actual=recipe.planned_water_ml,
                hint=f"Reduce total pour volume to <= {water_limit} mL, or configure water_source='plumbed' if plumbed in.",
            )
        )

    # Check declared ratio vs pour sum before wire compilation
    declared_ratio_byte = int(round(recipe.ratio * 10))
    declared_target_ml = inspector.firmware_gate_target_ml(declared_ratio_byte, recipe.dose_g)
    if recipe.total_pour_water_ml != declared_target_ml:
        errors.append(
            ValidationIssue(
                severity="error",
                layer="L4_WIRE",
                code=ErrorCode.E_GRIND_COMMIT_GATE.value,
                path="pours",
                message=(
                    f"Grind-size commit gate mismatch: firmware evaluates "
                    f"trunc(f32({declared_ratio_byte}/10) * {recipe.dose_g}) = {declared_target_ml} mL, "
                    f"but sum(pours) = {recipe.total_pour_water_ml} mL. "
                    f"Without exact equality, xBloom Studio silently reuses the previous cup's grind size!"
                ),
                expected=declared_target_ml,
                actual=recipe.total_pour_water_ml,
                hint=(
                    f"Adjust pours to sum to {declared_target_ml} mL, update ratio to "
                    f"{round(recipe.total_pour_water_ml / recipe.dose_g, 1)}, "
                    f"or run `xbar recipe normalize`."
                ),
            )
        )

    # --- L4: Independent Wire Round-Trip Check ---
    commit_gate_passed = False
    ratio_byte: int | None = None
    wire_total_ml: int | None = None
    expected_gate_ml: int | None = None

    if not errors:
        try:
            frames, _, blob = xbloom_adapter.build_load_only_frames(recipe)
            parsed_frames = inspector.assert_safe_frames(
                frames,
                allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                operation="load",
            )
            decoded = inspector.decode_recipe_blob(blob)
            ratio_byte = int(decoded["ratio_byte"])
            wire_total_ml = int(decoded["wire_total_ml"])
            expected_gate_ml = inspector.firmware_gate_target_ml(ratio_byte, recipe.dose_g)
            commit_gate_passed = wire_total_ml == expected_gate_ml

            # Cross-check 8102 dose matches recipe.dose_g
            dose_frame = next(f for f in parsed_frames if f.opcode == spec.CMD_BYPASS_DOSE)
            bypass_flag, bypass_vol, wire_dose = struct_unpack_3_u32(dose_frame.payload)
            if wire_dose != recipe.dose_g or bypass_flag != 0 or bypass_vol != 0:
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="dose_g",
                        message=f"8102 frame mismatch: expected (0, 0, {recipe.dose_g}), got ({bypass_flag}, {bypass_vol}, {wire_dose}).",
                    )
                )

            if not commit_gate_passed:
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_GRIND_COMMIT_GATE.value,
                        path="pours",
                        message=(
                            f"Encoded wire blob failed independent float32 commit gate: "
                            f"trunc(f32({ratio_byte}/10)*{recipe.dose_g})={expected_gate_ml} != wire_total={wire_total_ml}."
                        ),
                        expected=expected_gate_ml,
                        actual=wire_total_ml,
                    )
                )

            # Verify no silent pour mutation by upstream encoder
            wire_pours = decoded["pours"]
            if len(wire_pours) != len(recipe.pours):
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="pours",
                        message=f"Encoded pour count {len(wire_pours)} != recipe pour count {len(recipe.pours)}.",
                    )
                )
            else:
                for idx, (orig, dec) in enumerate(zip(recipe.pours, wire_pours, strict=True)):
                    if dec["volume_ml"] != orig.volume_ml:
                        errors.append(
                            ValidationIssue(
                                severity="error",
                                layer="L4_WIRE",
                                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                                path=f"pours[{idx}].volume_ml",
                                message=f"Upstream encoder silently changed pour #{idx + 1} from {orig.volume_ml} mL to {dec['volume_ml']} mL.",
                                expected=orig.volume_ml,
                                actual=dec["volume_ml"],
                                hint="Run `xbar recipe normalize` to align pour volumes explicitly.",
                            )
                        )
                    if dec["temp_wire"] != orig.wire_temperature:
                        errors.append(
                            ValidationIssue(
                                severity="error",
                                layer="L4_WIRE",
                                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                                path=f"pours[{idx}].temperature",
                                message=f"Temperature wire mismatch on pour #{idx + 1}.",
                                expected=orig.wire_temperature,
                                actual=dec["temp_wire"],
                            )
                        )
                    if dec["pattern"] != orig.pattern:
                        errors.append(
                            ValidationIssue(
                                severity="error",
                                layer="L4_WIRE",
                                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                                path=f"pours[{idx}].pattern",
                                message=f"Pattern wire mismatch on pour #{idx + 1}: expected {orig.pattern}, got {dec['pattern']}.",
                                expected=orig.pattern,
                                actual=dec["pattern"],
                            )
                        )
                    if dec["pause_s"] != orig.pause_s:
                        errors.append(
                            ValidationIssue(
                                severity="error",
                                layer="L4_WIRE",
                                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                                path=f"pours[{idx}].pause_s",
                                message=f"Pause mismatch on pour #{idx + 1}.",
                                expected=orig.pause_s,
                                actual=dec["pause_s"],
                            )
                        )
                    if dec["flow_ml_s"] != orig.flow_ml_s:
                        errors.append(
                            ValidationIssue(
                                severity="error",
                                layer="L4_WIRE",
                                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                                path=f"pours[{idx}].flow_ml_s",
                                message=f"Flow rate mismatch on pour #{idx + 1}.",
                                expected=orig.flow_ml_s,
                                actual=dec["flow_ml_s"],
                            )
                        )

            expected_grind = int(recipe.grinder.size or 0) if recipe.grinder.enabled else 0
            expected_rpm = int(recipe.grinder.rpm or 0) if recipe.grinder.enabled else 0
            if decoded["grinder_byte"] != expected_grind:
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="grinder.size",
                        message=f"Grinder byte mismatch: expected {expected_grind}, got {decoded['grinder_byte']}.",
                    )
                )
            if decoded["rpm_first_pour"] != expected_rpm:
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="grinder.rpm",
                        message=f"First-pour RPM byte mismatch: expected {expected_rpm}, got {decoded['rpm_first_pour']}.",
                    )
                )
        except XBarError as exc:
            errors.append(
                ValidationIssue(
                    severity="error",
                    layer="L4_WIRE",
                    code=exc.code.value,
                    message=exc.message,
                    hint=exc.hint,
                )
            )
        except Exception as exc:  # pragma: no cover - defensive
            errors.append(
                ValidationIssue(
                    severity="error",
                    layer="L4_WIRE",
                    code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                    message=f"Wire round-trip verification failed: {exc}",
                )
            )

    return ValidationReport(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        commit_gate_passed=commit_gate_passed if not errors else False,
        ratio_byte=ratio_byte,
        wire_total_ml=wire_total_ml,
        expected_gate_ml=expected_gate_ml,
    )


def struct_unpack_3_u32(payload: bytes) -> tuple[int, int, int]:
    import struct

    if len(payload) != 12:
        raise ValueError(f"Expected 12-byte 8102 payload, got {len(payload)} bytes.")
    return struct.unpack("<III", payload)


def compile_recipe(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
) -> tuple[CompiledRecipe, CommandPlan]:
    """Validate and compile a Recipe into a Verified CompiledRecipe + arm-only CommandPlan."""
    report = validate_recipe(recipe, water_source=water_source)
    if not report.ok:
        first = report.errors[0]
        raise XBarError(
            ErrorCode(first.code)
            if first.code in ErrorCode._value2member_map_
            else ErrorCode.E_SCHEMA,
            first.message,
            exit_code=ExitCode.VALIDATION_ERROR,
            path=first.path,
            hint=first.hint,
            details={"errors": [e.model_dump() for e in report.errors]},
        )

    frames, recipe_cmd, blob = xbloom_adapter.build_load_only_frames(recipe)
    parsed = inspector.assert_safe_frames(
        frames,
        allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
        operation="load",
    )
    decoded = inspector.decode_recipe_blob(blob)
    ratio_byte = int(decoded["ratio_byte"])
    wire_total_ml = int(decoded["wire_total_ml"])
    expected_gate_ml = inspector.firmware_gate_target_ml(ratio_byte, recipe.dose_g)

    compiled = CompiledRecipe(
        recipe_id=recipe.id,
        recipe_hash=canonical_recipe_hash(recipe),
        dose_wire_g=recipe.dose_g,
        grinder_enabled=recipe.grinder.enabled,
        grind_wire_byte=int(decoded["grinder_byte"]),
        rpm_wire_byte=int(decoded["rpm_first_pour"]),
        ratio_byte=ratio_byte,
        wire_total_ml=wire_total_ml,
        expected_gate_ml=expected_gate_ml,
        commit_gate_passed=(wire_total_ml == expected_gate_ml),
        recipe_cmd=recipe_cmd,
        recipe_blob_hex=blob.hex(),
        wire_pours=decoded["pours"],
        validation=report,
    )

    frame_specs: list[FrameSpec] = []
    for idx, (raw, pf) in enumerate(zip(frames, parsed, strict=True)):
        summary = _describe_frame(pf, recipe, decoded)
        frame_specs.append(
            FrameSpec(
                index=idx,
                opcode=pf.opcode,
                name=pf.opcode_name,
                frame_type=pf.frame_type,
                length=len(raw),
                hex=raw.hex(),
                summary=summary,
            )
        )

    plan_hash_input = "|".join(f.hex for f in frame_specs)
    plan_hash = "sha256:" + hashlib.sha256(plan_hash_input.encode("ascii")).hexdigest()[:16]
    plan = CommandPlan(
        operation="load",
        plan_hash=plan_hash,
        recipe_ids=[recipe.id],
        frames=frame_specs,
        contains_start_opcode=any(f.opcode in spec.FORBIDDEN_START_OPCODES for f in frame_specs),
        risk_level="low",
        notes=[
            "Arm-only load plan: CMD_EXECUTE (8002) is strictly excluded.",
            "Confirm physically on xBloom Studio to start grinding and pouring.",
        ],
    )
    return compiled, plan


def _describe_frame(pf: inspector.ParsedFrame, recipe: Recipe, decoded: dict[str, Any]) -> str:
    if pf.opcode == spec.CMD_HANDSHAKE:
        return "Handshake [185, 1]"
    if pf.opcode == spec.CMD_BYPASS_DOSE:
        return f"Bypass=0 mL, dose={recipe.dose_g} g"
    if pf.opcode == spec.CMD_SET_CUP:
        c = spec.DRIPPERS[recipe.dripper]
        return f"Cup={recipe.dripper} ({c.cup_weight_min_g}..{c.cup_weight_max_g} g)"
    if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
        return (
            f"Recipe blob ({len(pf.payload)}B): {len(decoded['pours'])} pours, "
            f"total={decoded['wire_total_ml']} mL, ratio_byte={decoded['ratio_byte']}, "
            f"grind={decoded['grinder_byte']}, rpm={decoded['rpm_first_pour']}"
        )
    return pf.opcode_name


def _is_unambiguous_gate(ratio_byte: int, dose_g: int) -> tuple[bool, int]:
    """Check whether ``(ratio_byte/10)*dose`` in float32 is unambiguous (floor == round-half-up)."""
    prod = inspector.f32(
        inspector.f32(inspector.f32(ratio_byte) / inspector.f32(10.0)) * inspector.f32(dose_g)
    )
    target = int(prod)
    return (target == int(prod + 0.5)), target


def normalize_recipe(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe, list[str]]:
    """Explicitly align pour volumes and ratio to pass the firmware float32 commit gate.

    Picks an unambiguous float32 ratio_byte (where floor == round-half-up so the
    upstream encoder never mutates volumes silently) and redistributes water via
    largest-remainder allocation without mutating the original Recipe object.
    """
    adjustments: list[str] = []
    data = recipe.model_dump()
    dose = recipe.dose_g

    water_limit = (
        spec.WATER_PLUMBED_MAX_ML if water_source == "plumbed" else spec.WATER_TANK_HARD_MAX_ML
    )
    raw_total = sum(p.volume_ml for p in recipe.pours)
    desired_total = min(max(len(recipe.pours), int(round(dose * recipe.ratio))), water_limit)

    # Search ratio_bytes in [50..250] whose float32 product is unambiguous AND
    # matches round(target/dose * 10) so xbloom-py never alters a single mL.
    candidates: list[tuple[int, int, int, int, int]] = []
    for rb in range(int(spec.RATIO_MIN * 10), int(spec.RATIO_MAX * 10) + 1):
        unambiguous, target = _is_unambiguous_gate(rb, dose)
        if not unambiguous or target < len(recipe.pours) or target > water_limit:
            continue
        if target > len(recipe.pours) * spec.POUR_VOLUME_MAX_ML:
            continue
        # Ensure xbloom-py's r0 lookup resolves to this exact rb without shifting target
        r0 = int(round((target / dose) * 10))
        if r0 != rb:
            continue
        exact_div = 0 if (rb * dose) % 10 == 0 else 1
        candidates.append(
            (abs(target - desired_total), abs(target - raw_total), exact_div, rb, target)
        )

    if not candidates:
        raise XBarError(
            ErrorCode.E_GRIND_COMMIT_GATE,
            f"Cannot find unambiguous float32 ratio_byte for dose={dose} g within water limit {water_limit} mL.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    candidates.sort()
    _, _, _, best_ratio_byte, target_ml = candidates[0]

    new_ratio = round(best_ratio_byte / 10.0, 1)
    if abs(new_ratio - recipe.ratio) > 1e-6:
        adjustments.append(f"ratio: {recipe.ratio} -> {new_ratio} (ratio_byte={best_ratio_byte})")
        data["ratio"] = new_ratio

    # Distribute target_ml across pours via largest-remainder method
    orig_vols = [p.volume_ml for p in recipe.pours]
    if sum(orig_vols) != target_ml:
        scale = target_ml / sum(orig_vols)
        exact = [v * scale for v in orig_vols]
        floored = [
            max(spec.POUR_VOLUME_MIN_ML, min(spec.POUR_VOLUME_MAX_ML, math.floor(x))) for x in exact
        ]
        diff = target_ml - sum(floored)
        remainders = sorted(
            range(len(exact)),
            key=lambda i: (exact[i] - math.floor(exact[i]), orig_vols[i]),
            reverse=True,
        )
        idx = 0
        while diff != 0 and idx < len(remainders) * 4:
            i = remainders[idx % len(remainders)]
            if diff > 0 and floored[i] < spec.POUR_VOLUME_MAX_ML:
                floored[i] += 1
                diff -= 1
            elif diff < 0 and floored[i] > spec.POUR_VOLUME_MIN_ML:
                floored[i] -= 1
                diff += 1
            idx += 1

        if sum(floored) != target_ml:
            raise XBarError(
                ErrorCode.E_GRIND_COMMIT_GATE,
                f"Unable to allocate {target_ml} mL across {len(orig_vols)} pours within 1..240 mL per pour.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )

        for i, (old_v, new_v) in enumerate(zip(orig_vols, floored, strict=True)):
            if old_v != new_v:
                data["pours"][i]["volume_ml"] = new_v
                adjustments.append(f"pours[{i}].volume_ml: {old_v} -> {new_v} mL")

    normalized = Recipe.model_validate(data)
    report = validate_recipe(normalized, water_source=water_source)
    if not report.ok:
        raise XBarError(
            ErrorCode.E_GRIND_COMMIT_GATE,
            f"Normalized recipe still failed validation: {report.errors[0].message}",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return normalized, adjustments
