"""Independent pure-Python xBloom Studio wire-frame parser, CRC16 verifier, and safety guard.

Does NOT import ``xbloom-py``! This provides an independent second opinion to
cross-check frames encoded by ``xbloom_adapter.py`` and verify firmware constraints
(including exact IEEE-754 float32 grind-size commit gate and forbidden-opcode guards).
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError

OPCODE_NAMES: dict[int, str] = {
    spec.CMD_HANDSHAKE: "HANDSHAKE",
    spec.CMD_BYPASS_DOSE: "BYPASS_DOSE",
    spec.CMD_SET_CUP: "SET_CUP",
    spec.CMD_RECIPE_GRIND: "RECIPE_GRIND",
    spec.CMD_RECIPE_NO_GRIND: "RECIPE_NO_GRIND",
    spec.CMD_EXECUTE: "EXECUTE_START",
    spec.CMD_BACK_TO_HOME: "BACK_TO_HOME",
    spec.CMD_QUIT_RECIPE: "QUIT_RECIPE",
    spec.CMD_QUIT_BREWER: "QUIT_BREWER",
    spec.CMD_QUIT_GRINDER: "QUIT_GRINDER",
    spec.CMD_QUIT_SCALE: "QUIT_SCALE",
    spec.CMD_MODE_TYPE: "MODE_TYPE",
    spec.CMD_SLOT_RECIPE_SEND: "SLOT_RECIPE_SEND",
    spec.CMD_TARE: "SCALE_TARE",
    spec.CMD_BREW_PAUSE: "BREW_PAUSE",
    spec.CMD_BREW_STOP: "BREW_STOP",
    spec.CMD_BREW_RESUME: "BREW_RESUME",
    4506: "APP_BREWER_START",
    3500: "APP_GRINDER_START",
    4512: "APP_TEA_RECIP_MAKE",
    spec.NOTIFY_MACHINE_INFO: "NOTIFY_MACHINE_INFO",
    spec.NOTIFY_MACHINE_ACTIVITY: "NOTIFY_MACHINE_ACTIVITY",
    spec.NOTIFY_LACK_OF_WATER: "NOTIFY_LACK_OF_WATER",
    spec.NOTIFY_WATER_VOLUME: "NOTIFY_WATER_VOLUME",
    spec.NOTIFY_WEIGHT_2: "NOTIFY_WEIGHT",
    spec.NOTIFY_BLOOM: "NOTIFY_BLOOM",
    spec.NOTIFY_ENJOY: "NOTIFY_ENJOY",
}


def crc16_kermit(data: bytes) -> int:
    """CRC16-Kermit (poly 0x8408, init 0x0000), independent implementation."""
    crc = 0x0000
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return crc & 0xFFFF


def f32(value: float) -> float:
    """Round a Python float to IEEE-754 single precision (firmware math)."""
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def firmware_gate_target_ml(ratio_byte: int, dose_g: int) -> int:
    """Exact firmware float32 grind-size commit gate target volume.

    Firmware evaluates: trunc(f32(f32(ratio_byte) / f32(10.0)) * f32(dose_g)).
    """
    ratio_f = f32(f32(ratio_byte) / f32(10.0))
    return math.trunc(f32(ratio_f * f32(dose_g)))


@dataclass(frozen=True)
class ParsedFrame:
    direction: str  # "outbound" (58 01) or "inbound" (58 02)
    frame_type: int
    opcode: int
    total_len: int
    status_or_subtype: int
    payload: bytes
    crc_actual: int
    crc_expected: int

    @property
    def crc_valid(self) -> bool:
        return self.crc_actual == self.crc_expected

    @property
    def opcode_name(self) -> str:
        return OPCODE_NAMES.get(self.opcode, f"CMD_{self.opcode}")


def parse_frame(raw: bytes) -> ParsedFrame:
    """Parse any 58 01 (outbound) or 58 02 (inbound) xBloom BLE frame."""
    if len(raw) < 12:
        raise ValueError(f"Frame too short ({len(raw)} bytes < 12).")
    if raw[0] != 0x58 or raw[1] not in (0x01, 0x02):
        raise ValueError(f"Invalid frame header: {raw[:2].hex()}")
    direction = "outbound" if raw[1] == 0x01 else "inbound"
    frame_type = raw[2]
    opcode = struct.unpack_from("<H", raw, 3)[0]
    total_len = struct.unpack_from("<I", raw, 5)[0]
    if total_len != len(raw):
        raise ValueError(
            f"Frame length mismatch for opcode {opcode}: header says {total_len}, got {len(raw)}."
        )
    status_or_subtype = raw[9]
    payload = raw[10:-2]
    crc_actual = struct.unpack_from("<H", raw, len(raw) - 2)[0]
    crc_expected = crc16_kermit(raw[:-2])
    return ParsedFrame(
        direction=direction,
        frame_type=frame_type,
        opcode=opcode,
        total_len=total_len,
        status_or_subtype=status_or_subtype,
        payload=payload,
        crc_actual=crc_actual,
        crc_expected=crc_expected,
    )


def build_inbound_frame(opcode: int, payload: bytes = b"", *, status: int = 0x01) -> bytes:
    """Build a valid 58 02 device->host notification/reply frame (used by SimTransport)."""
    total_len = 12 + len(payload)
    body = (
        bytes([0x58, 0x02, 0x07])
        + struct.pack("<H", opcode)
        + struct.pack("<I", total_len)
        + bytes([status & 0xFF])
        + payload
    )
    crc = crc16_kermit(body)
    return body + struct.pack("<H", crc)


def decode_recipe_blob(blob: bytes) -> dict[str, Any]:
    """Independently decode a raw xBloom Studio recipe blob into logical pours & metadata.

    Blob format:
      [len_byte (1B)] [4-byte blocks...] [grinder_byte (1B)] [ratio_byte (1B)]
    Each logical pour is:
      1+ SubStep blocks: [vol (1..127), temp_wire, pattern_wire, vib_flags]
      1  Timing block:   [(-pause_s)&0xFF (0 or >=197), 0x00, rpm_or_0, flow_x10]
    Note: pause=0 encodes as byte 0x00 (distinct from SubStep vol>=1).
    """
    if len(blob) < 7:
        raise ValueError(f"Recipe blob too short ({len(blob)} bytes).")
    data_len = blob[0]
    expected_total = 1 + data_len + 2
    if len(blob) != expected_total:
        raise ValueError(
            f"Recipe blob length mismatch: len_byte={data_len} expects {expected_total} bytes, got {len(blob)}."
        )
    if data_len % 4 != 0:
        raise ValueError(f"Recipe blob body length {data_len} is not a multiple of 4.")

    body = blob[1 : 1 + data_len]
    grinder_byte = blob[-2]
    ratio_byte = blob[-1]

    pours: list[dict[str, Any]] = []
    chunk_vols: list[int] = []
    pending_chunks: list[tuple[int, int, int, int]] = []

    for offset in range(0, data_len, 4):
        b0, b1, b2, b3 = body[offset : offset + 4]
        # Timing block identifier:
        # b1 == 0x00 AND (b0 == 0 or b0 >= 197 representing -59..-1) AND b3 in 30..35 (or >=10)
        # Whereas SubStep has b0 in 1..127 and b1 in {20, 40..95, 98} (never 0!).
        is_timing = (b1 == 0) and (b0 == 0 or b0 >= 197)
        if not is_timing:
            if not (1 <= b0 <= spec.POUR_WIRE_CHUNK_MAX_ML):
                raise ValueError(f"SubStep volume chunk out of 1..127 range: {b0}")
            pending_chunks.append((b0, b1, b2, b3))
            chunk_vols.append(b0)
        else:
            if not pending_chunks:
                raise ValueError(
                    f"Timing block at offset {offset} without preceding SubStep block."
                )
            total_vol = sum(c[0] for c in pending_chunks)
            temp_wire = pending_chunks[0][1]
            pattern_wire = pending_chunks[0][2]
            vib = pending_chunks[0][3]
            for c in pending_chunks[1:]:
                if (c[1], c[2], c[3]) != (temp_wire, pattern_wire, vib):
                    raise ValueError("Inconsistent metadata across split SubStep chunks.")

            pause_s = 0 if b0 == 0 else (256 - b0)
            rpm = b2
            flow_ml_s = round(b3 / 10.0, 1)
            pours.append(
                {
                    "volume_ml": total_vol,
                    "chunks_ml": [c[0] for c in pending_chunks],
                    "temp_wire": temp_wire,
                    "temperature": spec.wire_to_temperature_label(temp_wire),
                    "pattern_wire": pattern_wire,
                    "pattern": spec.PATTERN_WIRE_TO_NAME.get(
                        pattern_wire, f"unknown_{pattern_wire}"
                    ),
                    "agitate_before": bool(vib & 1),
                    "agitate_after": bool(vib & 2),
                    "pause_s": pause_s,
                    "rpm": rpm,
                    "flow_ml_s": flow_ml_s,
                }
            )
            pending_chunks = []

    if pending_chunks:
        raise ValueError("Trailing SubStep block without closing Timing block.")

    wire_total_ml = sum(chunk_vols)
    return {
        "pours": pours,
        "chunk_volumes_ml": chunk_vols,
        "wire_total_ml": wire_total_ml,
        "grinder_byte": grinder_byte,
        "ratio_byte": ratio_byte,
        "rpm_first_pour": pours[0]["rpm"] if pours else 0,
    }


def assert_safe_frames(
    frames: list[bytes],
    *,
    allowed_opcodes: frozenset[int],
    operation: str,
) -> list[ParsedFrame]:
    """Final byte-level safety firewall executed before any frame hits a transport.

    Parses every raw frame, checks CRC16, rejects ANY forbidden start/execute opcode,
    and rejects ANY opcode outside ``allowed_opcodes``.
    """
    parsed_list: list[ParsedFrame] = []
    for idx, raw in enumerate(frames):
        parsed = parse_frame(raw)
        if not parsed.crc_valid:
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                f"Frame #{idx} ({parsed.opcode_name}) has invalid CRC16.",
                exit_code=ExitCode.INTERNAL_ERROR,
            )
        if parsed.opcode in spec.FORBIDDEN_START_OPCODES:
            raise XBarError(
                ErrorCode.E_SAFETY_FORBIDDEN_OPCODE,
                f"Blocked forbidden start/execute opcode {parsed.opcode} ({parsed.opcode_name}) in '{operation}' plan.",
                exit_code=ExitCode.SAFETY_REJECTED,
                hint="Load and preset plans are strictly arm-only and must never emit hot-water start commands.",
            )
        if parsed.opcode not in allowed_opcodes:
            raise XBarError(
                ErrorCode.E_SAFETY_FORBIDDEN_OPCODE,
                f"Unexpected opcode {parsed.opcode} ({parsed.opcode_name}) is not permitted for operation '{operation}'.",
                exit_code=ExitCode.SAFETY_REJECTED,
            )
        parsed_list.append(parsed)
    return parsed_list
