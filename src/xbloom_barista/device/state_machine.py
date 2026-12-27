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
    HELD_UNKNOWN = (
        "HELD_UNKNOWN"  # Cold-connected machine at ui_state/activity 31 (armed or paused)
    )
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
    ui_state: int | None = None
    held_31_seen: bool = False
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
        if snap.mode == "unknown":
            self.mode = None
        elif snap.mode is not None:
            self.mode = snap.mode
        if snap.water_enough is not None:
            self.water_enough = snap.water_enough
        if snap.water_source is not None:
            self.water_source = snap.water_source
        if snap.grind_size_current is not None:
            self.grind_size_current = snap.grind_size_current
        if snap.ui_state is not None:
            self.ui_state = snap.ui_state

        # Busy ui_state (e.g. 16, 30, 34, 35, 36) on cold connect must NEVER become IDLE
        if snap.ui_state in spec.ACTIVITY_BUSY_CODES:
            if not (snap.ui_state == 36 and self.brew == BrewState.COMPLETED):
                self.brew = BrewState.BREWING
            return

        # Interpret ui_state=31 (0x1f: held waiting for knob or paused) contextually
        if snap.ui_state == spec.ACTIVITY_HELD_CODE:
            self.held_31_seen = True
            if self.brew in (BrewState.UNKNOWN, BrewState.IDLE):
                self.brew = BrewState.HELD_UNKNOWN
            return

        # Returning to home screen (1=pro home, 65=auto home, 0=init) clears ARMED/HELD/PAUSED
        if snap.ui_state in spec.ACTIVITY_IDLE_CODES:
            self.held_31_seen = False
            if (
                self.brew
                in (BrewState.UNKNOWN, BrewState.ARMED, BrewState.HELD_UNKNOWN, BrewState.PAUSED)
                and self.fault_code is None
                and (
                    self.activity is None
                    or self.activity in spec.ACTIVITY_IDLE_CODES
                    or self.activity in spec.ACTIVITY_WAKE_CODES
                )
                and (self.serial or self.firmware_version or self.mode is not None)
            ):
                self.brew = BrewState.IDLE
            return

        # Fallback ONLY when ui_state is absent or wake-only (29); unknown codes stay UNKNOWN
        if (
            (snap.ui_state is None or snap.ui_state in spec.ACTIVITY_WAKE_CODES)
            and self.brew == BrewState.UNKNOWN
            and self.fault_code is None
            and (
                self.activity is None
                or self.activity in spec.ACTIVITY_IDLE_CODES
                or self.activity in spec.ACTIVITY_WAKE_CODES
            )
            and (self.serial or self.firmware_version or self.mode is not None)
        ):
            self.brew = BrewState.IDLE

    def apply_activity(self, activity_code: int) -> None:
        self.activity = activity_code
        if activity_code in spec.ACTIVITY_BUSY_CODES:
            # Trailing busy/done activity after 40512 ENJOY must never regress COMPLETED -> BREWING
            if self.brew == BrewState.COMPLETED:
                return
            self.brew = BrewState.BREWING
        elif activity_code == spec.ACTIVITY_HELD_CODE:
            self.held_31_seen = True
            if self.brew == BrewState.LOADING:
                # 8001/8004 entered armed screen; keep LOADING until ACK + readback promotes to ARMED
                return
            if self.brew == BrewState.ARMED:
                return
            if self.brew in (BrewState.BREWING, BrewState.PAUSED):
                self.brew = BrewState.PAUSED
            else:
                self.brew = BrewState.HELD_UNKNOWN
        elif activity_code in spec.ACTIVITY_PAUSED_CODES:
            self.brew = BrewState.PAUSED
        elif activity_code in spec.ACTIVITY_IDLE_CODES:
            self.held_31_seen = False
            if self.brew in (
                BrewState.UNKNOWN,
                BrewState.ARMED,
                BrewState.HELD_UNKNOWN,
                BrewState.PAUSED,
            ):
                self.brew = BrewState.IDLE
        elif activity_code in spec.ACTIVITY_WAKE_CODES:
            # Benign session-start notification (29) emitted right after 8100 handshake;
            # keep existing IDLE / LOADING / ARMED / HELD_UNKNOWN state intact.
            pass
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
        if self.brew in (
            BrewState.BREWING,
            BrewState.PAUSED,
            BrewState.LOADING,
            BrewState.ARMED,
            BrewState.HELD_UNKNOWN,
        ):
            is_brew_done = (
                self.ui_state == spec.ACTIVITY_BREW_DONE_CODE
                or self.activity == spec.ACTIVITY_BREW_DONE_CODE
            )
            blockers: list[str] = ["brew_done_screen" if is_brew_done else self.brew.value.lower()]
            if self.water_enough is False:
                blockers.append("low_water")
            if is_brew_done:
                msg = (
                    "Machine is on the previous cup's finish screen (ui_state=36); "
                    "cannot switch mode until it returns to the home screen."
                )
                hint = (
                    "Press the dial once on xBloom Studio to clear the finish screen back to home"
                )
                if self.water_enough is False:
                    msg += " Also: water tank is low (water_enough=0)."
                    hint += ", and refill the water tank before starting the next cup."
                else:
                    hint += "."
            else:
                msg = f"Cannot switch mode while machine brew state is '{self.brew.value}'."
                hint = "Run `xbar brew cancel` or clear the current screen on xBloom Studio first."
            raise XBarError(
                ErrorCode.E_DEVICE_BUSY,
                msg,
                exit_code=ExitCode.SAFETY_REJECTED,
                hint=hint,
                details={
                    "brew_state": self.brew.value,
                    "ui_state": self.ui_state,
                    "activity": self.activity,
                    "mode": self.mode,
                    "water_enough": self.water_enough,
                    "blockers": blockers,
                },
            )
        if self.last_machine_info is None:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Refusing to switch mode: no verified MachineInfo (40521) received yet.",
                exit_code=ExitCode.STATE_UNKNOWN,
                retryable=True,
                details={
                    "has_machine_info": False,
                    "brew_state": self.brew.value,
                    "ui_state": self.ui_state,
                    "activity": self.activity,
                    "mode": self.mode,
                },
            )
        if self.brew == BrewState.UNKNOWN:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                (
                    "Refusing to switch mode while machine state is UNKNOWN "
                    f"(ui_state={self.ui_state}, activity={self.activity}, mode={self.mode})."
                ),
                exit_code=ExitCode.STATE_UNKNOWN,
                hint="Wait a moment for xBloom Studio to settle on the home screen, then retry.",
                retryable=True,
                details={
                    "has_machine_info": True,
                    "brew_state": self.brew.value,
                    "ui_state": self.ui_state,
                    "activity": self.activity,
                    "mode": self.mode,
                },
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
            (BrewState.BREWING, BrewState.PAUSED, BrewState.HELD_UNKNOWN)
            if allow_loading_state
            else (
                BrewState.BREWING,
                BrewState.PAUSED,
                BrewState.LOADING,
                BrewState.ARMED,
                BrewState.HELD_UNKNOWN,
            )
        )
        if self.brew in busy_states or (
            self.activity is not None and self.activity in spec.ACTIVITY_BUSY_CODES
        ):
            if self.brew == BrewState.HELD_UNKNOWN:
                hint = (
                    "Machine is at ui_state=31 (armed recipe or mid-brew pause); "
                    "check the xBloom Studio screen first, and only run `xbar brew cancel` once confirmed."
                )
            elif self.brew == BrewState.ARMED:
                hint = (
                    "Machine already has an armed recipe; confirm on screen or run `xbar brew cancel` "
                    "before loading a different recipe."
                )
            elif self.ui_state == spec.ACTIVITY_BREW_DONE_CODE:
                hint = (
                    "Machine is on the brew-finished screen (ui_state=36). Confirm the previous cup "
                    "is done and press the dial on xBloom Studio to return to the home screen before "
                    "starting the next cup (do NOT auto-cancel)."
                )
                if self.water_enough is False:
                    hint += " Also refill the water tank (water_enough=0)."
            else:
                hint = (
                    "A brew is currently active or paused; wait for it to finish — "
                    "do NOT cancel an active brew automatically."
                )
            blockers = [
                "brew_done_screen"
                if self.ui_state == spec.ACTIVITY_BREW_DONE_CODE
                else self.brew.value.lower()
            ]
            if self.water_enough is False:
                blockers.append("low_water")
            msg = f"Cannot load recipe while machine brew state is '{self.brew.value}' (activity={self.activity}, ui_state={self.ui_state})."
            if self.ui_state == spec.ACTIVITY_BREW_DONE_CODE and self.water_enough is False:
                msg += " Water tank is also low (water_enough=0)."
            raise XBarError(
                ErrorCode.E_DEVICE_BUSY,
                msg,
                exit_code=ExitCode.SAFETY_REJECTED,
                hint=hint,
                details={
                    "brew_state": self.brew.value,
                    "activity": self.activity,
                    "ui_state": self.ui_state,
                    "mode": self.mode,
                    "water_enough": self.water_enough,
                    "blockers": blockers,
                },
            )
        if self.last_machine_info is None:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Refusing to load recipe: no verified MachineInfo (40521) received yet.",
                exit_code=ExitCode.STATE_UNKNOWN,
                hint="Verify xBloom Studio is awake and responsive, then retry.",
                retryable=True,
                details={
                    "has_machine_info": False,
                    "brew_state": self.brew.value,
                    "ui_state": self.ui_state,
                    "activity": self.activity,
                    "mode": self.mode,
                },
            )
        if self.brew == BrewState.UNKNOWN:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                (
                    "Refusing to load recipe while machine state is UNKNOWN "
                    f"(ui_state={self.ui_state}, activity={self.activity}, mode={self.mode})."
                ),
                exit_code=ExitCode.STATE_UNKNOWN,
                hint="Verify xBloom Studio has returned to the home screen, then retry.",
                retryable=True,
                details={
                    "has_machine_info": True,
                    "brew_state": self.brew.value,
                    "ui_state": self.ui_state,
                    "activity": self.activity,
                    "mode": self.mode,
                },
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
        if self.brew in (
            BrewState.BREWING,
            BrewState.ARMED,
            BrewState.HELD_UNKNOWN,
            BrewState.LOADING,
        ):
            self.brew = BrewState.UNKNOWN
