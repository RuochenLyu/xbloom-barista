"""Protocol adapter isolating all ``xbloom-py`` protocol imports in one place.

Safety note:
``xbloom.ble.build_brew_frames()`` appends CMD_EXECUTE (8002) at the end.
This adapter NEVER calls ``build_brew_frames()`` for loading; it constructs the
four arm-only frames explicitly (`8100`, `8102`, `8104`, `8001/8004`) and verifies
every outgoing frame through ``protocol.inspector.assert_safe_frames``.
"""

from __future__ import annotations

import struct
from typing import Any

from xbloom import ble as _xb_ble

from ..domain import spec
from ..domain.models import Recipe, SlotName
from . import inspector


def recipe_to_upstream_dict(recipe: Recipe) -> dict[str, Any]:
    """Convert our strict domain Recipe to the dict shape consumed by xbloom-py."""
    cup_spec = spec.DRIPPERS[recipe.dripper]
    pours = [
        {
            "volume_ml": p.volume_ml,
            "temperature_c": p.wire_temperature,
            "pattern": spec.PATTERN_NAME_TO_API[p.pattern],
            "flow_rate": p.flow_ml_s,
            "pause_s": p.pause_s,
            "agitate_before": 1 if p.agitate_before else 2,
            "agitate_after": 1 if p.agitate_after else 2,
        }
        for p in recipe.pours
    ]
    return {
        "name": recipe.name,
        "dose_g": recipe.dose_g,
        "grinder_size": recipe.grinder.size if recipe.grinder.enabled else 0,
        "grinder_size_enabled": 1 if recipe.grinder.enabled else 0,
        "rpm": recipe.grinder.rpm if recipe.grinder.enabled else 0,
        "cup_type": cup_spec.api_cup_type,
        "pours": pours,
    }


def encode_recipe_blob(recipe: Recipe) -> bytes:
    """Encode a recipe blob via xbloom-py without altering safety boundaries."""
    upstream = recipe_to_upstream_dict(recipe)
    use_grinder = bool(recipe.grinder.enabled and recipe.grinder.size)
    return _xb_ble.encode_recipe_blob(
        upstream["pours"],
        grinder_size=int(recipe.grinder.size or 0) if use_grinder else 0,
        dose_g=float(recipe.dose_g),
        rpm=int(recipe.grinder.rpm or 0) if use_grinder else 0,
    )


def build_handshake_frame() -> bytes:
    return _xb_ble.packet_handshake()


def build_bypass_dose_frame(dose_g: int, *, bypass_ml: int = 0) -> bytes:
    if bypass_ml != 0:
        raise ValueError("Bypass water is unsupported in v0.1; bypass_ml must be 0.")
    return _xb_ble._build_frame(spec.CMD_BYPASS_DOSE, [0, 0, int(dose_g)])


def build_cup_range_frame(dripper: str) -> bytes:
    cup_spec = spec.DRIPPERS[dripper]
    max_bits = struct.unpack("<I", struct.pack("<f", float(cup_spec.cup_weight_max_g)))[0]
    min_bits = struct.unpack("<I", struct.pack("<f", float(cup_spec.cup_weight_min_g)))[0]
    return _xb_ble._build_frame(spec.CMD_SET_CUP, [max_bits, min_bits])


def build_recipe_frame(recipe: Recipe, blob: bytes | None = None) -> tuple[int, bytes, bytes]:
    """Return ``(opcode, blob, frame)`` for 8001 (grind) or 8004 (no grind)."""
    raw_blob = blob if blob is not None else encode_recipe_blob(recipe)
    use_grinder = bool(recipe.grinder.enabled and recipe.grinder.size)
    opcode = spec.CMD_RECIPE_GRIND if use_grinder else spec.CMD_RECIPE_NO_GRIND
    frame = _xb_ble._build_frame(opcode, raw_bytes=raw_blob)
    return opcode, raw_blob, frame


def build_load_only_frames(recipe: Recipe) -> tuple[list[bytes], int, bytes]:
    """Build the 4 arm-only BLE frames (`8100`, `8102`, `8104`, `8001/8004`).

    Explicitly omits CMD_EXECUTE (`8002`) and runs the byte-level safety firewall.
    """
    f_handshake = build_handshake_frame()
    f_bypass = build_bypass_dose_frame(recipe.dose_g, bypass_ml=recipe.bypass_ml)
    f_cup = build_cup_range_frame(recipe.dripper)
    opcode, blob, f_recipe = build_recipe_frame(recipe)
    frames = [f_handshake, f_bypass, f_cup, f_recipe]
    inspector.assert_safe_frames(
        frames,
        allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
        operation="load",
    )
    return frames, opcode, blob


def build_slot_write_frame(slot: SlotName, recipe: Recipe, *, scale_on: bool = True) -> bytes:
    upstream = recipe_to_upstream_dict(recipe)
    frame = _xb_ble.packet_slot_write(spec.SLOT_INDEX[slot], upstream, scale_on=scale_on)
    inspector.assert_safe_frames(
        [frame],
        allowed_opcodes=spec.ALLOWED_PRESET_OPCODES,
        operation="preset_sync",
    )
    return frame


def build_mode_frame(mode: str) -> bytes:
    return _xb_ble.packet_mode(mode)


def build_back_to_home_frame() -> bytes:
    return _xb_ble.packet_back_to_home()


def build_quit_recipe_frame() -> bytes:
    return _xb_ble.packet_quit_recipe()


def build_cancel_brew_frame() -> bytes:
    return _xb_ble._build_frame(spec.CMD_BREW_STOP)


def build_execute_frame() -> bytes:
    """Build CMD_EXECUTE (8002, 12B) — ONLY valid for explicit opt-in ``brew_start``."""
    frame = _xb_ble._build_frame(spec.CMD_EXECUTE)
    inspector.assert_safe_frames(
        [frame],
        allowed_opcodes=spec.ALLOWED_START_OPCODES,
        operation="brew_start",
    )
    return frame


def create_notification_assembler() -> _xb_ble.NotificationAssembler:
    return _xb_ble.NotificationAssembler()


def decode_notification(frame: bytes) -> dict[str, Any] | None:
    return _xb_ble.decode_notification(frame)


def frame_command_code(frame: bytes) -> int | None:
    return _xb_ble.frame_command_code(frame)


def reply_refusal(frame: bytes) -> str | None:
    return _xb_ble.reply_refusal(frame)


def refusal_code(frame: bytes) -> int | None:
    return _xb_ble.refusal_code(frame)
