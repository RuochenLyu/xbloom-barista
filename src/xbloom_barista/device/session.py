"""BLE device session manager: scoped lock, wake-up handshake 8100, strict MachineInfo snapshots,
immutable verified load plans, best-effort unload on failure, and partial-sync aware 3-slot presets.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import CommandPlan, CompiledRecipe, Recipe, SlotManifest, SlotName
from ..protocol import inspector, xbloom_adapter
from ..transport.base import DiscoveredDevice, Transport
from ..transport.replay import TraceRecorder
from .state_machine import BrewState, DeviceSafetyState, LinkState, MachineInfoSnapshot


def resolve_lock_path(base_lock_dir: Path, transport_kind: str, address: str | None) -> Path:
    """Scope advisory flock by transport and target device identity so sim does not block BLE."""
    if transport_kind != "ble":
        return base_lock_dir / f"{transport_kind}.lock"
    target = re.sub(r"[^A-Za-z0-9_-]+", "_", (address or "default_ble").strip())[:64]
    return base_lock_dir / f"ble-{target}.lock"


def resolve_stop_file(lock_path: Path) -> Path:
    """Co-located stop-request sentinel polled by active watch sessions."""
    return lock_path.with_suffix(".stop")


def resolve_stop_result_file(lock_path: Path) -> Path:
    """Co-located stop-result acknowledgement written by active watch/worker sessions."""
    return lock_path.with_suffix(".stop.result.json")


def _read_stop_request_id(stop_file: Path) -> str:
    try:
        raw = stop_file.read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("request_id"):
                return str(parsed["request_id"])
        return raw or "stop"
    except Exception:
        return "stop"


def _write_stop_result(
    stop_file: Path,
    *,
    request_id: str,
    ok: bool,
    opcode_sent: int | None = None,
    state: str | None = None,
    error: str | None = None,
) -> None:
    res_path = stop_file.with_suffix(".stop.result.json")
    payload = {
        "request_id": request_id,
        "ok": ok,
        "opcode_sent": opcode_sent,
        "state": state,
        "error": error,
    }
    res_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = res_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, res_path)


@contextlib.contextmanager
def device_mutex(lock_path: Path) -> Iterator[None]:
    """Cross-process advisory flock preventing concurrent CLI/MCP BLE clashes."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        fh.close()
        raise XBarError(
            ErrorCode.E_DEVICE_LOCKED,
            f"Another xbar process already holds the device lock ({lock_path}).",
            exit_code=ExitCode.DEVICE_UNAVAILABLE,
            hint="Wait for the active command/watch session to finish before retrying.",
            retryable=True,
        ) from exc
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


@dataclass
class LoadOutcome:
    device: DiscoveredDevice
    state: DeviceSafetyState
    load_state: BrewState
    acknowledged_opcodes: list[int]
    readback_grind: int | None
    readback_status: Literal[
        "verified", "deferred", "inconclusive", "mismatch", "unavailable", "not_applicable"
    ]
    start_command_sent: bool = False


@dataclass
class ExecuteOutcome:
    opcode_sent: int
    state: BrewState
    confirmed_running: bool
    acknowledged: bool = True


@dataclass
class WatchSummary:
    events: list[dict[str, Any]] = field(default_factory=list)
    actual_duration_s: float = 0.0
    brew_duration_s: float | None = None
    end_reason: Literal[
        "completed_duration",
        "brew_completed",
        "brew_aborted",
        "stop_requested",
        "fault",
        "link_lost",
        "cancelled",
    ] = "completed_duration"
    crc_error_count: int = 0
    final_brew_state: BrewState = BrewState.UNKNOWN
    reported_water_ml: float | None = None
    last_scale_g: float | None = None


