"""Dual state machine separating BLE link lifecycle from physical brew safety state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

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


@dataclass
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
    acknowledged_opcodes: list[int] = field(default_factory=list)

    def assert_can_load(self, *, require_pro_mode: bool = True) -> None:
        if self.link != LinkState.READY:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                f"Cannot load recipe when BLE link is '{self.link.value}'.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        if self.brew in (BrewState.BREWING, BrewState.PAUSED, BrewState.LOADING):
            raise XBarError(
                ErrorCode.E_DEVICE_BUSY,
                f"Cannot load recipe while machine brew state is '{self.brew.value}'.",
                exit_code=ExitCode.SAFETY_REJECTED,
            )
        if self.brew == BrewState.UNKNOWN:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Refusing to load recipe while machine state is UNKNOWN (no MachineInfo verified).",
                exit_code=ExitCode.STATE_UNKNOWN,
            )
        if self.water_enough is False:
            raise XBarError(
                ErrorCode.E_DEVICE_LOW_WATER,
                "Machine reports low water (water_enough=0). Refill tank before loading.",
                exit_code=ExitCode.DEVICE_REFUSED,
                hint="Refill the xBloom Studio water tank and retry.",
            )
        if require_pro_mode and self.mode is not None and self.mode != "pro":
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_PRO_MODE,
                f"Machine is in '{self.mode}' mode; recipe load frames require Pro mode.",
                exit_code=ExitCode.DEVICE_REFUSED,
                hint="Switch the machine to Pro mode on the home screen (or pass --auto-switch-pro after H2 verification).",
            )

    def on_disconnect(self) -> None:
        """Disconnect does NOT imply brew stopped; business state becomes UNKNOWN."""
        self.link = LinkState.DISCONNECTED
        if self.brew in (BrewState.BREWING, BrewState.ARMED, BrewState.LOADING):
            self.brew = BrewState.UNKNOWN
