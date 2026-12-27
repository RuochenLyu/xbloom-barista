"""Single source of truth for xBloom Studio (J15) hardware constraints and protocol maps.

Every numeric range, enum mapping, and safety opcode list lives here so the
validator, independent wire inspector, hostile simulator, and generated docs
never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# BLE GATT constants (xBloom Studio J15)
# ---------------------------------------------------------------------------
BLE_SERVICE_UUID = "0000e0ff-3c17-d293-8e48-14fe2e4da212"
BLE_FFE1_WRITE_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
BLE_FFE2_NOTIFY_UUID = "0000ffe2-0000-1000-8000-00805f9b34fb"
BLE_DEVICE_NAME_PREFIX = "XBLOOM"

# Outbound / inbound frame headers
OUTBOUND_HEADER = b"\x58\x01"
INBOUND_HEADER = b"\x58\x02"
HANDSHAKE_PAYLOAD_INTS = (185, 1)

# ---------------------------------------------------------------------------
# Protocol command opcodes (decimal)
# ---------------------------------------------------------------------------
CMD_HANDSHAKE = 8100
CMD_BYPASS_DOSE = 8102
CMD_SET_CUP = 8104
CMD_RECIPE_GRIND = 8001
CMD_RECIPE_NO_GRIND = 8004
CMD_EXECUTE = 8002
CMD_BACK_TO_HOME = 8022
CMD_QUIT_RECIPE = 8017
CMD_QUIT_BREWER = 8013
CMD_QUIT_GRINDER = 8012
CMD_QUIT_SCALE = 8014
CMD_MODE_TYPE = 11511
CMD_SLOT_RECIPE_SEND = 11510
CMD_TARE = 8500
CMD_BREW_PAUSE = 40518
CMD_BREW_STOP = 40519
CMD_BREW_RESUME = 40524

# Opcodes permanently forbidden across all CLI/MCP operations (manual heater/grinder/resume).
PERMANENTLY_FORBIDDEN_OPCODES: frozenset[int] = frozenset(
    {
        4506,  # APP_BREWER_START
        3500,  # APP_GRINDER_START
        4512,  # APP_TEA_RECIP_MAKE
        40524,  # CMD_BREW_RESUME (resumes hot-water dispensing)
    }
)

# Dangerous opcodes NEVER allowed in load-only or preset-sync command plans.
FORBIDDEN_START_OPCODES: frozenset[int] = frozenset(
    {
        CMD_EXECUTE,  # 8002 (launch loaded brew — only permitted in explicit opt-in `brew_start`)
        *PERMANENTLY_FORBIDDEN_OPCODES,
    }
)

ALLOWED_START_OPCODES: frozenset[int] = frozenset({CMD_EXECUTE})

ALLOWED_LOAD_OPCODES: frozenset[int] = frozenset(
    {
        CMD_HANDSHAKE,
        CMD_BYPASS_DOSE,
        CMD_SET_CUP,
        CMD_RECIPE_GRIND,
        CMD_RECIPE_NO_GRIND,
    }
)

ALLOWED_PRESET_OPCODES: frozenset[int] = frozenset(
    {
        CMD_HANDSHAKE,
        CMD_SLOT_RECIPE_SEND,
        CMD_MODE_TYPE,
        CMD_BACK_TO_HOME,
    }
)

# Notification opcodes
NOTIFY_MACHINE_INFO = 40521
NOTIFY_MACHINE_ACTIVITY = 8023
NOTIFY_LACK_OF_WATER = 40522
NOTIFY_WATER_VOLUME = 40523
NOTIFY_WEIGHT_2 = 20501
NOTIFY_WEIGHT_ALT = 10507
NOTIFY_BLOOM = 40510
NOTIFY_ENJOY = 40512
NOTIFY_BREW_ABANDONED = 40513
NOTIFY_BREW_PAUSED = 40515
NOTIFY_BREW_RESUMED = 40516
NOTIFY_EXTRA_PAUSED_OPCODES: frozenset[int] = frozenset({9009, 9010})
NOTIFY_EXTRA_RESUMED_OPCODES: frozenset[int] = frozenset({9011})
NOTIFY_FAULT_OPCODES: frozenset[int] = frozenset({8203, 8204, 40517})

# 8023 machine activity codes confirmed on J15 V12.0D.500 & upstream xbloom-py
ACTIVITY_PRO_HOME_CODE: int = 1
ACTIVITY_AUTO_HOME_CODE: int = 65
ACTIVITY_SLEEP_CODE: int = 10  # 0x0a: dimmed/sleeping screen seen on cold wake in Auto mode
ACTIVITY_BREW_DONE_CODE: int = 36  # 0x24: post-brew "Enjoy" finish screen until dial press/timeout
ACTIVITY_IDLE_CODES: frozenset[int] = frozenset(
    {0, ACTIVITY_PRO_HOME_CODE, ACTIVITY_AUTO_HOME_CODE}
)  # 0=init, 1=pro home, 65=auto home
ACTIVITY_WAKE_CODES: frozenset[int] = frozenset({4, 5, 29})  # 4/5=scale settle, 29=BLE session wake
ACTIVITY_HELD_CODE: int = 31  # 0x1f: recipe armed waiting for knob OR mid-brew pause
ACTIVITY_BUSY_CODES: frozenset[int] = frozenset({16, 30, 34, 35, 36})
ACTIVITY_PAUSED_CODES: frozenset[int] = (
    frozenset()
)  # explicit pauses arrive via 9009/9010/40515; 31 is context-dependent

# ---------------------------------------------------------------------------
# Hardware parameter limits (xBloom Studio J15, FW V12.0D.500 baseline)
# ---------------------------------------------------------------------------
GRIND_MIN = 1
GRIND_MAX = 80
GRIND_REPORT_OFFSET = 30  # MachineInfo byte 37 stores size + 30; outbound uses raw 1..80

RPM_MIN = 60
RPM_MAX = 120
RPM_STEP = 10

TEMP_RT_WIRE = 20
TEMP_BP_WIRE = 98
TEMP_MIN_C = 40
TEMP_MAX_C = 95

POUR_COUNT_MIN = 1
POUR_COUNT_MAX = 9
POUR_RECOMMENDED_MIN = 3
POUR_RECOMMENDED_MAX = 5

POUR_VOLUME_MIN_ML = 1
POUR_VOLUME_MAX_ML = 240
POUR_WIRE_CHUNK_MAX_ML = 127

FLOW_MIN_ML_S = 3.0
FLOW_MAX_ML_S = 3.5
FLOW_STEP_ML_S = 0.1

PAUSE_MIN_S = 0
PAUSE_MAX_S = 59

RATIO_MIN = 5.0
RATIO_MAX = 25.0

WATER_TANK_HARD_MAX_ML = 500
WATER_PLUMBED_MAX_ML = 900

HOT_WATER_DENSITY_G_PER_ML = 0.9634
BUILTIN_SCALE_THERMAL_OFFSET_RANGE_G = (15.0, 19.0)

# ---------------------------------------------------------------------------
# Pour patterns: canonical domain name <-> Cloud API int <-> BLE wire byte
# Note: wire bytes are NOT (api_value - 1)! Keep explicit tables.
# ---------------------------------------------------------------------------
PATTERN_NAME_TO_WIRE: dict[str, int] = {
    "center": 0,
    "circular": 1,
    "spiral": 2,
}
PATTERN_WIRE_TO_NAME: dict[int, str] = {v: k for k, v in PATTERN_NAME_TO_WIRE.items()}

PATTERN_NAME_TO_API: dict[str, int] = {
    "center": 1,
    "spiral": 2,
    "circular": 3,
}
PATTERN_API_TO_NAME: dict[int, str] = {v: k for k, v in PATTERN_NAME_TO_API.items()}


# ---------------------------------------------------------------------------
# Dripper / cup types
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DripperSpec:
    name: str
    api_cup_type: int
    dose_min_g: int
    dose_max_g: int
    cup_weight_max_g: float
    cup_weight_min_g: float
    description: str


DRIPPERS: dict[str, DripperSpec] = {
    "xpod": DripperSpec(
        name="xpod",
        api_cup_type=1,
        dose_min_g=15,
        dose_max_g=15,
        cup_weight_max_g=200.0,
        cup_weight_min_g=80.0,
        description="Official xBloom xPod (fixed 15 g dose)",
    ),
    "omni": DripperSpec(
        name="omni",
        api_cup_type=2,
        dose_min_g=5,
        dose_max_g=18,
        cup_weight_max_g=110.0,
        cup_weight_min_g=90.0,
        description="xBloom Omni Dripper 2 (5–18 g)",
    ),
    "other": DripperSpec(
        name="other",
        api_cup_type=3,
        dose_min_g=5,
        dose_max_g=25,
        cup_weight_max_g=200.0,
        cup_weight_min_g=80.0,
        description="Third-party dripper such as V60 / Origami / Kalita (5–25 g)",
    ),
    "tea": DripperSpec(
        name="tea",
        api_cup_type=4,
        dose_min_g=1,
        dose_max_g=5,
        cup_weight_max_g=200.0,
        cup_weight_min_g=80.0,
        description="Tea infuser (1–5 g)",
    ),
}

SLOT_NAMES = ("A", "B", "C")
SLOT_INDEX: dict[str, int] = {"A": 0, "B": 1, "C": 2}

# Capability verification tracker (updated as H0–H6 hardware checklist passes)
HARDWARE_CAPABILITIES: dict[str, dict[str, object]] = {
    "ble_handshake_8100": {"verified_on_hardware": True, "stage": "H1"},
    "pro_mode_detection": {"verified_on_hardware": True, "stage": "H2"},
    "mode_switch_11511": {"verified_on_hardware": True, "stage": "H2"},
    "load_only_with_grinder_8001": {"verified_on_hardware": True, "stage": "H3"},
    "grind_commit_gate_aba": {"verified_on_hardware": False, "stage": "H4"},
    "live_brew_telemetry_watch": {"verified_on_hardware": True, "stage": "H5"},
    "load_no_grind_8004": {"verified_on_hardware": True, "stage": "H6"},
    "chunked_pour_over_127ml": {"verified_on_hardware": False, "stage": "H6"},
    "preset_three_slot_sync_11510": {"verified_on_hardware": False, "stage": "H6"},
    "remote_software_start_8002": {"verified_on_hardware": True, "stage": "opt-in"},
}


def temperature_to_wire(value: int | str) -> int:
    """Convert canonical temperature ('RT', 'BP', or 40..95) to wire byte."""
    if isinstance(value, bool):
        raise ValueError("Temperature cannot be a boolean.")
    if isinstance(value, str):
        upper = value.strip().upper()
        if upper == "RT":
            return TEMP_RT_WIRE
        if upper == "BP":
            return TEMP_BP_WIRE
        raise ValueError(f"Unknown temperature token '{value}'. Use 'RT', 'BP', or 40..95.")
    if isinstance(value, int):
        if value == TEMP_RT_WIRE:
            return TEMP_RT_WIRE
        if value == TEMP_BP_WIRE:
            return TEMP_BP_WIRE
        if TEMP_MIN_C <= value <= TEMP_MAX_C:
            return value
    raise ValueError(
        f"Temperature {value!r} is outside xBloom Studio wire domain: "
        f"'RT' (20), integer 40..95 °C, or 'BP' (98). Note: 96 and 97 are invalid."
    )


def wire_to_temperature_label(wire_byte: int) -> int | str:
    if wire_byte == TEMP_RT_WIRE:
        return "RT"
    if wire_byte == TEMP_BP_WIRE:
        return "BP"
    return wire_byte


def normalize_water_source_token(value: str | None) -> str:
    """Unify config ('plumbed'/'tank') and MachineInfo ('tap'/'tank') water source tokens."""
    if not value:
        return "unknown"
    tok = value.strip().lower()
    if tok in ("plumbed", "tap"):
        return "plumbed"
    if tok == "tank":
        return "tank"
    return "unknown"


def effective_water_limit_ml(config_source: str, device_source: str | None = None) -> int:
    """Return conservative hardware water limit.

    Allows >500 mL ONLY when config explicitly declares plumbed AND (if connected)
    the machine itself confirms tap/plumbed supply.
    """
    cfg_norm = normalize_water_source_token(config_source)
    if device_source is None:
        return WATER_PLUMBED_MAX_ML if cfg_norm == "plumbed" else WATER_TANK_HARD_MAX_ML
    dev_norm = normalize_water_source_token(device_source)
    if cfg_norm == "plumbed" and dev_norm == "plumbed":
        return WATER_PLUMBED_MAX_ML
    return WATER_TANK_HARD_MAX_ML
