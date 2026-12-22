"""Dual state machine separating BLE link lifecycle from physical brew safety state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError


class LinkState(StrEnum):
    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    SUBSCRIBED = "SUBSCRIBED"
    HANDSHAKING = "HANDSHAKING"
    READY = "READY"
    LINK_LOST = "LINK_LOST"
    ERROR = "ERROR"


class BrewState(StrEnum):
    UNKNOWN = "UNKNOWN"
    IDLE = "IDLE"
    LOADING = "LOADING"
    ARMED = "ARMED"
    REJECTED = "REJECTED"
    BREWING = "BREWING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


@dataclass(frozen=True, slots=True)
class MachineInfoSnapshot:
    """Immutable snapshot of a verified 40521 MachineInfo notification."""

    seq: int
    received_at_monotonic: float
    serial: str | None = None
    model: str | None = None
    firmware_version: str | None = None
    mode: str | None = None  # "pro" | "auto"
    water_enough: bool | None = None
    water_source: str | None = None  # "tank" | "tap"
    grind_size_current: int | None = None
    ui_state: int | None = None


@dataclass(slots=True)
class DeviceSafetyState:
    link: LinkState = LinkState.DISCONNECTED
    brew: BrewState = BrewState.UNKNOWN
    mode: str | None = None  # "pro" | "auto"
    water_enough: bool | None = None
    water_source: str | None = None  # "tank" | "tap"
    firmware_version: str | None = None
    serial: str | None = None
    model: str | None = None
    grind_size_current: int | None = None
    activity: int | None = None
    fault_code: int | None = None
    last_machine_info: MachineInfoSnapshot | None = None
    acknowledged_opcodes: list[int] = field(default_factory=list)
    reported_water_ml: float | None = None
    last_scale_g: float | None = None

    def apply_machine_info(self, snap: MachineInfoSnapshot) -> None:
        self.last_machine_info = snap
        if snap.serial:
            self.serial = snap.serial
        if snap.model:
            self.model = snap.model
        if snap.firmware_version:
            self.firmware_version = snap.firmware_version
        if snap.mode is not None:
            self.mode = snap.mode
        if snap.water_enough is not None:
            self.water_enough = snap.water_enough
        if snap.water_source is not None:
            self.water_source = snap.water_source
        if snap.grind_size_current is not None:
            self.grind_size_current = snap.grind_size_current

        # Only promote UNKNOWN -> IDLE when machine info is valid and no busy/fault state is active
        if (
            self.brew == BrewState.UNKNOWN
            and self.fault_code is None
            and (self.activity is None or self.activity in spec.ACTIVITY_IDLE_CODES)
            and (self.serial or self.firmware_version or self.mode is not None)
        ):
            self.brew = BrewState.IDLE

    def apply_activity(self, activity_code: int) -> None:
        self.activity = activity_code
        if activity_code in spec.ACTIVITY_BUSY_CODES:
            self.brew = BrewState.BREWING
        elif activity_code in spec.ACTIVITY_PAUSED_CODES:
            self.brew = BrewState.PAUSED
        elif activity_code in spec.ACTIVITY_IDLE_CODES:
            if self.brew == BrewState.UNKNOWN:
                self.brew = BrewState.IDLE
        else:
            # Conservative: unrecognized non-idle activity puts safety state into UNKNOWN
            if self.brew not in (BrewState.BREWING, BrewState.PAUSED):
                self.brew = BrewState.UNKNOWN

    def apply_fault(self, opcode: int) -> None:
        self.fault_code = opcode
        self.brew = BrewState.REJECTED

    def assert_can_switch_mode(self) -> None:
        if self.link != LinkState.READY:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                f"Cannot switch mode when BLE link is '{self.link.value}'.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        if self.fault_code is not None:
            raise XBarError(
                ErrorCode.E_DEVICE_FAULT,
                f"Refusing to switch mode while device fault {self.fault_code} is active.",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={"fault_code": self.fault_code},
            )
        if self.brew in (BrewState.BREWING, BrewState.PAUSED, BrewState.LOADING):
            raise XBarError(
                ErrorCode.E_DEVICE_BUSY,
                f"Cannot switch mode while machine brew state is '{self.brew.value}'.",
                exit_code=ExitCode.SAFETY_REJECTED,
            )
        if self.last_machine_info is None or self.brew == BrewState.UNKNOWN:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Refusing to switch mode while machine state is UNKNOWN (no verified MachineInfo).",
                exit_code=ExitCode.STATE_UNKNOWN,
            )

    def assert_can_load(
        self,
        *,
        require_pro_mode: bool = True,
        planned_water_ml: int | None = None,
        config_water_source: str = "tank",
        allow_loading_state: bool = False,
    ) -> None:
        if self.link != LinkState.READY:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                f"Cannot load recipe when BLE link is '{self.link.value}'.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        if self.fault_code is not None:
            raise XBarError(
                ErrorCode.E_DEVICE_FAULT,
                f"Machine reported fault opcode {self.fault_code}; refusing recipe load.",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={"fault_code": self.fault_code},
            )
        busy_states = (
            (BrewState.BREWING, BrewState.PAUSED)
            if allow_loading_state
            else (BrewState.BREWING, BrewState.PAUSED, BrewState.LOADING)
        )
        if self.brew in busy_states or (
            self.activity is not None and self.activity in spec.ACTIVITY_BUSY_CODES
        ):
            raise XBarError(
                ErrorCode.E_DEVICE_BUSY,
                f"Cannot load recipe while machine brew state is '{self.brew.value}' (activity={self.activity}).",
                exit_code=ExitCode.SAFETY_REJECTED,
                details={"brew_state": self.brew.value, "activity": self.activity},
            )
        if self.last_machine_info is None or self.brew == BrewState.UNKNOWN:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Refusing to load recipe while machine state is UNKNOWN (no verified MachineInfo).",
                exit_code=ExitCode.STATE_UNKNOWN,
            )
        if self.water_enough is False:
            raise XBarError(
                ErrorCode.E_DEVICE_LOW_WATER,
                "Machine reports low water (water_enough=0). Refill tank before loading.",
                exit_code=ExitCode.DEVICE_REFUSED,
                hint="Refill the xBloom Studio water tank and retry.",
            )
        if self.water_enough is None:
            raise XBarError(
                ErrorCode.E_MACHINE_INFO_INVALID,
                "MachineInfo missing water status (water_enough); refusing unsafe load.",
                exit_code=ExitCode.STATE_UNKNOWN,
            )
        if require_pro_mode:
            if self.mode is None:
                raise XBarError(
                    ErrorCode.E_MACHINE_INFO_INVALID,
                    "MachineInfo missing operating mode; refusing recipe load.",
                    exit_code=ExitCode.STATE_UNKNOWN,
                )
            if self.mode != "pro":
                raise XBarError(
                    ErrorCode.E_DEVICE_NOT_PRO_MODE,
                    f"Machine is in '{self.mode}' mode; recipe load frames require Pro mode.",
                    exit_code=ExitCode.DEVICE_REFUSED,
                    hint="Switch the machine to Pro mode on the home screen (or pass --auto-switch-pro).",
                )
        if planned_water_ml is not None:
            eff_limit = spec.effective_water_limit_ml(config_water_source, self.water_source)
            if planned_water_ml > eff_limit:
                raise XBarError(
                    ErrorCode.E_WATER_TANK_LIMIT,
                    (
                        f"Planned water {planned_water_ml} mL exceeds effective limit {eff_limit} mL "
                        f"(config={config_water_source}, device={self.water_source or 'unknown'})."
                    ),
                    exit_code=ExitCode.VALIDATION_ERROR,
                    hint=(
                        "Reduce total pour volume to <= 500 mL unless both config and xBloom Studio "
                        "confirm plumbed/tap water supply."
                    ),
                    details={
                        "planned_water_ml": planned_water_ml,
                        "effective_limit_ml": eff_limit,
                        "config_water_source": config_water_source,
                        "device_water_source": self.water_source,
                    },
                )

    def on_disconnect(self) -> None:
        """Disconnect does NOT imply brew stopped; business state becomes UNKNOWN."""
        self.link = LinkState.DISCONNECTED
        if self.brew in (BrewState.BREWING, BrewState.ARMED, BrewState.LOADING):
            self.brew = BrewState.UNKNOWN
