"""BLE device session manager: exclusive lock, handshake 8100, ACK gating, load-only, and 3-slot sync."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import CompiledRecipe, Recipe, SlotManifest, SlotName
from ..protocol import inspector, xbloom_adapter
from ..transport.base import DiscoveredDevice, Transport
from ..transport.replay import TraceRecorder
from .state_machine import BrewState, DeviceSafetyState, LinkState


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
            f"Another xbar process already holds the BLE lock ({lock_path}).",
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
    brew_state: BrewState
    acknowledged_opcodes: list[int]
    readback_grind: int | None
    start_command_sent: bool = False


class DeviceSession:
    """High-level BLE protocol session over any byte-level ``Transport``."""

    def __init__(
        self,
        transport: Transport,
        *,
        command_timeout_s: float = 3.0,
        trace_recorder: TraceRecorder | None = None,
    ) -> None:
        self.transport = transport
        self.command_timeout_s = command_timeout_s
        self.trace_recorder = trace_recorder
        self.state = DeviceSafetyState()
        self._assembler = xbloom_adapter.create_notification_assembler()
        self._waiters: dict[int, asyncio.Future[bytes]] = {}
        self._info_event = asyncio.Event()
        self._telemetry_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._device: DiscoveredDevice | None = None

    async def __aenter__(self) -> DeviceSession:
        await self.connect_and_handshake()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def connect_and_handshake(self, address: str | None = None) -> DiscoveredDevice:
        self.state.link = LinkState.CONNECTING
        self._device = await self.transport.connect(address=address)
        self.state.link = LinkState.SUBSCRIBED
        await self.transport.subscribe(self._on_raw_notification)

        # Mandatory 8100 [185, 1] handshake before any other command
        self.state.link = LinkState.HANDSHAKING
        self._info_event.clear()
        handshake_frame = xbloom_adapter.build_handshake_frame()
        await self._send_and_await_ack(
            handshake_frame,
            expected_opcode=spec.CMD_HANDSHAKE,
            allowed_opcodes=frozenset({spec.CMD_HANDSHAKE}),
            operation="handshake",
        )
        # Wait briefly for MachineInfo if it didn't arrive before the 8100 ACK
        if not self._info_event.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._info_event.wait(), timeout=min(self.command_timeout_s, 1.5)
                )

        self.state.link = LinkState.READY
        if (
            self.state.serial or self.state.fw_version or self.state.mode
        ) and self.state.brew == BrewState.UNKNOWN:
            self.state.brew = BrewState.IDLE
        return self._device

    async def close(self) -> None:
        for fut in self._waiters.values():
            if not fut.done():
                fut.cancel()
        self._waiters.clear()
        await self.transport.disconnect()
        self.state.on_disconnect()

    async def refresh_info(self) -> DeviceSafetyState:
        """Re-send 8100 handshake to pull fresh MachineInfo (including grind readback)."""
        self._info_event.clear()
        await self._send_and_await_ack(
            xbloom_adapter.build_handshake_frame(),
            expected_opcode=spec.CMD_HANDSHAKE,
            allowed_opcodes=frozenset({spec.CMD_HANDSHAKE}),
            operation="refresh_info",
        )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self._info_event.wait(), timeout=min(self.command_timeout_s, 1.5)
            )
        return self.state

    async def ensure_pro_mode(self, *, auto_switch: bool = False) -> None:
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
        await self.refresh_info()
        if self.state.mode != "pro":
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_PRO_MODE,
                "Failed to confirm switch into Pro mode.",
                exit_code=ExitCode.DEVICE_REFUSED,
            )

    async def load_recipe(
        self,
        recipe: Recipe,
        compiled: CompiledRecipe,
        *,
        auto_switch_pro: bool = False,
        verify_grind_readback: bool = True,
    ) -> LoadOutcome:
        """Send ONLY arm-level load frames (`8102`, `8104`, `8001/8004`) after handshake.

        NEVER sends CMD_EXECUTE (8002) or any start opcode.
        """
        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)

        self.state.assert_can_load(require_pro_mode=True)
        frames, recipe_opcode, _blob = xbloom_adapter.build_load_only_frames(recipe)

        # Firewall every frame before touching the wire
        inspector.assert_safe_frames(
            frames,
            allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
            operation="load",
        )

        self.state.brew = BrewState.LOADING
        acked: list[int] = [spec.CMD_HANDSHAKE]
        # Skip frames[0] (8100) since connect_and_handshake already executed & verified it
        for raw_frame in frames[1:]:
            pf = inspector.parse_frame(raw_frame)
            await self._send_and_await_ack(
                raw_frame,
                expected_opcode=pf.opcode,
                allowed_opcodes=spec.ALLOWED_LOAD_OPCODES,
                operation="load",
            )
            acked.append(pf.opcode)

        self.state.brew = BrewState.ARMED
        self.state.acknowledged_opcodes = list(acked)

        # Read back MachineInfo to catch silent stale-grind firmware bugs
        readback_grind: int | None = None
        if verify_grind_readback and recipe.grinder.enabled and recipe.grinder.size is not None:
            await self.refresh_info()
            readback_grind = self.state.grind_size_current
            if readback_grind is not None and readback_grind != recipe.grinder.size:
                self.state.brew = BrewState.REJECTED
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
                        "recipe_opcode": recipe_opcode,
                    },
                )

        assert self._device is not None
        return LoadOutcome(
            device=self._device,
            state=self.state,
            brew_state=self.state.brew,
            acknowledged_opcodes=acked,
            readback_grind=readback_grind,
            start_command_sent=False,
        )

    async def sync_presets(
        self,
        manifest: SlotManifest,
        slot_recipes: dict[SlotName, Recipe],
        *,
        auto_switch_pro: bool = False,
    ) -> list[int]:
        """Write all three preset slots A, B, and C sequentially using cmd 11510."""
        if auto_switch_pro and self.state.mode != "pro":
            await self.ensure_pro_mode(auto_switch=True)
        self.state.assert_can_load(require_pro_mode=True)

        acked: list[int] = [spec.CMD_HANDSHAKE]
        for slot_name in spec.SLOT_NAMES:
            entry = manifest.slots[slot_name]
            recipe = slot_recipes[slot_name]
            frame = xbloom_adapter.build_slot_write_frame(
                slot_name,
                recipe,
                scale_on=entry.scale,
            )
            await self._send_and_await_ack(
                frame,
                expected_opcode=spec.CMD_SLOT_RECIPE_SEND,
                allowed_opcodes=spec.ALLOWED_PRESET_OPCODES,
                operation="preset_sync",
            )
            acked.append(spec.CMD_SLOT_RECIPE_SEND)
        return acked

    async def cancel_brew(self) -> None:
        frame = xbloom_adapter.build_cancel_brew_frame()
        await self._send_and_await_ack(
            frame,
            expected_opcode=spec.CMD_BREW_STOP,
            allowed_opcodes=frozenset({spec.CMD_BREW_STOP}),
            operation="cancel",
        )
        self.state.brew = BrewState.ABORTED

    async def watch_events(self, *, duration_s: float = 10.0) -> AsyncIterator[dict[str, Any]]:
        """Yield decoded live telemetry events until duration expires or disconnect."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_s
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0 or not self.transport.is_connected:
                break
            try:
                ev = await asyncio.wait_for(
                    self._telemetry_queue.get(), timeout=min(remaining, 0.5)
                )
                yield ev
            except TimeoutError:
                continue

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

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bytes] = loop.create_future()
        self._waiters[expected_opcode] = fut
        try:
            if self.trace_recorder is not None:
                self.trace_recorder.record("tx", frame, characteristic="FFE1")
            await self.transport.write(frame, response=False)
            reply = await asyncio.wait_for(fut, timeout=self.command_timeout_s)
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
        # Verify CRC independently before trusting inbound notifications
        try:
            pf = inspector.parse_frame(frame)
            if not pf.crc_valid:
                return
        except Exception:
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

    def _apply_decoded_event(self, ev: dict[str, Any]) -> None:
        cmd = ev.get("cmd")
        if cmd == spec.NOTIFY_MACHINE_INFO:
            self.state.serial = ev.get("serial") or self.state.serial
            self.state.model = ev.get("model") or self.state.model
            self.state.fw_version = ev.get("fw_version") or self.state.fw_version
            if "mode" in ev:
                self.state.mode = ev["mode"]
            if "water_enough" in ev:
                self.state.water_enough = bool(ev["water_enough"])
            if "water_source" in ev:
                self.state.water_source = ev["water_source"]
            if "grind_size_current" in ev:
                self.state.grind_size_current = int(ev["grind_size_current"])
            self._info_event.set()
        elif cmd == spec.NOTIFY_LACK_OF_WATER and "water_enough" in ev:
            # 40522 carries 0=low water, 1=water recovered (not unconditionally an error!)
            self.state.water_enough = bool(ev["water_enough"])
        elif cmd == spec.NOTIFY_MACHINE_ACTIVITY and "activity" in ev:
            self.state.activity = int(ev["activity"])
        elif cmd == spec.NOTIFY_ENJOY:
            self.state.brew = BrewState.COMPLETED
        elif cmd == spec.NOTIFY_BREW_ABANDONED:
            self.state.brew = BrewState.ABORTED
        elif cmd == spec.NOTIFY_BREW_PAUSED:
            self.state.brew = BrewState.PAUSED
        elif cmd == spec.NOTIFY_BREW_RESUMED:
            self.state.brew = BrewState.BREWING