class DeviceSession:
    """High-level BLE protocol session over any byte-level ``Transport``."""

    def __init__(
        self,
        transport: Transport,
        *,
        command_timeout_s: float = 3.0,
        trace_recorder: TraceRecorder | None = None,
        handshake_retries: int = 2,
        sleep_reconnect_delay_s: float = 1.5,
        sleep_reconnect_attempts: int = 2,
    ) -> None:
        self.transport = transport
        self.command_timeout_s = command_timeout_s
        self.trace_recorder = trace_recorder
        self.handshake_retries = max(1, handshake_retries)
        self.sleep_reconnect_delay_s = max(0.0, sleep_reconnect_delay_s)
        self.sleep_reconnect_attempts = max(0, sleep_reconnect_attempts)
        self.state = DeviceSafetyState()
        self._assembler = xbloom_adapter.create_notification_assembler()
        self._waiters: dict[int, asyncio.Future[bytes]] = {}
        self._cmd_lock = asyncio.Lock()
        self._info_cond = asyncio.Condition()
        self._activity_cond = asyncio.Condition()
        self._idle_activity_seq = 0
        self._pro_home_seq = 0
        self._auto_home_seq = 0
        self._held_31_seq = 0
        self._event_clock = 0
        self._last_armed_31_tick = 0
        self._last_left_armed_tick = 0
        self._abandoned_seq = 0
        self._brew_start_seq = 0
        self._fault_seq = 0
        self._cup_water_active = False
        self._inbound_frame_count = 0
        self._session_started_monotonic = time.monotonic()
        self._last_handshake_at: float | None = None
        self._machine_info_seq = 0
        self._telemetry_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._device: DiscoveredDevice | None = None
        self._crc_error_count = 0
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self.close_warnings: list[str] = []

    async def __aenter__(self) -> DeviceSession:
        await self.connect_and_handshake()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    def _on_transport_disconnected(self) -> None:
        self.state.link = LinkState.LINK_LOST
        if self.state.brew in (
            BrewState.BREWING,
            BrewState.ARMED,
            BrewState.HELD_UNKNOWN,
            BrewState.LOADING,
        ):
            self.state.brew = BrewState.UNKNOWN
        for fut in list(self._waiters.values()):
            if not fut.done():
                fut.set_exception(
                    XBarError(
                        ErrorCode.E_LINK_LOST,
                        "BLE connection dropped unexpectedly.",
                        exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                        retryable=True,
                    )
                )
        self._telemetry_queue.put_nowait(None)

    async def _connect_and_handshake_once(self, address: str | None = None) -> DiscoveredDevice:
        self.state = DeviceSafetyState(link=LinkState.CONNECTING)
        self._assembler = xbloom_adapter.create_notification_assembler()
        self._machine_info_seq = 0
        self._idle_activity_seq = 0
        self._pro_home_seq = 0
        self._auto_home_seq = 0
        self._held_31_seq = 0
        self._event_clock = 0
        self._last_armed_31_tick = 0
        self._last_left_armed_tick = 0
        self._abandoned_seq = 0
        self._brew_start_seq = 0
        self._fault_seq = 0
        self._cup_water_active = False
        self._inbound_frame_count = 0
        self._session_started_monotonic = time.monotonic()
        self._last_handshake_at = None
        self._crc_error_count = 0
        self._telemetry_queue = asyncio.Queue()
        self.close_warnings = []

        if hasattr(self.transport, "set_disconnect_callback"):
            self.transport.set_disconnect_callback(self._on_transport_disconnected)

        self._device = await self.transport.connect(address=address)
        self.state.link = LinkState.SUBSCRIBED
        await self.transport.subscribe(self._on_raw_notification)

        # Mandatory 8100 [185, 1] handshake (2 retries per connection by default)
        self.state.link = LinkState.HANDSHAKING
        handshake_frame = xbloom_adapter.build_handshake_frame()
        prev_seq = self._machine_info_seq
        hs_timeout = (
            min(self.command_timeout_s, 2.0)
            if not self.transport.simulated
            else self.command_timeout_s
        )
        await self._send_and_await_ack(
            handshake_frame,
            expected_opcode=spec.CMD_HANDSHAKE,
            allowed_opcodes=frozenset({spec.CMD_HANDSHAKE}),
            operation="handshake",
            max_attempts=self.handshake_retries,
            timeout_s=hs_timeout,
        )
        await self._wait_for_machine_info_after(
            prev_seq, timeout_s=min(self.command_timeout_s, 3.0), required=False
        )
        self._last_handshake_at = time.monotonic()
        self.state.link = LinkState.READY if self.transport.is_connected else LinkState.LINK_LOST
        return self._device

    async def connect_and_handshake(self, address: str | None = None) -> DiscoveredDevice:
        """Connect, subscribe FFE2, and run 8100 handshake.

        Observed on sleeping J15 V12.0D.500: the first BLE connection after deep sleep
        can receive zero inbound frames across 8100 retries (or report sleep ui_state=10),
        while disconnecting and reconnecting wakes the MCU cleanly. Reconnect is strictly
        restricted to initial handshake (never during recipe loading or preset sync).
        """
        sleep_wake_triggered = False
        for reconnect_idx in range(self.sleep_reconnect_attempts + 1):
            try:
                dev = await self._connect_and_handshake_once(address=address)
                if (
                    not self.transport.simulated
                    and reconnect_idx < self.sleep_reconnect_attempts
                    and self.state.ui_state == spec.ACTIVITY_SLEEP_CODE
                    and self.state.brew == BrewState.UNKNOWN
                ):
                    # Briefly wait in case 8023 wake/idle arrives right behind 40521(ui_state=10)
                    prev_idle = self._idle_activity_seq
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(0.5), self._activity_cond:
                            await self._activity_cond.wait_for(
                                lambda prev=prev_idle: (
                                    self._idle_activity_seq > prev
                                    or self.state.brew != BrewState.UNKNOWN
                                )
                            )
                    if (
                        self.state.ui_state == spec.ACTIVITY_SLEEP_CODE
                        and self.state.brew == BrewState.UNKNOWN
                    ):
                        sleep_wake_triggered = True
                        if hasattr(self.transport, "set_disconnect_callback"):
                            self.transport.set_disconnect_callback(None)
                        with contextlib.suppress(Exception):
                            await self.transport.disconnect()
                        if self.sleep_reconnect_delay_s > 0:
                            await asyncio.sleep(self.sleep_reconnect_delay_s)
                        continue
                return dev
            except XBarError as exc:
                zero_inbound_timeout = (
                    exc.code == ErrorCode.E_COMMAND_TIMEOUT and self._inbound_frame_count == 0
                )
                transient_post_wake = sleep_wake_triggered and exc.code in (
                    ErrorCode.E_DEVICE_NOT_FOUND,
                    ErrorCode.E_LINK_LOST,
                )
                can_wake_retry = (
                    reconnect_idx < self.sleep_reconnect_attempts
                    and not self.transport.simulated
                    and (zero_inbound_timeout or transient_post_wake)
                )
                if not can_wake_retry:
                    raise
                sleep_wake_triggered = True
                if hasattr(self.transport, "set_disconnect_callback"):
                    self.transport.set_disconnect_callback(None)
                with contextlib.suppress(Exception):
                    await self.transport.disconnect()
                if self.sleep_reconnect_delay_s > 0:
                    await asyncio.sleep(self.sleep_reconnect_delay_s)
        raise AssertionError("unreachable")

    async def _wait_quiet_after_handshake(self, min_gap_s: float = 1.5) -> None:
        """Ensure a conservative quiet gap after 8100/40521 before writing config frames."""
        if self.transport.simulated or self._last_handshake_at is None:
            return
        remaining = min_gap_s - (time.monotonic() - self._last_handshake_at)
        if remaining > 0:
            await asyncio.sleep(remaining)

    async def _wait_for_session_settle(
        self,
        *,
        timeout_s: float = 2.5,
        post_idle_margin_s: float = 0.15,
        require_idle: bool = True,
    ) -> None:
        """Wait for J15 post-handshake BLE session init (8023: 29 -> 1/65) before config writes.

        Observed on real J15 V12.0D.500: sending 8102 immediately after 40521 MachineInfo
        (before the firmware finishes its ~1.5s session init sequence) is silently dropped.
        No-op on simulated / replay transports.
        """
        if self.transport.simulated:
            return
        if self._idle_activity_seq == 0:
            elapsed = (
                time.monotonic() - self._last_handshake_at
                if self._last_handshake_at is not None
                else 0.0
            )
            remaining = max(0.0, timeout_s - elapsed)
            if remaining > 0:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(remaining), self._activity_cond:
                        await self._activity_cond.wait_for(lambda: self._idle_activity_seq > 0)
        # If no 8023 idle arrived during settle, refresh MachineInfo once and verify IDLE
        if self._idle_activity_seq == 0 and require_idle:
            snap = await self.refresh_info(require_fresh=True)
            if snap.ui_state not in spec.ACTIVITY_IDLE_CODES or self.state.brew != BrewState.IDLE:
                raise XBarError(
                    ErrorCode.E_DEVICE_BUSY,
                    (
                        f"Machine did not settle to idle home screen before write "
                        f"(brew_state={self.state.brew.value}, ui_state={snap.ui_state})."
                    ),
                    exit_code=ExitCode.SAFETY_REJECTED,
                    hint="Verify xBloom Studio is awake on the home screen (or run `xbar brew cancel`).",
                    details={"brew_state": self.state.brew.value, "ui_state": snap.ui_state},
                )
            await self._wait_quiet_after_handshake(1.5)
            return
        if post_idle_margin_s > 0:
            await asyncio.sleep(post_idle_margin_s)

    async def close(self) -> None:
        for fut in self._waiters.values():
            if not fut.done():
                fut.cancel()
        self._waiters.clear()
        if hasattr(self.transport, "set_disconnect_callback"):
            self.transport.set_disconnect_callback(None)
        try:
            async with asyncio.timeout(3.0):
                await self.transport.disconnect()
        except Exception as exc:
            self.close_warnings.append(f"BLE disconnect warning: {exc}")
        self.state.on_disconnect()

    async def _wait_for_machine_info_after(
        self,
        prev_seq: int,
        *,
        timeout_s: float,
        required: bool,
    ) -> MachineInfoSnapshot | None:
        if self._machine_info_seq > prev_seq:
            return self.state.last_machine_info
        try:
            async with asyncio.timeout(timeout_s), self._info_cond:
                await self._info_cond.wait_for(lambda: self._machine_info_seq > prev_seq)
                return self.state.last_machine_info
        except TimeoutError as exc:
            if required:
                raise XBarError(
                    ErrorCode.E_MACHINE_INFO_TIMEOUT,
                    "Timed out waiting for a fresh 40521 MachineInfo notification after 8100 refresh.",
                    exit_code=ExitCode.STATE_UNKNOWN,
                    hint="Verify xBloom Studio is awake and responsive; do NOT start brew without confirmed readback.",
                    retryable=True,
                ) from exc
            return None

    async def refresh_info(self, *, require_fresh: bool = True) -> MachineInfoSnapshot:
        """Re-send 8100 handshake and require a NEW 40521 MachineInfo snapshot."""
        prev_seq = self._machine_info_seq
        await self._send_and_await_ack(
            xbloom_adapter.build_handshake_frame(),
            expected_opcode=spec.CMD_HANDSHAKE,
            allowed_opcodes=frozenset({spec.CMD_HANDSHAKE}),
            operation="refresh_info",
            max_attempts=1 if self.transport.simulated else 2,
        )
        snap = await self._wait_for_machine_info_after(
            prev_seq,
            timeout_s=min(self.command_timeout_s, 3.0),
            required=require_fresh,
        )
        self._last_handshake_at = time.monotonic()
        if snap is None:
            raise XBarError(
                ErrorCode.E_MACHINE_INFO_TIMEOUT,
                "No fresh MachineInfo received after refresh.",
                exit_code=ExitCode.STATE_UNKNOWN,
            )
        return snap

    async def _settle_unknown_state_before_write(
        self,
        *,
        max_attempts: int = 3,
        per_wait_s: float = 2.5,
    ) -> None:
        """If machine is in transitional UNKNOWN (no fault, not busy/held/31), wait briefly
        for 8023 idle and safely re-read 8100 MachineInfo before emitting any write frames.

        NEVER touches 8102/8104/8001/8004/8002 and NEVER promotes unrecognized codes to IDLE.
        """
        if self.state.brew != BrewState.UNKNOWN or self.state.fault_code is not None:
            return
        wait_window = 0.05 if self.transport.simulated else per_wait_s
        for _ in range(max(1, max_attempts)):
            if self.state.brew != BrewState.UNKNOWN or self.state.fault_code is not None:
                return
            prev_idle = self._idle_activity_seq
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(wait_window), self._activity_cond:
                    await self._activity_cond.wait_for(
                        lambda prev=prev_idle: (
                            self._idle_activity_seq > prev
                            or self.state.brew != BrewState.UNKNOWN
                            or self.state.fault_code is not None
                        )
                    )
            if self.state.brew != BrewState.UNKNOWN or self.state.fault_code is not None:
                return
            with contextlib.suppress(XBarError):
                await self.refresh_info(require_fresh=False)
            if self.state.brew != BrewState.UNKNOWN or self.state.fault_code is not None:
                return

    async def set_mode(self, target_mode: Literal["pro", "auto"]) -> bool:
        """Switch xBloom Studio operating mode between 'pro' and 'auto' (Preset) via 11511.

        Returns True if a mode-switch frame was sent and confirmed, False if already in target_mode.
        On real J15 V12.0D.500, 11511 ACKs in ~0.43s and firmware emits 8023=1 (pro) or 8023=65
        (auto) ~0.45s later, confirming the switch without needing a disruptive 8100 refresh.
        """
        if target_mode not in ("pro", "auto"):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Invalid mode '{target_mode}'. Expected 'pro' or 'auto'.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        if self.state.last_machine_info is None:
            await self.refresh_info(require_fresh=True)
        if self.state.brew == BrewState.UNKNOWN and self.state.fault_code is None:
            await self._settle_unknown_state_before_write()

        self.state.assert_can_switch_mode()
        if self.state.mode == target_mode:
            return False

        if self.state.brew == BrewState.IDLE:
            await self._wait_for_session_settle()
            self.state.assert_can_switch_mode()
            if self.state.mode == target_mode:
                return False

        expected_act = (
            spec.ACTIVITY_PRO_HOME_CODE if target_mode == "pro" else spec.ACTIVITY_AUTO_HOME_CODE
        )
        prev_mode_seq = self._pro_home_seq if target_mode == "pro" else self._auto_home_seq
        await self._send_and_await_ack(
            xbloom_adapter.build_mode_frame(target_mode),
            expected_opcode=spec.CMD_MODE_TYPE,
            allowed_opcodes=frozenset({spec.CMD_MODE_TYPE}),
            operation=f"switch_{target_mode}",
            max_attempts=1 if self.transport.simulated else 2,
            pre_retry_check=self.state.assert_can_switch_mode,
        )

        if not self.transport.simulated:
            cur_seq = (
                (lambda: self._pro_home_seq)
                if target_mode == "pro"
                else (lambda: self._auto_home_seq)
            )
            if cur_seq() <= prev_mode_seq:
                wait_s = min(1.5, max(0.2, self.command_timeout_s))
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(wait_s), self._activity_cond:
                        await self._activity_cond.wait_for(lambda: cur_seq() > prev_mode_seq)
            if (
                cur_seq() > prev_mode_seq
                and self.state.activity == expected_act
                and self.state.fault_code is None
            ):
                await asyncio.sleep(0.15)
                if self.state.activity == expected_act and self.state.fault_code is None:
                    self.state.mode = target_mode
                    self.state.ui_state = expected_act
                    if self.state.brew in (BrewState.UNKNOWN, BrewState.COMPLETED):
                        self.state.brew = BrewState.IDLE
                    return True
            # Fallback if 8023 didn't arrive cleanly within 1.5s: confirm via fresh 40521 MachineInfo
            await self.refresh_info(require_fresh=True)
            if target_mode == "pro":
                await self._wait_quiet_after_handshake(1.5)
        elif self.state.mode != target_mode:
            await self.refresh_info(require_fresh=True)

        if self.state.mode != target_mode:
            err_code = (
                ErrorCode.E_DEVICE_NOT_PRO_MODE
                if target_mode == "pro"
                else ErrorCode.E_DEVICE_REFUSED
            )
            raise XBarError(
                err_code,
                f"Failed to confirm switch into '{target_mode}' mode (current mode={self.state.mode!r}).",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={"target_mode": target_mode, "current_mode": self.state.mode},
            )
        return True

    async def restore_mode_after_brew(self, target_mode: Literal["pro", "auto"]) -> dict[str, Any]:
        """Switch mode back after a completed brew (e.g. Pro -> Auto/Preset).

        Tries 11511 directly first; if firmware briefly holds a post-brew screen before returning
        to home, waits up to 3s for an idle 8023 transition and retries once.
        """
        if self.state.mode == target_mode:
            return {
                "switched": False,
                "mode": target_mode,
                "ui_state": self.state.ui_state,
            }
        try:
            switched = await self.set_mode(target_mode)
            return {
                "switched": switched,
                "mode": self.state.mode,
                "ui_state": self.state.ui_state,
            }
        except XBarError as exc:
            if (
                self.transport.simulated
                or not self.transport.is_connected
                or exc.code
                not in (
                    ErrorCode.E_COMMAND_TIMEOUT,
                    ErrorCode.E_DEVICE_REFUSED,
                    ErrorCode.E_DEVICE_BUSY,
                )
            ):
                raise
            prev_idle = self._idle_activity_seq
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(3.0), self._activity_cond:
                    await self._activity_cond.wait_for(lambda: self._idle_activity_seq > prev_idle)
            switched = await self.set_mode(target_mode)
            return {
                "switched": switched,
                "mode": self.state.mode,
                "ui_state": self.state.ui_state,
            }

    async def ensure_pro_mode(self, *, auto_switch: bool = False) -> None:
        self.state.assert_can_switch_mode()
        if self.state.mode == "pro":
            return
        if not auto_switch:
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_PRO_MODE,
                f"Machine is currently in '{self.state.mode or 'unknown'}' mode (Pro mode required).",
                exit_code=ExitCode.DEVICE_REFUSED,
                hint="Switch xBloom Studio to Pro mode, or pass --auto-switch-pro.",
            )
        await self.set_mode("pro")

    async def unload_recipe(self) -> bool:
        """Send 8017 (CMD_QUIT_RECIPE) and on real BLE confirm return to home screen (1/65)."""
        if not self.transport.is_connected:
            return False
        frame = xbloom_adapter.build_quit_recipe_frame()
        prev_idle_seq = self._idle_activity_seq
        try:
            try:
                await self._send_and_await_ack(
                    frame,
                    expected_opcode=spec.CMD_QUIT_RECIPE,
                    allowed_opcodes=frozenset({spec.CMD_QUIT_RECIPE}),
                    operation="unload_recipe",
                )
            except XBarError as exc:
                # On cold-connected real BLE, immediate 8017 may fall inside the ~1.8s init window
                if not self.transport.simulated and exc.code == ErrorCode.E_COMMAND_TIMEOUT:
                    await asyncio.sleep(1.8)
                    await self._send_and_await_ack(
                        frame,
                        expected_opcode=spec.CMD_QUIT_RECIPE,
                        allowed_opcodes=frozenset({spec.CMD_QUIT_RECIPE}),
                        operation="unload_recipe",
                    )
                else:
                    return False

            if self.transport.simulated:
                return True

            # Wait up to 1.5s for 8023 idle (observed ~450ms after 8017 ACK on V12.0D.500)
            if self._idle_activity_seq <= prev_idle_seq:
                with contextlib.suppress(TimeoutError):
                    async with (
                        asyncio.timeout(min(1.5, max(0.05, self.command_timeout_s))),
                        self._activity_cond,
                    ):
                        await self._activity_cond.wait_for(
                            lambda: self._idle_activity_seq > prev_idle_seq
                        )
            if self._idle_activity_seq > prev_idle_seq:
                return True

            # Fallback confirmation via fresh MachineInfo ui_state
            snap = await self.refresh_info(require_fresh=True)
            return snap.ui_state in spec.ACTIVITY_IDLE_CODES
        except Exception:
            return False

    async def load_recipe(
        self,
        recipe: Recipe,
        compiled: CompiledRecipe,
        *,
        plan: CommandPlan | None = None,
        config_water_source: str = "tank",
        auto_switch_pro: bool = False,
        verify_grind_readback: bool = True,
    ) -> LoadOutcome:
        """Send ONLY arm-level load frames (`8102`, `8104`, `8001/8004`) from an immutable verified plan.

        NEVER sends CMD_EXECUTE (8002) or any start/resume opcode.
        """
        if self.state.last_machine_info is None:
            await self.refresh_info()

        # On post-sleep/post-brew wake, 40521 can arrive with a transitional code before 8023=1.
        # Safely wait & re-read read-only 8100 ONLY when UNKNOWN with no fault (never for 31/busy).
        if self.state.brew == BrewState.UNKNOWN and self.state.fault_code is None:
            await self._settle_unknown_state_before_write()

        switched_to_pro = False
        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)
            switched_to_pro = True

        # Pre-flight safety check BEFORE settle so HELD_UNKNOWN (ui_state=31) / busy / low-water
        # fail immediately without waiting 2.5s for an idle notification that will never arrive.
        self.state.assert_can_load(
            require_pro_mode=True,
            planned_water_ml=compiled.wire_total_ml,
            config_water_source=config_water_source,
        )

        # Skip redundant settle margin when set_mode("pro") already waited for 8023=1 + 0.15s
        if not switched_to_pro:
            await self._wait_for_session_settle()

        # Re-check safety after settle in case machine status changed during init
        self.state.assert_can_load(
            require_pro_mode=True,
            planned_water_ml=compiled.wire_total_ml,
            config_water_source=config_water_source,
        )

        # Consume exact immutable bytes from verified CommandPlan (avoid re-encoding drift)
        if plan is not None:
            if plan.contains_start_opcode:
                raise XBarError(
                    ErrorCode.E_SAFETY_FORBIDDEN_OPCODE,
                    "Refusing to execute CommandPlan marked contains_start_opcode=True.",
                    exit_code=ExitCode.SAFETY_REJECTED,
                )
            frames = [bytes.fromhex(f.hex) for f in plan.frames]
            recipe_opcode = compiled.recipe_cmd
        else:
            frames, recipe_opcode, _blob = xbloom_adapter.build_load_only_frames(recipe)

        inspector.assert_safe_frames(
            frames,
            allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
            operation="load",
        )

        pre_load_grind = self.state.grind_size_current
        self.state.held_31_seen = False
        self.state.brew = BrewState.LOADING
        acked: list[int] = [spec.CMD_HANDSHAKE]
        recipe_frame_sent = False
        recipe_frame_acked = False
        prev_held_seq = self._held_31_seq

        def _check_loading_safety() -> None:
            self.state.assert_can_load(
                require_pro_mode=True,
                planned_water_ml=compiled.wire_total_ml,
                config_water_source=config_water_source,
                allow_loading_state=True,
            )

        # Send frames[1:] (8102, 8104, 8001/8004), re-checking safety before EVERY write
        for raw_frame in frames[1:]:
            _check_loading_safety()
            pf = inspector.parse_frame(raw_frame)
            is_recipe_frame = pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND)

            if not is_recipe_frame:
                await self._send_and_await_ack(
                    raw_frame,
                    expected_opcode=pf.opcode,
                    allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                    operation="load",
                    max_attempts=1 if self.transport.simulated else 2,
                    pre_retry_check=_check_loading_safety,
                )
                acked.append(pf.opcode)
                if not self.transport.simulated:
                    await asyncio.sleep(0.05)
                continue

            # Recipe commit frame (8001/8004): NEVER blindly resend on timeout!
            prev_held_seq = self._held_31_seq
            recipe_frame_sent = True
            try:
                await self._send_and_await_ack(
                    raw_frame,
                    expected_opcode=pf.opcode,
                    allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                    operation="load",
                    max_attempts=1,
                )
                acked.append(pf.opcode)
                recipe_frame_acked = True
            except XBarError as exc:
                if not self.transport.simulated and exc.code == ErrorCode.E_COMMAND_TIMEOUT:
                    # Inspect live ui_state before deciding whether to unload or retry once
                    probe_ui: int | None = None
                    with contextlib.suppress(Exception):
                        probe_snap = await self.refresh_info(require_fresh=True)
                        probe_ui = probe_snap.ui_state
                    if probe_ui == spec.ACTIVITY_HELD_CODE or self.state.held_31_seen:
                        self.state.brew = BrewState.REJECTED
                        unloaded = await self.unload_recipe()
                        raise XBarError(
                            ErrorCode.E_COMMAND_TIMEOUT,
                            (
                                f"Timed out waiting for ACK to {pf.opcode}, but machine entered "
                                "armed screen (ui_state=31). Attempted 8017 unload; retry cleanly."
                            ),
                            exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                            hint="Verify xBloom Studio returned to home screen before retrying load.",
                            retryable=True,
                            details={
                                "opcode": pf.opcode,
                                "ui_state": probe_ui,
                                "machine_may_be_armed": not unloaded,
                                "unload_acked": unloaded,
                            },
                        ) from exc
                    if probe_ui in spec.ACTIVITY_IDLE_CODES:
                        await self._wait_quiet_after_handshake(1.5)
                        _check_loading_safety()
                        prev_held_seq = self._held_31_seq
                        try:
                            await self._send_and_await_ack(
                                raw_frame,
                                expected_opcode=pf.opcode,
                                allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                                operation="load",
                                max_attempts=1,
                            )
                            acked.append(pf.opcode)
                            recipe_frame_acked = True
                        except XBarError as retry_exc:
                            self.state.brew = BrewState.REJECTED
                            unloaded = await self.unload_recipe()
                            raise XBarError(
                                retry_exc.code,
                                retry_exc.message,
                                exit_code=retry_exc.exit_code,
                                hint=retry_exc.hint,
                                retryable=retry_exc.retryable,
                                details={
                                    **retry_exc.details,
                                    "machine_may_be_armed": not unloaded,
                                    "unload_acked": unloaded,
                                },
                            ) from retry_exc
                    else:
                        self.state.brew = BrewState.REJECTED
                        unloaded = await self.unload_recipe()
                        raise XBarError(
                            exc.code,
                            f"{exc.message} Machine state after recipe timeout is uncertain.",
                            exit_code=exc.exit_code,
                            hint="Check xBloom Studio display and run `xbar brew cancel` if armed.",
                            retryable=True,
                            details={
                                **exc.details,
                                "ui_state": probe_ui,
                                "machine_may_be_armed": not unloaded,
                                "unload_acked": unloaded,
                            },
                        ) from exc
                else:
                    self.state.brew = BrewState.REJECTED
                    confirmed_idle = False
                    unloaded = False
                    if not self.transport.simulated and self.transport.is_connected:
                        if exc.code == ErrorCode.E_DEVICE_REFUSED:
                            # Wait briefly in case firmware transitions to 31 after refusal, then verify
                            await asyncio.sleep(0.6)
                            with contextlib.suppress(Exception):
                                ref_snap = await self.refresh_info(require_fresh=True)
                                if ref_snap.ui_state in spec.ACTIVITY_IDLE_CODES:
                                    confirmed_idle = True
                                elif ref_snap.ui_state == spec.ACTIVITY_HELD_CODE:
                                    unloaded = await self.unload_recipe()
                                    confirmed_idle = unloaded
                        elif recipe_frame_sent:
                            unloaded = await self.unload_recipe()
                            confirmed_idle = unloaded
                    elif self.transport.simulated and exc.code == ErrorCode.E_DEVICE_REFUSED:
                        confirmed_idle = True

                    # Conservative: once 8001/8004 was written, report machine_may_be_armed=True
                    # unless the machine was explicitly confirmed back at idle home screen.
                    may_be_armed = bool(recipe_frame_sent and not confirmed_idle)
                    raise XBarError(
                        exc.code,
                        exc.message,
                        exit_code=exc.exit_code,
                        hint=exc.hint,
                        retryable=exc.retryable,
                        details={
                            **exc.details,
                            "machine_may_be_armed": may_be_armed,
                            "unload_acked": unloaded,
                        },
                    ) from exc

        # Post-load arm confirmation & two-layer grind readback
        readback_grind: int | None = None
        readback_status: Literal[
            "verified", "deferred", "inconclusive", "mismatch", "unavailable", "not_applicable"
        ] = "not_applicable"

        if not self.transport.simulated:
            # Layer 1 (real BLE): wait up to 1.2s for 8023=31 (observed ~420ms after 8001 ACK).
            # When 8023=31 is STILL the live state after a 0.15s settle margin, confirm armed
            # without sending a redundant 8100 refresh right before 8002. If activity drifted
            # (e.g. 31 -> 1 user exit or fault), fall back to fresh 40521 verification!
            if self._held_31_seq <= prev_held_seq:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(1.2), self._activity_cond:
                        await self._activity_cond.wait_for(
                            lambda: self._held_31_seq > prev_held_seq
                        )
            need_grind_info = bool(
                verify_grind_readback
                and recipe.grinder.enabled
                and recipe.grinder.size is not None
                and pre_load_grind is None
            )
            fast_armed_confirmed = False
            if self._held_31_seq > prev_held_seq and not need_grind_info:
                await asyncio.sleep(0.15)
                fast_armed_confirmed = (
                    self.state.activity == spec.ACTIVITY_HELD_CODE
                    and self.state.held_31_seen
                    and self.state.fault_code is None
                    and self.state.brew == BrewState.LOADING
                )
            if fast_armed_confirmed:
                self.state.ui_state = spec.ACTIVITY_HELD_CODE
                if (
                    verify_grind_readback
                    and recipe.grinder.enabled
                    and recipe.grinder.size is not None
                ):
                    readback_grind = pre_load_grind
                    readback_status = (
                        "inconclusive" if readback_grind == recipe.grinder.size else "deferred"
                    )
            else:
                try:
                    fresh_snap = await self.refresh_info(require_fresh=True)
                except XBarError as exc:
                    self.state.brew = BrewState.REJECTED
                    unloaded = await self.unload_recipe() if recipe_frame_acked else False
                    raise XBarError(
                        exc.code,
                        f"{exc.message} Post-load status could not be confirmed; DO NOT START BREW!",
                        exit_code=exc.exit_code,
                        hint="Verify machine state on physical display before touching the dial.",
                        details={
                            **exc.details,
                            "expected_grind": recipe.grinder.size
                            if recipe.grinder.enabled
                            else None,
                            "readback_status": "unavailable",
                            "machine_may_be_armed": not unloaded,
                            "unload_acked": unloaded,
                        },
                    ) from exc

                armed_confirmed = (
                    fresh_snap.ui_state == spec.ACTIVITY_HELD_CODE
                    or self.state.brew == BrewState.BREWING
                )
                if not armed_confirmed:
                    self.state.brew = BrewState.REJECTED
                    unloaded = await self.unload_recipe() if recipe_frame_acked else False
                    raise XBarError(
                        ErrorCode.E_DEVICE_REFUSED,
                        (
                            f"Recipe frame {recipe_opcode} ACKed, but machine did not enter armed state "
                            f"(ui_state={fresh_snap.ui_state}). DO NOT START BREW!"
                        ),
                        exit_code=ExitCode.DEVICE_REFUSED,
                        hint="Inspect xBloom Studio display and retry load.",
                        details={
                            "recipe_opcode": recipe_opcode,
                            "ui_state": fresh_snap.ui_state,
                            "machine_may_be_armed": not unloaded,
                            "unload_acked": unloaded,
                        },
                    )

                # Layer 2 (real BLE): 40521 byte 37 reflects physical burr position until brew starts;
                # LED screen displays target grind|ratio|▶ immediately while firmware rejects bad commit gates (0x400000).
                if (
                    verify_grind_readback
                    and recipe.grinder.enabled
                    and recipe.grinder.size is not None
                ):
                    readback_grind = fresh_snap.grind_size_current
                    if readback_grind is None:
                        self.state.brew = BrewState.REJECTED
                        unloaded = await self.unload_recipe() if recipe_frame_acked else False
                        raise XBarError(
                            ErrorCode.E_MACHINE_INFO_INVALID,
                            "Fresh MachineInfo lacks grind_size_current byte; cannot verify machine status.",
                            exit_code=ExitCode.STATE_UNKNOWN,
                            hint="Inspect the grind setting directly on xBloom Studio before starting.",
                            details={
                                "expected_grind": recipe.grinder.size,
                                "readback_status": "unavailable",
                                "machine_may_be_armed": not unloaded,
                                "unload_acked": unloaded,
                            },
                        )
                    if readback_grind == recipe.grinder.size:
                        readback_status = (
                            "verified" if pre_load_grind != recipe.grinder.size else "inconclusive"
                        )
                    else:
                        readback_status = "deferred"
        elif verify_grind_readback and recipe.grinder.enabled and recipe.grinder.size is not None:
            # Simulated / replay transport strict grind readback check
            try:
                fresh_snap = await self.refresh_info(require_fresh=True)
            except XBarError as exc:
                self.state.brew = BrewState.REJECTED
                unloaded = await self.unload_recipe() if recipe_frame_acked else False
                raise XBarError(
                    exc.code,
                    f"{exc.message} Post-load grind readback could not be confirmed; DO NOT START BREW!",
                    exit_code=exc.exit_code,
                    hint="Verify machine state on physical display before touching the dial.",
                    details={
                        **exc.details,
                        "expected_grind": recipe.grinder.size,
                        "readback_status": "unavailable",
                        "machine_may_be_armed": not unloaded,
                        "unload_acked": unloaded,
                    },
                ) from exc

            readback_grind = fresh_snap.grind_size_current
            if readback_grind is None:
                self.state.brew = BrewState.REJECTED
                unloaded = await self.unload_recipe() if recipe_frame_acked else False
                raise XBarError(
                    ErrorCode.E_MACHINE_INFO_INVALID,
                    "Fresh MachineInfo lacks grind_size_current byte; cannot confirm grind commit. DO NOT START BREW!",
                    exit_code=ExitCode.STATE_UNKNOWN,
                    hint="Inspect the grind setting directly on xBloom Studio before starting.",
                    details={
                        "expected_grind": recipe.grinder.size,
                        "readback_status": "unavailable",
                        "machine_may_be_armed": not unloaded,
                        "unload_acked": unloaded,
                    },
                )
            if readback_grind != recipe.grinder.size:
                self.state.brew = BrewState.REJECTED
                unloaded = await self.unload_recipe() if recipe_frame_acked else False
                raise XBarError(
                    ErrorCode.E_GRIND_NOT_COMMITTED,
                    (
                        f"Grind readback mismatch after load: expected {recipe.grinder.size}, "
                        f"machine still reports {readback_grind}. DO NOT START BREW!"
                    ),
                    exit_code=ExitCode.DEVICE_REFUSED,
                    hint="Verify Pro mode, firmware version, and float32 commit gate before retrying.",
                    details={
                        "expected_grind": recipe.grinder.size,
                        "readback_grind": readback_grind,
                        "readback_status": "mismatch",
                        "recipe_opcode": recipe_opcode,
                        "machine_may_be_armed": not unloaded,
                        "unload_acked": unloaded,
                    },
                )
            readback_status = "verified"

        if self.state.fault_code is not None:
            self.state.brew = BrewState.REJECTED
            unloaded = await self.unload_recipe() if recipe_frame_acked else False
            raise XBarError(
                ErrorCode.E_DEVICE_FAULT,
                f"Device reported fault {self.state.fault_code} during recipe load; refusing armed confirmation.",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={
                    "fault_code": self.state.fault_code,
                    "unload_acked": unloaded,
                    "machine_may_be_armed": not unloaded,
                },
            )

        # Only promote LOADING -> ARMED if live events did not already advance brew state
        if self.state.brew == BrewState.LOADING:
            self.state.brew = BrewState.ARMED
        self.state.acknowledged_opcodes = list(acked)

        assert self._device is not None
        return LoadOutcome(
            device=self._device,
            state=self.state,
            load_state=BrewState.ARMED,
            acknowledged_opcodes=acked,
            readback_grind=readback_grind,
            readback_status=readback_status,
            start_command_sent=False,
        )

    async def _abort_armed_before_execute(self, stop_file: Path) -> None:
        """Consume a stop_file arriving before 8002, unload via 8017, write real result, and raise."""
        req_id = _read_stop_request_id(stop_file)
        with contextlib.suppress(OSError):
            stop_file.unlink()
        unloaded = await self.unload_recipe()
        if unloaded:
            self.state.brew = BrewState.ABORTED
        _write_stop_result(
            stop_file,
            request_id=req_id,
            ok=unloaded,
            opcode_sent=spec.CMD_QUIT_RECIPE if unloaded else None,
            state=self.state.brew.value,
            error=None if unloaded else "Failed to confirm 8017 recipe unload before start.",
        )
        raise XBarError(
            ErrorCode.E_SAFETY_POLICY,
            "Stop requested before 8002 execute; aborted start and unloaded armed recipe via 8017."
            if unloaded
            else "Stop requested before 8002 execute, but 8017 unload was NOT confirmed! Verify machine screen.",
            exit_code=ExitCode.SAFETY_REJECTED if unloaded else ExitCode.STATE_UNKNOWN,
            hint="Verify xBloom Studio returned to home screen."
            if unloaded
            else "Clear the armed recipe directly on xBloom Studio.",
            details={
                "stop_requested": True,
                "unload_acked": unloaded,
                "machine_may_be_armed": not unloaded,
                "start_command_sent": False,
                "brew_may_be_running": False,
            },
        )

    async def _assert_ready_to_execute(self, stop_file: Path | None) -> None:
        """Re-verify every safety gate immediately before writing CMD_EXECUTE (8002).

        Must be called with ZERO subsequent ``await asyncio.sleep`` before writing 8002.
        """
        if stop_file is not None and stop_file.exists():
            await self._abort_armed_before_execute(stop_file)
        if self.state.brew in (BrewState.BREWING, BrewState.PAUSED):
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                f"Cannot execute brew: machine already transitioned to {self.state.brew.value}.",
                exit_code=ExitCode.SAFETY_REJECTED,
                details={
                    "brew_state": self.state.brew.value,
                    "ui_state": self.state.ui_state,
                    "activity": self.state.activity,
                    "brew_may_be_running": True,
                },
            )
        if self.state.fault_code is not None:
            self.state.brew = BrewState.REJECTED
            unloaded = await self.unload_recipe()
            raise XBarError(
                ErrorCode.E_DEVICE_FAULT,
                f"Refusing to start brew: active device fault code {self.state.fault_code}.",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={
                    "fault_code": self.state.fault_code,
                    "unload_acked": unloaded,
                    "machine_may_be_armed": not unloaded,
                    "brew_may_be_running": False,
                },
            )
        if self.state.water_enough is False:
            self.state.brew = BrewState.REJECTED
            unloaded = await self.unload_recipe()
            raise XBarError(
                ErrorCode.E_DEVICE_LOW_WATER,
                "Refusing to start brew: machine reports insufficient water.",
                exit_code=ExitCode.DEVICE_REFUSED,
                hint="Refill the xBloom Studio water tank before retrying.",
                details={
                    "unload_acked": unloaded,
                    "machine_may_be_armed": not unloaded,
                    "brew_may_be_running": False,
                },
            )
        if self.state.last_scale_g is not None and self.state.last_scale_g < -50.0:
            self.state.brew = BrewState.REJECTED
            unloaded = await self.unload_recipe()
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                (
                    f"Scale reading dropped to {self.state.last_scale_g:.1f}g after tare; "
                    "cup may have been removed! Refusing to send 8002."
                ),
                exit_code=ExitCode.SAFETY_REJECTED,
                hint="Place the cup back on the xBloom Studio scale and retry.",
                details={
                    "last_scale_g": self.state.last_scale_g,
                    "unload_acked": unloaded,
                    "machine_may_be_armed": not unloaded,
                    "brew_may_be_running": False,
                },
            )
        if self.state.brew != BrewState.ARMED:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                f"Cannot execute brew: machine must be ARMED in this session, got {self.state.brew.value}.",
                exit_code=ExitCode.SAFETY_REJECTED,
                details={
                    "brew_state": self.state.brew.value,
                    "ui_state": self.state.ui_state,
                    "activity": self.state.activity,
                    "brew_may_be_running": self.state.brew in (BrewState.BREWING, BrewState.PAUSED),
                },
            )
        if not self.transport.simulated and (
            self.state.ui_state != spec.ACTIVITY_HELD_CODE
            or self._last_armed_31_tick <= self._last_left_armed_tick
        ):
            self.state.brew = BrewState.REJECTED
            unloaded = await self.unload_recipe()
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                (
                    "Refusing to send 8002: machine is no longer on the armed screen "
                    f"(ui_state={self.state.ui_state}, activity={self.state.activity})."
                ),
                exit_code=ExitCode.SAFETY_REJECTED,
                hint="Verify xBloom Studio display before retrying.",
                details={
                    "ui_state": self.state.ui_state,
                    "activity": self.state.activity,
                    "unload_acked": unloaded,
                    "machine_may_be_armed": not unloaded,
                    "brew_may_be_running": False,
                },
            )

    async def execute_armed_recipe(self, *, stop_file: Path | None = None) -> ExecuteOutcome:
        """Emit CMD_EXECUTE (8002) for a recipe armed in THIS session.

        Only reachable from opt-in `brew start` after `allow_remote_start=true` gate.
        Waits any remaining post-handshake quiet gap FIRST, then checks ``stop_file``,
        ARMED/ui_state=31, water, faults, and scale anti-evidence immediately before 8002
        with zero intervening sleep. Never blindly resends 8002 on timeout.
        """
        if self.state.brew != BrewState.ARMED:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                f"Cannot execute brew: machine must be ARMED in this session, got {self.state.brew.value}.",
                exit_code=ExitCode.SAFETY_REJECTED,
                details={
                    "brew_state": self.state.brew.value,
                    "ui_state": self.state.ui_state,
                    "activity": self.state.activity,
                    "brew_may_be_running": self.state.brew in (BrewState.BREWING, BrewState.PAUSED),
                },
            )
        if stop_file is not None and stop_file.exists():
            await self._abort_armed_before_execute(stop_file)

        # Wait any remaining post-8100 quiet gap BEFORE final checks (0ms on normal 8023=31 path)
        await self._wait_quiet_after_handshake(1.5)
        await self._assert_ready_to_execute(stop_file)

        execute_frame = xbloom_adapter.build_execute_frame()
        prev_start_seq = self._brew_start_seq
        acknowledged = False
        # Start fresh water tracking for this cup so any leftover IDLE 40523 value never leaks across cups
        self._cup_water_active = False
        self.state.reported_water_ml = None

        try:
            await self._send_and_await_ack(
                execute_frame,
                expected_opcode=spec.CMD_EXECUTE,
                allowed_opcodes=spec.ALLOWED_START_OPCODES,
                operation="brew_start",
                max_attempts=1,
            )
            acknowledged = True
        except XBarError as exc:
            if not self.transport.simulated and exc.code == ErrorCode.E_COMMAND_TIMEOUT:
                if self._brew_start_seq > prev_start_seq or self.state.brew == BrewState.BREWING:
                    self.state.brew = BrewState.BREWING
                    return ExecuteOutcome(
                        opcode_sent=spec.CMD_EXECUTE,
                        state=self.state.brew,
                        confirmed_running=True,
                        acknowledged=False,
                    )
                probe_ui: int | None = None
                with contextlib.suppress(Exception):
                    probe_snap = await self.refresh_info(require_fresh=True)
                    probe_ui = probe_snap.ui_state
                if (
                    probe_ui in spec.ACTIVITY_BUSY_CODES
                    or self._brew_start_seq > prev_start_seq
                    or self.state.brew == BrewState.BREWING
                ):
                    self.state.brew = BrewState.BREWING
                    return ExecuteOutcome(
                        opcode_sent=spec.CMD_EXECUTE,
                        state=self.state.brew,
                        confirmed_running=True,
                        acknowledged=False,
                    )
                if probe_ui == spec.ACTIVITY_HELD_CODE and self._brew_start_seq == prev_start_seq:
                    if stop_file is not None and stop_file.exists():
                        await self._abort_armed_before_execute(stop_file)
                    await self._wait_quiet_after_handshake(1.5)
                    if (
                        self._brew_start_seq > prev_start_seq
                        or self.state.brew == BrewState.BREWING
                    ):
                        self.state.brew = BrewState.BREWING
                        return ExecuteOutcome(
                            opcode_sent=spec.CMD_EXECUTE,
                            state=self.state.brew,
                            confirmed_running=True,
                            acknowledged=False,
                        )
                    await self._assert_ready_to_execute(stop_file)
                    try:
                        await self._send_and_await_ack(
                            execute_frame,
                            expected_opcode=spec.CMD_EXECUTE,
                            allowed_opcodes=spec.ALLOWED_START_OPCODES,
                            operation="brew_start",
                            max_attempts=1,
                        )
                        acknowledged = True
                    except XBarError as retry_exc:
                        if (
                            self._brew_start_seq > prev_start_seq
                            or self.state.brew == BrewState.BREWING
                        ):
                            self.state.brew = BrewState.BREWING
                            return ExecuteOutcome(
                                opcode_sent=spec.CMD_EXECUTE,
                                state=self.state.brew,
                                confirmed_running=True,
                                acknowledged=False,
                            )
                        raise XBarError(
                            retry_exc.code,
                            f"{retry_exc.message} Machine brew status is uncertain; check display before retrying.",
                            exit_code=ExitCode.STATE_UNKNOWN,
                            hint="Check xBloom Studio physical display; do NOT blindly retry if brewing started.",
                            retryable=False,
                            details={**retry_exc.details, "brew_may_be_running": True},
                        ) from retry_exc
                else:
                    raise XBarError(
                        exc.code,
                        f"{exc.message} Machine brew status after 8002 timeout is uncertain.",
                        exit_code=ExitCode.STATE_UNKNOWN,
                        hint="Check xBloom Studio physical display before retrying.",
                        retryable=False,
                        details={
                            **exc.details,
                            "ui_state": probe_ui,
                            "brew_may_be_running": True,
                        },
                    ) from exc
            elif exc.code == ErrorCode.E_DEVICE_REFUSED:
                unloaded = await self.unload_recipe()
                if unloaded:
                    self.state.brew = BrewState.REJECTED
                raise XBarError(
                    exc.code,
                    exc.message,
                    exit_code=exc.exit_code,
                    hint=exc.hint,
                    details={
                        **exc.details,
                        "unload_acked": unloaded,
                        "machine_may_be_armed": not unloaded,
                        "brew_may_be_running": False,
                    },
                ) from exc
            else:
                raise

        if self._brew_start_seq <= prev_start_seq:
            wait_s = 0.05 if self.transport.simulated else 2.5
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(wait_s), self._activity_cond:
                    await self._activity_cond.wait_for(
                        lambda: self._brew_start_seq > prev_start_seq
                    )

        # Compute confirmed_running BEFORE promoting ARMED -> BREWING so unconfirmed 8002 reports False
        confirmed_running = self._brew_start_seq > prev_start_seq or self.state.brew in (
            BrewState.BREWING,
            BrewState.COMPLETED,
        )
        if self.state.brew == BrewState.ARMED:
            self.state.brew = BrewState.BREWING
        if spec.CMD_EXECUTE not in self.state.acknowledged_opcodes:
            self.state.acknowledged_opcodes.append(spec.CMD_EXECUTE)

        return ExecuteOutcome(
            opcode_sent=spec.CMD_EXECUTE,
            state=self.state.brew,
            confirmed_running=confirmed_running,
            acknowledged=acknowledged,
        )

    async def sync_presets(
        self,
        manifest: SlotManifest,
        slot_recipes: dict[SlotName, Recipe],
        *,
        plan: CommandPlan | None = None,
        config_water_source: str = "tank",
        auto_switch_pro: bool = False,
    ) -> list[int]:
        """Write all three preset slots A, B, and C sequentially using cmd 11510.

        Tracks per-slot progress and raises ``E_PRESET_PARTIAL_SYNC`` if any slot fails
        after an earlier slot has already been acknowledged.
        """
        if self.state.last_machine_info is None:
            await self.refresh_info()

        # On post-sleep/post-brew wake, 40521 can arrive with a transitional code before 8023=1.
        # Safely wait & re-read read-only 8100 ONLY when UNKNOWN with no fault (never for 31/busy).
        if self.state.brew == BrewState.UNKNOWN and self.state.fault_code is None:
            await self._settle_unknown_state_before_write()

        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)

        max_slot_water = max(r.planned_water_ml for r in slot_recipes.values())
        self.state.assert_can_load(
            require_pro_mode=True,
            planned_water_ml=max_slot_water,
            config_water_source=config_water_source,
        )
        await self._wait_for_session_settle()
        self.state.assert_can_load(
            require_pro_mode=True,
            planned_water_ml=max_slot_water,
            config_water_source=config_water_source,
        )

        # Build or unpack exact verified 3-slot frames
        if plan is not None:
            if len(plan.frames) != len(spec.SLOT_NAMES):
                raise XBarError(
                    ErrorCode.E_SAFETY_POLICY,
                    f"Preset plan must contain exactly 3 slot frames, got {len(plan.frames)}.",
                    exit_code=ExitCode.SAFETY_REJECTED,
                )
            slot_frames = [bytes.fromhex(f.hex) for f in plan.frames]
        else:
            slot_frames = [
                xbloom_adapter.build_slot_write_frame(
                    s, slot_recipes[s], scale_on=manifest.slots[s].scale
                )
                for s in spec.SLOT_NAMES
            ]

        # Pre-check frame sizes against transport capabilities before sending slot A
        max_wwr = self.transport.capabilities().max_write_without_response
        for idx, raw in enumerate(slot_frames):
            if len(raw) > max_wwr:
                raise XBarError(
                    ErrorCode.E_WIRE_ROUNDTRIP,
                    f"Preset slot {spec.SLOT_NAMES[idx]} frame ({len(raw)}B) exceeds BLE limit ({max_wwr}B).",
                    exit_code=ExitCode.DEVICE_REFUSED,
                )

        acked: list[int] = [spec.CMD_HANDSHAKE]
        slot_status: dict[str, str] = {s: "pending" for s in spec.SLOT_NAMES}

        # NEVER retry 11510: all three slots A/B/C share opcode 11510, so a late ACK from
        # an earlier slot could falsely satisfy the next slot's waiter.
        for slot_name, frame in zip(spec.SLOT_NAMES, slot_frames, strict=True):
            try:
                self.state.assert_can_load(
                    require_pro_mode=True,
                    planned_water_ml=slot_recipes[slot_name].planned_water_ml,
                    config_water_source=config_water_source,
                )
                await self._send_and_await_ack(
                    frame,
                    expected_opcode=spec.CMD_SLOT_RECIPE_SEND,
                    allowed_opcodes=spec.ALLOWED_PRESET_OPCODES,
                    operation="preset_sync",
                    max_attempts=1,
                )
                slot_status[slot_name] = "acknowledged"
                acked.append(spec.CMD_SLOT_RECIPE_SEND)
                if not self.transport.simulated:
                    await asyncio.sleep(0.1)
            except XBarError as exc:
                slot_status[slot_name] = "failed"
                acknowledged_slots = [s for s, st in slot_status.items() if st == "acknowledged"]
                if acknowledged_slots:
                    raise XBarError(
                        ErrorCode.E_PRESET_PARTIAL_SYNC,
                        (
                            f"Preset sync failed on slot {slot_name} after acknowledging {acknowledged_slots}: "
                            f"{exc.message}. Machine slots may be inconsistent or stuck on 'RETRY'."
                        ),
                        exit_code=exc.exit_code,
                        hint="Re-run full 3-slot `xbar preset sync` once BLE stability is restored.",
                        retryable=True,
                        details={
                            "slot_status": slot_status,
                            "acknowledged_slots": acknowledged_slots,
                            "failed_slot": slot_name,
                            "plan_hash": plan.plan_hash if plan else None,
                            "underlying_error": exc.code.value,
                        },
                    ) from exc
                if not self.transport.simulated and exc.code == ErrorCode.E_COMMAND_TIMEOUT:
                    raise XBarError(
                        exc.code,
                        f"{exc.message} Slot {slot_name} write may have been received by the machine.",
                        exit_code=exc.exit_code,
                        hint="Re-run full 3-slot `xbar preset sync` once BLE stability is restored.",
                        retryable=True,
                        details={
                            **exc.details,
                            "failed_slot": slot_name,
                            "slot_may_be_written": True,
                        },
                    ) from exc
                raise
        return acked

    async def cancel_brew(self) -> int:
        """Unload armed recipe (8017) or stop active brew (40519).

        Refreshes status when cold state is UNKNOWN, confirms return to idle (1/65) or
        abandoned (40513) on real BLE, and falls back from 8017 to 40519 on HELD_UNKNOWN.
        """
        if self.state.last_machine_info is None or self.state.brew == BrewState.UNKNOWN:
            with contextlib.suppress(XBarError):
                await self.refresh_info(require_fresh=True)

        if self.state.brew in (BrewState.ARMED, BrewState.HELD_UNKNOWN) or (
            self.state.ui_state == spec.ACTIVITY_HELD_CODE
            and self.state.brew not in (BrewState.BREWING, BrewState.PAUSED)
        ):
            was_held_unknown = self.state.brew == BrewState.HELD_UNKNOWN
            unloaded = await self.unload_recipe()
            if unloaded:
                self.state.brew = BrewState.ABORTED
                return spec.CMD_QUIT_RECIPE
            if not was_held_unknown:
                raise XBarError(
                    ErrorCode.E_COMMAND_TIMEOUT,
                    "Failed to confirm recipe unload via 8017; verify xBloom Studio display.",
                    exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                    hint="Clear the armed screen directly on xBloom Studio or retry `xbar brew cancel`.",
                    retryable=True,
                )

        frame = xbloom_adapter.build_cancel_brew_frame()
        prev_idle_seq = self._idle_activity_seq
        prev_abandoned_seq = self._abandoned_seq
        try:
            await self._send_and_await_ack(
                frame,
                expected_opcode=spec.CMD_BREW_STOP,
                allowed_opcodes=frozenset({spec.CMD_BREW_STOP}),
                operation="cancel",
            )
        except XBarError as exc:
            if not self.transport.simulated and exc.code == ErrorCode.E_COMMAND_TIMEOUT:
                await asyncio.sleep(1.8)
                await self._send_and_await_ack(
                    frame,
                    expected_opcode=spec.CMD_BREW_STOP,
                    allowed_opcodes=frozenset({spec.CMD_BREW_STOP}),
                    operation="cancel",
                )
            else:
                raise

        if not self.transport.simulated:
            if (
                self._idle_activity_seq <= prev_idle_seq
                and self._abandoned_seq <= prev_abandoned_seq
            ):
                with contextlib.suppress(TimeoutError):
                    async with (
                        asyncio.timeout(min(1.5, max(0.05, self.command_timeout_s))),
                        self._activity_cond,
                    ):
                        await self._activity_cond.wait_for(
                            lambda: (
                                self._idle_activity_seq > prev_idle_seq
                                or self._abandoned_seq > prev_abandoned_seq
                            )
                        )
            confirmed = (
                self._idle_activity_seq > prev_idle_seq or self._abandoned_seq > prev_abandoned_seq
            )
            if not confirmed:
                snap = await self.refresh_info(require_fresh=True)
                confirmed = snap.ui_state in spec.ACTIVITY_IDLE_CODES
            if not confirmed:
                raise XBarError(
                    ErrorCode.E_COMMAND_TIMEOUT,
                    (
                        "Stop command 40519 ACKed, but machine did not confirm return to idle "
                        f"(ui_state={self.state.ui_state}). Verify xBloom Studio directly!"
                    ),
                    exit_code=ExitCode.STATE_UNKNOWN,
                    hint="Stop directly on xBloom Studio physical controls or power off if active.",
                    retryable=True,
                    details={"opcode_sent": spec.CMD_BREW_STOP, "ui_state": self.state.ui_state},
                )

        self.state.brew = BrewState.ABORTED
        return spec.CMD_BREW_STOP

    async def watch_events(
        self,
        *,
        duration_s: float = 10.0,
        stop_on_terminal_brew: bool = True,
        stop_file: Path | None = None,
        silence_timeout_s: float | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> WatchSummary:
        """Collect decoded live telemetry events with disconnect detection, stop-file polling,
        pause-aware deadline extension, 40512 weight-stability settle, and brew-time tracking.

        Measures ``brew_duration_s`` strictly from brew-start (40502 / 40510 / busy activity)
        to brew-end (40512 ENJOY / 40513 ABANDONED) rather than including pre-press wait time.
        """
        started = time.monotonic()
        deadline = started + duration_s
        last_loop_at = started
        last_event_at = started
        pause_extension_s = 0.0
        events: list[dict[str, Any]] = []
        end_reason: Literal[
            "completed_duration",
            "brew_completed",
            "brew_aborted",
            "stop_requested",
            "fault",
            "link_lost",
            "cancelled",
        ] = "completed_duration"
        brew_started_at: float | None = None
        brew_ended_at: float | None = None
        terminal_deadline: float | None = None
        enjoy_at: float | None = None
        settle_deadline: float | None = None
        last_settle_weight: float | None = None
        weight_stable_since: float | None = None
        seen_post_enjoy_weight = False
        seen_pour_activity = False
        min_enjoy_wait_s = 0.05 if self.transport.simulated else 2.5
        no_scale_enjoy_wait_s = 0.05 if self.transport.simulated else 4.0
        stable_window_s = 0.05 if self.transport.simulated else 2.0

        try:
            while True:
                now = time.monotonic()
                if self.state.brew == BrewState.PAUSED and pause_extension_s < 600.0:
                    dt = max(0.0, now - last_loop_at)
                    deadline += dt
                    pause_extension_s += dt
                last_loop_at = now

                if stop_file is not None and stop_file.exists():
                    req_id = _read_stop_request_id(stop_file)
                    with contextlib.suppress(OSError):
                        stop_file.unlink()
                    try:
                        opcode_sent = await self.cancel_brew()
                    except Exception as stop_exc:
                        _write_stop_result(
                            stop_file,
                            request_id=req_id,
                            ok=False,
                            state=self.state.brew.value,
                            error=str(stop_exc),
                        )
                        # Keep watching & connected so user can retry stop without dropping BLE!
                        last_event_at = time.monotonic()
                        continue
                    _write_stop_result(
                        stop_file,
                        request_id=req_id,
                        ok=True,
                        opcode_sent=opcode_sent,
                        state=self.state.brew.value,
                    )
                    end_reason = "stop_requested"
                    break

                if enjoy_at is not None:
                    elapsed_since_enjoy = now - enjoy_at
                    if elapsed_since_enjoy >= min_enjoy_wait_s:
                        if (
                            seen_post_enjoy_weight
                            and weight_stable_since is not None
                            and (now - weight_stable_since) >= stable_window_s
                        ):
                            end_reason = "brew_completed"
                            break
                        if (
                            not seen_post_enjoy_weight
                            and elapsed_since_enjoy >= no_scale_enjoy_wait_s
                        ):
                            end_reason = "brew_completed"
                            break
                    if settle_deadline is not None and now >= settle_deadline:
                        end_reason = "brew_completed"
                        break

                if (
                    silence_timeout_s is not None
                    and self.state.brew != BrewState.PAUSED
                    and enjoy_at is None
                    and terminal_deadline is None
                ):
                    # Before first water/bloom frame, grinding & arm travel can stay silent >15s
                    eff_silence_s = (
                        max(silence_timeout_s, 60.0)
                        if (not seen_pour_activity and silence_timeout_s >= 5.0)
                        else silence_timeout_s
                    )
                    if (now - last_event_at) >= eff_silence_s:
                        self.state.brew = BrewState.UNKNOWN
                        end_reason = "link_lost"
                        break

                eff_deadline = deadline
                if terminal_deadline is not None:
                    eff_deadline = min(eff_deadline, terminal_deadline)
                if settle_deadline is not None:
                    eff_deadline = min(eff_deadline, settle_deadline)

                remaining = eff_deadline - now
                if remaining <= 0:
                    if enjoy_at is not None:
                        end_reason = "brew_completed"
                    elif terminal_deadline is not None:
                        if self.state.fault_code is not None:
                            end_reason = "fault"
                        elif self.state.brew == BrewState.COMPLETED:
                            end_reason = "brew_completed"
                        else:
                            end_reason = "brew_aborted"
                    else:
                        end_reason = "completed_duration"
                    break
                if not self.transport.is_connected and self._telemetry_queue.empty():
                    end_reason = "link_lost"
                    break
                try:
                    ev = await asyncio.wait_for(
                        self._telemetry_queue.get(), timeout=min(remaining, 0.25)
                    )
                    if ev is None:
                        end_reason = "link_lost"
                        break
                    events.append(ev)
                    ev_now = time.monotonic()
                    last_event_at = ev_now
                    if on_event is not None:
                        with contextlib.suppress(Exception):
                            on_event(ev)
                    ev_cmd = ev.get("cmd")
                    if ev_cmd in (spec.NOTIFY_WATER_VOLUME, spec.NOTIFY_BLOOM):
                        seen_pour_activity = True
                    if brew_started_at is None and (
                        ev_cmd in (40502, spec.NOTIFY_BLOOM)
                        or (
                            ev_cmd == spec.NOTIFY_MACHINE_ACTIVITY
                            and ev.get("activity") in spec.ACTIVITY_BUSY_CODES
                        )
                    ):
                        brew_started_at = ev_now
                    if enjoy_at is not None and ev_cmd in (
                        spec.NOTIFY_WEIGHT_2,
                        spec.NOTIFY_WEIGHT_ALT,
                    ):
                        wt = next(
                            (ev[k] for k in ("weight_g", "weight") if ev.get(k) is not None),
                            None,
                        )
                        if wt is not None:
                            with contextlib.suppress(TypeError, ValueError):
                                wt_f = float(wt)
                                seen_post_enjoy_weight = True
                                if (
                                    last_settle_weight is None
                                    or abs(wt_f - last_settle_weight) >= 0.5
                                ):
                                    last_settle_weight = wt_f
                                    weight_stable_since = ev_now
                    if ev_cmd == spec.NOTIFY_ENJOY:
                        if brew_ended_at is None:
                            brew_ended_at = ev_now
                        if stop_on_terminal_brew and enjoy_at is None:
                            enjoy_at = ev_now
                            settle_deadline = ev_now + (0.05 if self.transport.simulated else 20.0)
                            last_settle_weight = self.state.last_scale_g
                            weight_stable_since = ev_now
                    elif (
                        ev_cmd == spec.NOTIFY_BREW_ABANDONED or ev_cmd in spec.NOTIFY_FAULT_OPCODES
                    ):
                        if brew_ended_at is None:
                            brew_ended_at = ev_now
                        if stop_on_terminal_brew and terminal_deadline is None:
                            grace_s = 0.05 if self.transport.simulated else 1.5
                            terminal_deadline = ev_now + grace_s
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            end_reason = "cancelled"

        brew_duration_s: float | None = None
        if brew_started_at is not None:
            end_ts = brew_ended_at if brew_ended_at is not None else time.monotonic()
            brew_duration_s = round(max(0.0, end_ts - brew_started_at), 3)

        return WatchSummary(
            events=events,
            actual_duration_s=round(time.monotonic() - started, 3),
            brew_duration_s=brew_duration_s,
            end_reason=end_reason,
            crc_error_count=self._crc_error_count,
            final_brew_state=self.state.brew,
            reported_water_ml=self.state.reported_water_ml,
            last_scale_g=self.state.last_scale_g,
        )

    async def _send_and_await_ack(
        self,
        frame: bytes,
        *,
        expected_opcode: int,
        allowed_opcodes: frozenset[int],
        operation: str,
        max_attempts: int = 1,
        pre_retry_check: Callable[[], None] | None = None,
        timeout_s: float | None = None,
    ) -> bytes:
        # Final byte-level safety firewall immediately before transport.write
        inspector.assert_safe_frames(
            [frame],
            allowed_opcodes=allowed_opcodes,
            operation=operation,
        )

        attempts = max(1, max_attempts)
        eff_timeout = self.command_timeout_s if timeout_s is None else timeout_s
        reply: bytes | None = None
        async with self._cmd_lock:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bytes] = loop.create_future()
            self._waiters[expected_opcode] = fut
            try:
                for attempt in range(attempts):
                    if attempt > 0:
                        if fut.done():
                            reply = fut.result()
                            break
                        if pre_retry_check is not None:
                            pre_retry_check()
                    try:
                        async with asyncio.timeout(eff_timeout):
                            if self.trace_recorder is not None:
                                self.trace_recorder.record("tx", frame, characteristic="FFE1")
                            await self.transport.write(frame, response=False)
                            reply = await asyncio.shield(fut)
                            break
                    except TimeoutError as exc:
                        if fut.done():
                            reply = fut.result()
                            break
                        if attempt + 1 >= attempts:
                            raise XBarError(
                                ErrorCode.E_COMMAND_TIMEOUT,
                                f"Timed out waiting for ACK to opcode {expected_opcode} during '{operation}'.",
                                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                                hint="Verify xBloom Studio is awake, in Pro mode, and not connected to the mobile app.",
                                retryable=True,
                            ) from exc
                        await asyncio.sleep(0.15)
            finally:
                self._waiters.pop(expected_opcode, None)
                if not fut.done():
                    fut.cancel()

        assert reply is not None
        refusal = xbloom_adapter.reply_refusal(reply)
        if refusal is not None:
            raw_code = xbloom_adapter.refusal_code(reply)
            raise XBarError(
                ErrorCode.E_DEVICE_REFUSED,
                f"Machine refused opcode {expected_opcode} with '{refusal}' (code={raw_code}).",
                exit_code=ExitCode.DEVICE_REFUSED,
                details={"opcode": expected_opcode, "refusal": refusal, "refusal_code": raw_code},
            )
        return reply

    def _on_raw_notification(self, chunk: bytes) -> None:
        frames = self._assembler.feed(chunk)
        for frame in frames:
            if self.trace_recorder is not None:
                self.trace_recorder.record("rx", frame, characteristic="FFE2")
            self._handle_inbound_frame(frame)

    def _handle_inbound_frame(self, frame: bytes) -> None:
        try:
            pf = inspector.parse_frame(frame)
            if not pf.crc_valid:
                self._crc_error_count += 1
                return
        except Exception:
            self._crc_error_count += 1
            return

        self._inbound_frame_count += 1
        decoded = xbloom_adapter.decode_notification(frame)
        if decoded:
            self._apply_decoded_event(decoded, raw_payload=pf.payload)
            telem_ev = dict(decoded)
            telem_ev.pop("serial", None)
            telem_ev["t_ms"] = round(
                (time.monotonic() - self._session_started_monotonic) * 1000.0, 1
            )
            self._telemetry_queue.put_nowait(telem_ev)

        cmd = xbloom_adapter.frame_command_code(frame)
        if cmd is not None and cmd in self._waiters:
            fut = self._waiters[cmd]
            if not fut.done():
                fut.set_result(frame)

    def _notify_info_waiters(self) -> None:
        async def _signal() -> None:
            async with self._info_cond:
                self._info_cond.notify_all()

        with contextlib.suppress(RuntimeError):
            task = asyncio.get_running_loop().create_task(_signal())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    def _notify_activity_waiters(self) -> None:
        async def _signal() -> None:
            async with self._activity_cond:
                self._activity_cond.notify_all()

        with contextlib.suppress(RuntimeError):
            task = asyncio.get_running_loop().create_task(_signal())
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    def _apply_decoded_event(self, ev: dict[str, Any], *, raw_payload: bytes | None = None) -> None:
        cmd = ev.get("cmd")
        if cmd == spec.NOTIFY_MACHINE_INFO:
            self._machine_info_seq += 1
            mode_val = ev.get("mode")
            # Independently validate mode bytes (only 91327856=auto and 00000000=pro are accepted)
            if raw_payload is not None and len(raw_payload) >= 55:
                mode_hex = raw_payload[51:55].hex()
                if mode_hex == "91327856":
                    mode_val = "auto"
                elif mode_hex == "00000000":
                    mode_val = "pro"
                else:
                    mode_val = "unknown"
            snap = MachineInfoSnapshot(
                seq=self._machine_info_seq,
                received_at_monotonic=time.monotonic(),
                serial=ev.get("serial"),
                model=ev.get("model"),
                firmware_version=ev.get("fw_version") or ev.get("firmware_version"),
                mode=mode_val,
                water_enough=bool(ev["water_enough"]) if "water_enough" in ev else None,
                water_source=ev.get("water_source"),
                grind_size_current=(
                    int(ev["grind_size_current"])
                    if ev.get("grind_size_current") is not None
                    else None
                ),
                ui_state=int(ev["ui_state"]) if ev.get("ui_state") is not None else None,
            )
            self.state.apply_machine_info(snap)
            if snap.ui_state == spec.ACTIVITY_HELD_CODE:
                self._event_clock += 1
                self._last_armed_31_tick = self._event_clock
            elif snap.ui_state is not None and snap.ui_state not in spec.ACTIVITY_WAKE_CODES:
                self._event_clock += 1
                self._last_left_armed_tick = self._event_clock
            self._notify_info_waiters()
        elif cmd == spec.NOTIFY_LACK_OF_WATER and "water_enough" in ev:
            self.state.water_enough = bool(ev["water_enough"])
        elif cmd == spec.NOTIFY_MACHINE_ACTIVITY and "activity" in ev:
            act = int(ev["activity"])
            prev_brew_state = self.state.brew
            self.state.apply_activity(act)
            if prev_brew_state != BrewState.BREWING and self.state.brew == BrewState.BREWING:
                self._cup_water_active = False
                self.state.reported_water_ml = None
            if act == spec.ACTIVITY_HELD_CODE:
                self._event_clock += 1
                self._last_armed_31_tick = self._event_clock
                self._held_31_seq += 1
                self._notify_activity_waiters()
            elif act not in spec.ACTIVITY_WAKE_CODES:
                self._event_clock += 1
                self._last_left_armed_tick = self._event_clock
                if act in spec.ACTIVITY_IDLE_CODES:
                    self._idle_activity_seq += 1
                    if act == spec.ACTIVITY_PRO_HOME_CODE:
                        self._pro_home_seq += 1
                    elif act == spec.ACTIVITY_AUTO_HOME_CODE:
                        self._auto_home_seq += 1
                    self._notify_activity_waiters()
                elif act in spec.ACTIVITY_BUSY_CODES:
                    self._brew_start_seq += 1
                    self._notify_activity_waiters()
        elif cmd in (40502, spec.NOTIFY_BLOOM):
            if self.state.brew not in (BrewState.COMPLETED, BrewState.ABORTED, BrewState.REJECTED):
                if self.state.brew != BrewState.BREWING:
                    self._cup_water_active = False
                    self.state.reported_water_ml = None
                self.state.brew = BrewState.BREWING
            self._brew_start_seq += 1
            self._notify_activity_waiters()
        elif cmd in spec.NOTIFY_FAULT_OPCODES:
            self.state.apply_fault(int(cmd))
            self._fault_seq += 1
            self._notify_activity_waiters()
        elif cmd == spec.NOTIFY_WATER_VOLUME:
            vol = next(
                (
                    ev[k]
                    for k in ("water_ml", "water_volume", "volume_ml", "volume")
                    if ev.get(k) is not None
                ),
                None,
            )
            if vol is not None:
                with contextlib.suppress(TypeError, ValueError):
                    v = float(vol)
                    prev = self.state.reported_water_ml
                    # Reset cleanly while IDLE/ARMED; once BREWING starts, initialize on first
                    # positive sample of THIS cup and preserve peak across post-abort 0.0 resets.
                    if self.state.brew in (BrewState.IDLE, BrewState.ARMED):
                        self._cup_water_active = False
                        self.state.reported_water_ml = v
                    elif self.state.brew == BrewState.BREWING:
                        if not self._cup_water_active:
                            if v > 0.0:
                                self._cup_water_active = True
                                self.state.reported_water_ml = v
                        elif v > 0.0:
                            self.state.reported_water_ml = max(prev or 0.0, v)
                    else:
                        if prev is None:
                            self.state.reported_water_ml = v
                        elif v > 0.0:
                            self.state.reported_water_ml = max(prev, v)
        elif cmd in (spec.NOTIFY_WEIGHT_2, spec.NOTIFY_WEIGHT_ALT):
            wt = next(
                (ev[k] for k in ("weight_g", "weight") if ev.get(k) is not None),
                None,
            )
            if wt is not None:
                with contextlib.suppress(TypeError, ValueError):
                    self.state.last_scale_g = float(wt)
        elif cmd == spec.NOTIFY_ENJOY:
            self.state.brew = BrewState.COMPLETED
        elif cmd == spec.NOTIFY_BREW_ABANDONED:
            self.state.brew = BrewState.ABORTED
            self._abandoned_seq += 1
            self._notify_activity_waiters()
        elif cmd == spec.NOTIFY_BREW_PAUSED or cmd in spec.NOTIFY_EXTRA_PAUSED_OPCODES:
            self.state.brew = BrewState.PAUSED
        elif cmd == spec.NOTIFY_BREW_RESUMED or cmd in spec.NOTIFY_EXTRA_RESUMED_OPCODES:
            self.state.brew = BrewState.BREWING
