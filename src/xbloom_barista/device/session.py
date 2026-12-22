"""BLE device session manager: scoped lock, wake-up handshake 8100, strict MachineInfo snapshots,
immutable verified load plans, best-effort unload on failure, and partial-sync aware 3-slot presets.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import re
import time
from collections.abc import Iterator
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
    readback_status: Literal["verified", "mismatch", "unavailable", "not_applicable"]
    start_command_sent: bool = False


@dataclass
class WatchSummary:
    events: list[dict[str, Any]] = field(default_factory=list)
    actual_duration_s: float = 0.0
    end_reason: Literal["completed_duration", "link_lost", "cancelled"] = "completed_duration"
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
    ) -> None:
        self.transport = transport
        self.command_timeout_s = command_timeout_s
        self.trace_recorder = trace_recorder
        self.handshake_retries = max(1, handshake_retries)
        self.state = DeviceSafetyState()
        self._assembler = xbloom_adapter.create_notification_assembler()
        self._waiters: dict[int, asyncio.Future[bytes]] = {}
        self._cmd_lock = asyncio.Lock()
        self._info_cond = asyncio.Condition()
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
        if self.state.brew in (BrewState.BREWING, BrewState.ARMED, BrewState.LOADING):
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

    async def connect_and_handshake(self, address: str | None = None) -> DiscoveredDevice:
        # Always reset state & notification assembler cleanly on every new connection
        self.state = DeviceSafetyState(link=LinkState.CONNECTING)
        self._assembler = xbloom_adapter.create_notification_assembler()
        self._machine_info_seq = 0
        self._crc_error_count = 0
        self._telemetry_queue = asyncio.Queue()
        self.close_warnings = []

        if hasattr(self.transport, "set_disconnect_callback"):
            self.transport.set_disconnect_callback(self._on_transport_disconnected)

        self._device = await self.transport.connect(address=address)
        self.state.link = LinkState.SUBSCRIBED
        await self.transport.subscribe(self._on_raw_notification)

        # Mandatory 8100 [185, 1] handshake (retry on initial wake-up timeout)
        self.state.link = LinkState.HANDSHAKING
        handshake_frame = xbloom_adapter.build_handshake_frame()
        last_exc: Exception | None = None
        for attempt in range(self.handshake_retries):
            prev_seq = self._machine_info_seq
            try:
                await self._send_and_await_ack(
                    handshake_frame,
                    expected_opcode=spec.CMD_HANDSHAKE,
                    allowed_opcodes=frozenset({spec.CMD_HANDSHAKE}),
                    operation="handshake",
                )
                await self._wait_for_machine_info_after(
                    prev_seq, timeout_s=min(self.command_timeout_s, 1.5), required=False
                )
                last_exc = None
                break
            except XBarError as exc:
                last_exc = exc
                if exc.code != ErrorCode.E_COMMAND_TIMEOUT or attempt + 1 >= self.handshake_retries:
                    raise
                await asyncio.sleep(0.15)
        if last_exc is not None:
            raise last_exc

        self.state.link = LinkState.READY if self.transport.is_connected else LinkState.LINK_LOST
        return self._device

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
        )
        snap = await self._wait_for_machine_info_after(
            prev_seq,
            timeout_s=min(self.command_timeout_s, 1.5),
            required=require_fresh,
        )
        if snap is None:
            raise XBarError(
                ErrorCode.E_MACHINE_INFO_TIMEOUT,
                "No fresh MachineInfo received after refresh.",
                exit_code=ExitCode.STATE_UNKNOWN,
            )
        return snap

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
        await self._send_and_await_ack(
            xbloom_adapter.build_mode_frame("pro"),
            expected_opcode=spec.CMD_MODE_TYPE,
            allowed_opcodes=frozenset({spec.CMD_MODE_TYPE}),
            operation="switch_pro",
        )
        await self.refresh_info(require_fresh=True)
        if self.state.mode != "pro":
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_PRO_MODE,
                "Failed to confirm switch into Pro mode.",
                exit_code=ExitCode.DEVICE_REFUSED,
            )

    async def unload_recipe(self) -> bool:
        """Best-effort send 8017 (CMD_QUIT_RECIPE) to clear a rejected/failed arm state."""
        if not self.transport.is_connected:
            return False
        try:
            frame = xbloom_adapter.build_quit_recipe_frame()
            await self._send_and_await_ack(
                frame,
                expected_opcode=spec.CMD_QUIT_RECIPE,
                allowed_opcodes=frozenset({spec.CMD_QUIT_RECIPE}),
                operation="unload_recipe",
            )
            return True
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

        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)

        # Pre-flight safety & effective water limit check (config + live MachineInfo)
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

        self.state.brew = BrewState.LOADING
        acked: list[int] = [spec.CMD_HANDSHAKE]
        recipe_frame_acked = False

        # Send frames[1:] (8102, 8104, 8001/8004), re-checking machine safety before EVERY write
        for raw_frame in frames[1:]:
            self.state.assert_can_load(
                require_pro_mode=True,
                planned_water_ml=compiled.wire_total_ml,
                config_water_source=config_water_source,
                allow_loading_state=True,
            )
            pf = inspector.parse_frame(raw_frame)
            await self._send_and_await_ack(
                raw_frame,
                expected_opcode=pf.opcode,
                allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                operation="load",
            )
            acked.append(pf.opcode)
            if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
                recipe_frame_acked = True

        # Verify fresh grind-size readback BEFORE marking BrewState.ARMED
        readback_grind: int | None = None
        readback_status: Literal["verified", "mismatch", "unavailable", "not_applicable"] = (
            "not_applicable"
        )

        if verify_grind_readback and recipe.grinder.enabled and recipe.grinder.size is not None:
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

        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)

        max_slot_water = max(r.planned_water_ml for r in slot_recipes.values())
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
                )
                slot_status[slot_name] = "acknowledged"
                acked.append(spec.CMD_SLOT_RECIPE_SEND)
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
                raise
        return acked

    async def cancel_brew(self) -> int:
        """Send 8017 (quit loaded recipe) if ARMED, otherwise 40519 (stop active brew)."""
        if self.state.brew == BrewState.ARMED:
            frame = xbloom_adapter.build_quit_recipe_frame()
            await self._send_and_await_ack(
                frame,
                expected_opcode=spec.CMD_QUIT_RECIPE,
                allowed_opcodes=frozenset({spec.CMD_QUIT_RECIPE}),
                operation="cancel",
            )
            self.state.brew = BrewState.ABORTED
            return spec.CMD_QUIT_RECIPE

        frame = xbloom_adapter.build_cancel_brew_frame()
        await self._send_and_await_ack(
            frame,
            expected_opcode=spec.CMD_BREW_STOP,
            allowed_opcodes=frozenset({spec.CMD_BREW_STOP}),
            operation="cancel",
        )
        self.state.brew = BrewState.ABORTED
        return spec.CMD_BREW_STOP

    async def watch_events(self, *, duration_s: float = 10.0) -> WatchSummary:
        """Collect decoded live telemetry events with explicit end reason and disconnect detection."""
        started = time.monotonic()
        deadline = started + duration_s
        events: list[dict[str, Any]] = []
        end_reason: Literal["completed_duration", "link_lost", "cancelled"] = "completed_duration"

        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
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
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            end_reason = "cancelled"

        return WatchSummary(
            events=events,
            actual_duration_s=round(time.monotonic() - started, 3),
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
    ) -> bytes:
        # Final byte-level safety firewall immediately before transport.write
        inspector.assert_safe_frames(
            [frame],
            allowed_opcodes=allowed_opcodes,
            operation=operation,
        )

        async with self._cmd_lock:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bytes] = loop.create_future()
            self._waiters[expected_opcode] = fut
            try:
                async with asyncio.timeout(self.command_timeout_s):
                    if self.trace_recorder is not None:
                        self.trace_recorder.record("tx", frame, characteristic="FFE1")
                    await self.transport.write(frame, response=False)
                    reply = await fut
            except TimeoutError as exc:
                raise XBarError(
                    ErrorCode.E_COMMAND_TIMEOUT,
                    f"Timed out waiting for ACK to opcode {expected_opcode} during '{operation}'.",
                    exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                    hint="Verify xBloom Studio is awake, in Pro mode, and not connected to the mobile app.",
                    retryable=True,
                ) from exc
            finally:
                self._waiters.pop(expected_opcode, None)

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

        decoded = xbloom_adapter.decode_notification(frame)
        if decoded:
            self._apply_decoded_event(decoded)
            self._telemetry_queue.put_nowait(decoded)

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

    def _apply_decoded_event(self, ev: dict[str, Any]) -> None:
        cmd = ev.get("cmd")
        if cmd == spec.NOTIFY_MACHINE_INFO:
            self._machine_info_seq += 1
            snap = MachineInfoSnapshot(
                seq=self._machine_info_seq,
                received_at_monotonic=time.monotonic(),
                serial=ev.get("serial"),
                model=ev.get("model"),
                firmware_version=ev.get("fw_version") or ev.get("firmware_version"),
                mode=ev.get("mode"),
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
            self._notify_info_waiters()
        elif cmd == spec.NOTIFY_LACK_OF_WATER and "water_enough" in ev:
            self.state.water_enough = bool(ev["water_enough"])
        elif cmd == spec.NOTIFY_MACHINE_ACTIVITY and "activity" in ev:
            self.state.apply_activity(int(ev["activity"]))
        elif cmd in spec.NOTIFY_FAULT_OPCODES:
            self.state.apply_fault(int(cmd))
        elif cmd == spec.NOTIFY_WATER_VOLUME:
            vol = ev.get("water_volume") or ev.get("volume_ml") or ev.get("volume")
            if vol is not None:
                with contextlib.suppress(TypeError, ValueError):
                    self.state.reported_water_ml = float(vol)
        elif cmd in (spec.NOTIFY_WEIGHT_2, spec.NOTIFY_WEIGHT_ALT):
            wt = ev.get("weight") or ev.get("weight_g")
            if wt is not None:
                with contextlib.suppress(TypeError, ValueError):
                    self.state.last_scale_g = float(wt)
        elif cmd == spec.NOTIFY_ENJOY:
            self.state.brew = BrewState.COMPLETED
        elif cmd == spec.NOTIFY_BREW_ABANDONED:
            self.state.brew = BrewState.ABORTED
        elif cmd == spec.NOTIFY_BREW_PAUSED or cmd in spec.NOTIFY_EXTRA_PAUSED_OPCODES:
            self.state.brew = BrewState.PAUSED
        elif cmd == spec.NOTIFY_BREW_RESUMED or cmd in spec.NOTIFY_EXTRA_RESUMED_OPCODES:
            self.state.brew = BrewState.BREWING
