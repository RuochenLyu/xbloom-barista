"""4-layer deterministic offline validator + exact bounded normalizer for xBloom Studio recipes.

Layers:
  L1_SCHEMA   : Strict YAML (duplicate-key check) + Pydantic v2 schema validation
  L2_RECIPE   : Dripper dose range, pour count recommendations, bypass guard, ratio/water consistency
  L3_HARDWARE : Tank 500 mL hard cap, discrete temperature domain, flow/pause/grind/RPM bounds
  L4_WIRE     : Encode via xbloom_adapter -> independently decode via inspector -> verify
                exact field-by-field round-trip (pours, temp, pattern, flow, pause, agitation,
                non-first-pour RPM==0, 8102 dose, 8104 cup weights, 8001/8004 opcode, ratio_byte)
                AND exact firmware float32 grind-size commit gate.

``validate_recipe`` NEVER mutates the input recipe. Use ``normalize_recipe`` explicitly
to compute an adjusted candidate recipe with a human-readable diff.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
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
    SlotName,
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


def struct_unpack_3_u32(payload: bytes) -> tuple[int, int, int]:
    if len(payload) != 12:
        raise ValueError(f"Expected 12-byte 8102 payload, got {len(payload)} bytes.")
    return struct.unpack("<III", payload)


def verify_decoded_blob_matches_recipe(
    recipe: Recipe,
    decoded: dict[str, Any],
    *,
    expected_ratio_byte: int | None = None,
) -> list[ValidationIssue]:
    """Independently cross-check EVERY decoded recipe blob field against the domain Recipe."""
    issues: list[ValidationIssue] = []

    ratio_byte = int(decoded["ratio_byte"])
    wire_total_ml = int(decoded["wire_total_ml"])
    expected_gate_ml = inspector.firmware_gate_target_ml(ratio_byte, recipe.dose_g)

    declared_ratio_byte = (
        expected_ratio_byte if expected_ratio_byte is not None else round(recipe.ratio * 10)
    )
    if ratio_byte != declared_ratio_byte:
        issues.append(
            ValidationIssue(
                severity="error",
                layer="L4_WIRE",
                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                path="ratio",
                message=(
                    f"Encoded ratio_byte={ratio_byte} (1:{ratio_byte / 10:.1f}) does not match "
                    f"declared ratio {recipe.ratio} (expected ratio_byte={declared_ratio_byte})."
                ),
                expected=declared_ratio_byte,
                actual=ratio_byte,
                hint="Run `xbar recipe normalize` to align ratio and pour volumes explicitly.",
            )
        )

    if wire_total_ml != expected_gate_ml:
        issues.append(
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

    wire_pours = decoded["pours"]
    if len(wire_pours) != len(recipe.pours):
        issues.append(
            ValidationIssue(
                severity="error",
                layer="L4_WIRE",
                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                path="pours",
                message=f"Encoded pour count {len(wire_pours)} != recipe pour count {len(recipe.pours)}.",
            )
        )
    else:
        expected_rpm_first = int(recipe.grinder.rpm or 0) if recipe.grinder.enabled else 0
        for idx, (orig, dec) in enumerate(zip(recipe.pours, wire_pours, strict=True)):
            if dec["volume_ml"] != orig.volume_ml:
                issues.append(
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
                issues.append(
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
                issues.append(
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
                issues.append(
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
                issues.append(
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
            if dec["agitate_before"] != orig.agitate_before:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path=f"pours[{idx}].agitate_before",
                        message=f"agitate_before wire flag mismatch on pour #{idx + 1}.",
                        expected=orig.agitate_before,
                        actual=dec["agitate_before"],
                    )
                )
            if dec["agitate_after"] != orig.agitate_after:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path=f"pours[{idx}].agitate_after",
                        message=f"agitate_after wire flag mismatch on pour #{idx + 1}.",
                        expected=orig.agitate_after,
                        actual=dec["agitate_after"],
                    )
                )
            expected_pour_rpm = expected_rpm_first if idx == 0 else 0
            if dec["rpm"] != expected_pour_rpm:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path=f"pours[{idx}].rpm",
                        message=f"Pour #{idx + 1} RPM byte mismatch: expected {expected_pour_rpm}, got {dec['rpm']}.",
                        expected=expected_pour_rpm,
                        actual=dec["rpm"],
                    )
                )

    expected_grind = int(recipe.grinder.size or 0) if recipe.grinder.enabled else 0
    if decoded["grinder_byte"] != expected_grind:
        issues.append(
            ValidationIssue(
                severity="error",
                layer="L4_WIRE",
                code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                path="grinder.size",
                message=f"Grinder byte mismatch: expected {expected_grind}, got {decoded['grinder_byte']}.",
            )
        )

    return issues


def verify_slot_frame_matches_recipe(
    raw_frame: bytes,
    slot_name: SlotName,
    recipe: Recipe,
    *,
    scale_on: bool,
) -> dict[str, Any]:
    """Independently verify a 11510 preset slot frame (header, CRC, slot idx, scale flag, embedded blob)."""
    parsed = inspector.assert_safe_frames(
        [raw_frame],
        allowed_opcodes=frozenset({spec.CMD_SLOT_RECIPE_SEND}),
        operation="preset_sync",
    )[0]
    decoded_slot = inspector.decode_slot_write_payload(parsed.payload)
    expected_idx = spec.SLOT_INDEX[slot_name]
    if decoded_slot["slot_index"] != expected_idx:
        raise XBarError(
            ErrorCode.E_WIRE_ROUNDTRIP,
            f"Slot {slot_name} index mismatch: expected {expected_idx}, got {decoded_slot['slot_index']}.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    if decoded_slot["scale_on"] != scale_on:
        raise XBarError(
            ErrorCode.E_WIRE_ROUNDTRIP,
            f"Slot {slot_name} scale flag mismatch: expected {scale_on}, got {decoded_slot['scale_on']}.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    expected_grinder_on = bool(recipe.grinder.enabled and recipe.grinder.size)
    if decoded_slot["grinder_on"] != expected_grinder_on:
        raise XBarError(
            ErrorCode.E_WIRE_ROUNDTRIP,
            f"Slot {slot_name} grinder flag mismatch: expected {expected_grinder_on}, got {decoded_slot['grinder_on']} (flags=0x{decoded_slot['flags']:02x}).",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    blob_issues = verify_decoded_blob_matches_recipe(recipe, decoded_slot["recipe"])
    if blob_issues:
        first = blob_issues[0]
        raise XBarError(
            ErrorCode.E_WIRE_ROUNDTRIP,
            f"Slot {slot_name} embedded recipe blob mismatch: {first.message}",
            exit_code=ExitCode.VALIDATION_ERROR,
            path=first.path,
            details={"errors": [e.model_dump() for e in blob_issues]},
        )
    return decoded_slot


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
            if "temperature" in loc.lower():
                code = ErrorCode.E_TEMP_DOMAIN.value
            elif loc.lower() == "bypass_ml":
                code = ErrorCode.E_BYPASS_UNSUPPORTED.value
            else:
                code = ErrorCode.E_SCHEMA.value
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
                message="bypass_ml > 0 is disabled because 8102 bypass encoding is unverified.",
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
    water_limit = spec.effective_water_limit_ml(water_source)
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
    declared_ratio_byte = round(recipe.ratio * 10)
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

    # --- L4: Independent Full-Field Wire Round-Trip Check ---
    commit_gate_passed = False
    ratio_byte: int | None = None
    wire_total_ml: int | None = None
    expected_gate_ml: int | None = None

    if not errors:
        try:
            frames, recipe_cmd, blob = xbloom_adapter.build_load_only_frames(recipe)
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

            # Cross-check recipe command opcode matches grinder.enabled
            expected_cmd = (
                spec.CMD_RECIPE_GRIND if recipe.grinder.enabled else spec.CMD_RECIPE_NO_GRIND
            )
            if recipe_cmd != expected_cmd:
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="grinder.enabled",
                        message=f"Recipe opcode mismatch: expected {expected_cmd}, got {recipe_cmd}.",
                    )
                )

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

            # Cross-check 8104 cup weight range matches dripper spec
            cup_frame = next(f for f in parsed_frames if f.opcode == spec.CMD_SET_CUP)
            wire_max_g, wire_min_g = inspector.decode_cup_range_payload(cup_frame.payload)
            if not (
                math.isclose(wire_max_g, dripper_spec.cup_weight_max_g, rel_tol=1e-4)
                and math.isclose(wire_min_g, dripper_spec.cup_weight_min_g, rel_tol=1e-4)
            ):
                errors.append(
                    ValidationIssue(
                        severity="error",
                        layer="L4_WIRE",
                        code=ErrorCode.E_WIRE_ROUNDTRIP.value,
                        path="dripper",
                        message=(
                            f"8104 cup range mismatch: expected ({dripper_spec.cup_weight_max_g}, "
                            f"{dripper_spec.cup_weight_min_g}), got ({wire_max_g}, {wire_min_g})."
                        ),
                    )
                )

            # Full field-by-field blob round-trip verification
            errors.extend(
                verify_decoded_blob_matches_recipe(
                    recipe, decoded, expected_ratio_byte=declared_ratio_byte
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


def compile_recipe(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
) -> tuple[CompiledRecipe, CommandPlan]:
    """Validate and compile a Recipe into a Verified CompiledRecipe + immutable arm-only CommandPlan."""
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


def allocate_pour_volumes(
    weights: list[int | float],
    target_ml: int,
    *,
    min_ml: int = spec.POUR_VOLUME_MIN_ML,
    max_ml: int = spec.POUR_VOLUME_MAX_ML,
) -> list[int]:
    """Exact bounded proportional allocation (water-filling + largest remainder).

    Guarantees an exact solution whenever ``len(weights) * min_ml <= target_ml <= len(weights) * max_ml``.
    """
    n = len(weights)
    if n == 0:
        raise ValueError("Cannot allocate volumes across 0 pours.")
    if target_ml < n * min_ml or target_ml > n * max_ml:
        raise XBarError(
            ErrorCode.E_GRIND_COMMIT_GATE,
            f"Cannot allocate {target_ml} mL across {n} pours within [{min_ml}, {max_ml}] mL per pour.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Increase pour count or reduce total water volume.",
        )

    pos_weights = [max(float(w), 1e-6) for w in weights]
    fixed: dict[int, int] = {}
    remaining_target = target_ml

    # Iteratively lock any pours that hit min_ml or max_ml bounds
    while True:
        active = [i for i in range(n) if i not in fixed]
        if not active:
            break
        w_sum = sum(pos_weights[i] for i in active)
        exact = {i: remaining_target * pos_weights[i] / w_sum for i in active}
        newly_fixed = False
        for i in active:
            if exact[i] >= max_ml:
                fixed[i] = max_ml
                remaining_target -= max_ml
                newly_fixed = True
            elif exact[i] <= min_ml:
                fixed[i] = min_ml
                remaining_target -= min_ml
                newly_fixed = True
        if not newly_fixed:
            floored = {i: math.floor(exact[i]) for i in active}
            deficit = remaining_target - sum(floored.values())
            order = sorted(
                active,
                key=lambda idx: (exact[idx] - floored[idx], pos_weights[idx]),
                reverse=True,
            )
            for idx in order[:deficit]:
                floored[idx] += 1
            for i in active:
                fixed[i] = floored[i]
            break

    result = [fixed[i] for i in range(n)]
    assert sum(result) == target_ml
    return result


def physical_recipe_hash(recipe: Recipe) -> str:
    """Stable hash of BLE machine wire actions only (excludes id/name/notes/tags/i18n/provenance/ice_g).

    Server ice (`ice_g`) is never sent over BLE, so excluding it ensures toggling ice alone
    cannot bypass duplicate-start protection for identical machine grind/pour wire frames.
    """
    payload = {
        "dripper": recipe.dripper,
        "dose_g": int(recipe.dose_g),
        "ratio_x10": round(float(recipe.ratio) * 10),
        "grinder": {
            "enabled": bool(recipe.grinder.enabled),
            "size": int(recipe.grinder.size or 0) if recipe.grinder.enabled else 0,
            "rpm": int(recipe.grinder.rpm or 0) if recipe.grinder.enabled else 0,
        },
        "pours": [
            {
                "volume_ml": int(p.volume_ml),
                "temperature": p.temperature,
                "flow_x10": round(float(p.flow_ml_s) * 10),
                "pattern": p.pattern,
                "pause_s": int(p.pause_s),
                "agitate_before": bool(p.agitate_before),
                "agitate_after": bool(p.agitate_after),
            }
            for p in recipe.pours
        ],
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return "phys:v1:" + hashlib.sha256(blob).hexdigest()[:16]


def _surgical_adjust_pours(
    volumes: list[int],
    delta_ml: int,
    *,
    locked_indices: set[int] | None = None,
    min_ml: int = spec.POUR_VOLUME_MIN_ML,
    max_ml: int = spec.POUR_VOLUME_MAX_ML,
) -> list[int] | None:
    """Apply a small ``delta_ml`` across non-first, non-locked pours with spare capacity.

    Prefers the largest adjustable pour (tie-break: later pour). Never touches pour 0 (bloom)
    or indices explicitly locked by user/LLM ``at`` overrides. Returns ``None`` if impossible.
    """
    if delta_ml == 0:
        return list(volumes)
    locked = set(locked_indices or set())
    locked.add(0)  # Never silently mutate bloom volume
    adjustable = [i for i in range(len(volumes)) if i not in locked]
    if not adjustable:
        return None

    out = list(volumes)
    remaining = delta_ml
    step = 1 if remaining > 0 else -1
    # Prefer largest volume first, tie-breaking to later pour index
    order = sorted(adjustable, key=lambda idx: (out[idx], idx), reverse=True)
    for _ in range(abs(remaining)):
        placed = False
        for idx in order:
            cand = out[idx] + step
            if min_ml <= cand <= max_ml:
                out[idx] = cand
                placed = True
                break
        if not placed:
            return None
        order = sorted(adjustable, key=lambda idx: (out[idx], idx), reverse=True)
    return out


def _valid_gate_candidates(
    dose: int,
    pour_count: int,
    *,
    water_source: WaterSource = "tank",
) -> list[tuple[int, int]]:
    """Return all ``(ratio_byte, target_ml)`` pairs that pass unambiguous float32 gate & water caps."""
    water_limit = spec.effective_water_limit_ml(water_source)
    max_possible = min(water_limit, pour_count * spec.POUR_VOLUME_MAX_ML)
    out: list[tuple[int, int]] = []
    for rb in range(int(spec.RATIO_MIN * 10), int(spec.RATIO_MAX * 10) + 1):
        unambiguous, target = _is_unambiguous_gate(rb, dose)
        if not unambiguous or target < pour_count or target > max_possible:
            continue
        if round((target / dose) * 10) != rb:
            continue
        out.append((rb, target))
    return out


def solve_commit_gate_alignment(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
    ratio_explicit: bool = False,
    pours_explicit: bool = False,
    locked_pour_indices: set[int] | None = None,
    max_shift_ml: int = 2,
) -> tuple[Recipe, list[str]]:
    """Surgically align a candidate Recipe onto the firmware float32 commit gate without silent distortion.

    Rules:
    - If exact recipe already passes L1-L4 + commit gate, return untouched.
    - When ``ratio_explicit`` is True, lock that ratio_byte (fail cleanly if unencodable or > ``max_shift_ml`` away).
    - When ``pours_explicit`` is True and ``ratio_explicit`` is False, infer a matching ratio_byte
      within ``±max_shift_ml`` using non-first, non-locked pour shift only.
    - When neither is locked (e.g. inherited ratio after scaling), search within ``±max_shift_ml`` of
      planned total water.
    - On conflict or unsolvable gap (> ``max_shift_ml``), raise ``E_RECIPE_INCONSISTENT`` with up to
      two verified compilable fix proposals (``keep_pours`` and ``keep_ratio``).
    """
    orig_report = validate_recipe(recipe, water_source=water_source)
    if orig_report.ok:
        return recipe, []

    # Non-gate/non-water-sum hard errors (e.g., temp domain, water tank >500mL, grind range) fail immediately
    gate_codes = {ErrorCode.E_GRIND_COMMIT_GATE.value, ErrorCode.E_WIRE_ROUNDTRIP.value}
    non_gate_errors = [e for e in orig_report.errors if e.code not in gate_codes]
    if non_gate_errors:
        first = non_gate_errors[0]
        raise XBarError(
            ErrorCode(first.code)
            if first.code in ErrorCode._value2member_map_
            else ErrorCode.E_SCHEMA,
            first.message,
            exit_code=ExitCode.VALIDATION_ERROR,
            path=first.path,
            hint=first.hint,
            details={"errors": [e.model_dump() for e in orig_report.errors]},
        )

    dose = recipe.dose_g
    orig_vols = [p.volume_ml for p in recipe.pours]
    orig_total = sum(orig_vols)
    water_limit = spec.effective_water_limit_ml(water_source)
    valid_gates = _valid_gate_candidates(dose, len(orig_vols), water_source=water_source)
    req_rb = round(recipe.ratio * 10)

    def _try_candidate(
        rb: int, target_ml: int, *, allow_redistribute: bool = False
    ) -> tuple[Recipe, list[str]] | None:
        delta = target_ml - orig_total
        if not allow_redistribute and abs(delta) > max_shift_ml:
            return None
        if allow_redistribute:
            locked = set(locked_pour_indices or set())
            if locked:
                unlocked = [i for i in range(len(orig_vols)) if i not in locked]
                locked_sum = sum(orig_vols[i] for i in locked)
                rem = target_ml - locked_sum
                if not unlocked or rem < len(unlocked) * spec.POUR_VOLUME_MIN_ML:
                    return None
                if rem > len(unlocked) * spec.POUR_VOLUME_MAX_ML:
                    return None
                alloc_u = allocate_pour_volumes([orig_vols[i] for i in unlocked], rem)
                new_vols = list(orig_vols)
                for idx_u, vol_u in zip(unlocked, alloc_u, strict=True):
                    new_vols[idx_u] = vol_u
            else:
                new_vols = allocate_pour_volumes(orig_vols, target_ml)
        else:
            adj_vols = _surgical_adjust_pours(orig_vols, delta, locked_indices=locked_pour_indices)
            if adj_vols is None:
                return None
            new_vols = adj_vols
        data = recipe.model_dump()
        new_ratio = round(rb / 10.0, 1)
        data["ratio"] = new_ratio
        adjs: list[str] = []
        if abs(new_ratio - recipe.ratio) > 1e-6:
            adjs.append(f"ratio: {recipe.ratio} -> {new_ratio}")
        for i, (old_v, new_v) in enumerate(zip(orig_vols, new_vols, strict=True)):
            if old_v != new_v:
                data["pours"][i]["volume_ml"] = new_v
                adjs.append(f"pours[{i}].volume_ml: {old_v} -> {new_v} mL")
        cand = Recipe.model_validate(data)
        if validate_recipe(cand, water_source=water_source).ok:
            return cand, adjs
        return None

    # 1. Try within ±max_shift_ml according to explicit locks.
    # If BOTH ratio AND pours were explicitly specified and conflict (orig_report.ok was False),
    # reject loudly with verified fixes instead of silently mutating either constraint!
    if ratio_explicit and not pours_explicit:
        exact_gate = [g for g in valid_gates if g[0] == req_rb]
        if exact_gate:
            rb, target_ml = exact_gate[0]
            solved = _try_candidate(rb, target_ml, allow_redistribute=False)
            if solved is not None:
                return solved
    elif not ratio_explicit:
        # Search valid gates ordered by closeness to current pour total (and ratio if close)
        ordered = sorted(
            valid_gates,
            key=lambda g: (abs(g[1] - orig_total), abs(g[0] - req_rb), (g[0] * dose) % 10 != 0),
        )
        for rb, target_ml in ordered:
            if abs(target_ml - orig_total) > max_shift_ml:
                break
            solved = _try_candidate(rb, target_ml, allow_redistribute=False)
            if solved is not None:
                return solved

    # 2. Build up to two verified compilable fix suggestions instead of silently distorting the recipe
    fixes: dict[str, Any] = {}
    # Fix A: keep_pours (nearest valid ratio_byte to current pour total; respects locked pours)
    by_pours = sorted(valid_gates, key=lambda g: (abs(g[1] - orig_total), abs(g[0] - req_rb)))
    for rb, target_ml in by_pours[:6]:
        delta = target_ml - orig_total
        cand_vols = _surgical_adjust_pours(orig_vols, delta, locked_indices=locked_pour_indices)
        if cand_vols is None:
            if locked_pour_indices:
                continue
            cand_vols = allocate_pour_volumes(orig_vols, target_ml)
        data = recipe.model_dump()
        data["ratio"] = round(rb / 10.0, 1)
        for i, v in enumerate(cand_vols):
            data["pours"][i]["volume_ml"] = v
        cand = Recipe.model_validate(data)
        if validate_recipe(cand, water_source=water_source).ok:
            fix_a: dict[str, Any] = {
                "ratio": cand.ratio,
                "total_water_ml": sum(cand_vols),
                "pours_ml": cand_vols,
            }
            if delta != 0:
                fix_a["adjusted_ml"] = delta
            fixes["keep_pours"] = fix_a
            break

    # Fix B: keep_ratio (nearest valid ratio_byte to requested ratio, scaling unlocked pours)
    desired_ml = min(max(len(orig_vols), round(dose * recipe.ratio)), water_limit)
    by_ratio = sorted(valid_gates, key=lambda g: (abs(g[0] - req_rb), abs(g[1] - desired_ml)))
    for rb, target_ml in by_ratio[:6]:
        solved_r = _try_candidate(rb, target_ml, allow_redistribute=True)
        if solved_r is not None:
            cand_r, _ = solved_r
            fixes["keep_ratio"] = {
                "ratio": cand_r.ratio,
                "total_water_ml": cand_r.total_pour_water_ml,
                "pours_ml": [p.volume_ml for p in cand_r.pours],
            }
            break

    raise XBarError(
        ErrorCode.E_RECIPE_INCONSISTENT,
        (
            f"Pour total ({orig_total} mL) and ratio (1:{recipe.ratio:g} for {dose}g) cannot align "
            f"onto the firmware float32 commit gate within ±{max_shift_ml} mL."
        ),
        exit_code=ExitCode.VALIDATION_ERROR,
        hint="Pick one of the verified fixes in `details.fixes` (`keep_pours` or `keep_ratio`) and retry.",
        details={
            "dose_g": dose,
            "requested_ratio": recipe.ratio,
            "pour_total_ml": orig_total,
            "max_shift_ml": max_shift_ml,
            "fixes": fixes,
        },
    )


def normalize_recipe(
    recipe: Recipe,
    *,
    water_source: WaterSource = "tank",
) -> tuple[Recipe, list[str]]:
    """Explicitly align pour volumes and ratio to pass the firmware float32 commit gate.

    Picks an unambiguous float32 ratio_byte (where floor == round-half-up so the
    upstream encoder never mutates volumes silently) and redistributes water via
    exact bounded largest-remainder allocation without mutating the original Recipe object.
    """
    adjustments: list[str] = []
    data = recipe.model_dump()
    dose = recipe.dose_g

    water_limit = spec.effective_water_limit_ml(water_source)
    raw_total = sum(p.volume_ml for p in recipe.pours)
    desired_total = min(max(len(recipe.pours), round(dose * recipe.ratio)), water_limit)

    candidates: list[tuple[int, int, int, int, int]] = []
    for rb in range(int(spec.RATIO_MIN * 10), int(spec.RATIO_MAX * 10) + 1):
        unambiguous, target = _is_unambiguous_gate(rb, dose)
        if not unambiguous or target < len(recipe.pours) or target > water_limit:
            continue
        if target > len(recipe.pours) * spec.POUR_VOLUME_MAX_ML:
            continue
        r0 = round((target / dose) * 10)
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

    orig_vols = [p.volume_ml for p in recipe.pours]
    if sum(orig_vols) != target_ml:
        allocated = allocate_pour_volumes(orig_vols, target_ml)
        for i, (old_v, new_v) in enumerate(zip(orig_vols, allocated, strict=True)):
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
