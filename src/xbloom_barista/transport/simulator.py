"""Hostile stateful xBloom Studio (J15) firmware simulator at the raw byte-Transport layer.

Deliberately independent from our production validator so tests catch real protocol
and firmware failure modes, including silent failures (missing 8100 handshake,
stale grind size when 8102 or float32 commit gate fails, non-Pro mode drops,
fragmented notifications, low water, busy brewing, mid-load low water, missing
MachineInfo refresh, partial 3-slot preset failure, and refusal bitmasks).
"""

from __future__ import annotations

import asyncio
import os
import struct
from dataclasses import dataclass, field
from typing import Literal

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..protocol import inspector
from .base import DisconnectCallback, DiscoveredDevice, NotifyCallback, TransportCapabilities


@dataclass
class SimMachineState:
    serial: str = "XBJ15SIM0001"
    model: str = "J15SIM"
    fw_version: str = "V12.0D.500"
    mode: Literal["pro", "auto"] = "pro"
    water_source: Literal["tank", "tap"] = "tank"
    water_enough: int = 1
    grind_size_current: int = 40
    handshaked: bool = False
    handshake_count: int = 0
    last_dose_8102: int | None = None
    cup_set_8104: bool = False
    armed_recipe_blob: bytes | None = None
    unloaded_via_8017: bool = False
    slots: dict[int, bytes] = field(default_factory=dict)
    slot_write_count: int = 0
    start_opcode_received: bool = False
    hot_water_dispensed: bool = False
    received_opcodes: list[int] = field(default_factory=list)


class SimTransport:
    """Byte-level hostile xBloom Studio firmware simulator."""

    def __init__(
        self,
        *,
        scenario: str | None = None,
        initial_grind: int = 40,
        initial_mode: Literal["pro", "auto"] = "pro",
        water_enough: int = 1,
        water_source: Literal["tank", "tap"] = "tank",
        faults: set[str] | None = None,
    ) -> None:
        env_faults = {
            f.strip() for f in os.environ.get("XB_SIM_FAULTS", "").split(",") if f.strip()
        }
        self.faults: set[str] = set(faults or set()) | env_faults
        self.scenario = scenario or "normal"
        self.state = SimMachineState(
            mode="auto" if self.scenario == "auto-mode" else initial_mode,
            water_enough=0 if self.scenario == "low-water" else water_enough,
            water_source=water_source,
            grind_size_current=initial_grind,
        )
        known_fault_scenarios = {
            "busy",
            "busy-brewing",
            "stale-grind",
            "drop-ack",
            "fragment-notify",
            "disconnect-after-dose",
            "disconnect-on-watch",
            "second-central",
            "no-machine-info",
            "no-refresh-info",
            "truncated-machine-info",
            "low-water-mid-load",
            "complete-on-watch",
            "fault-active",
            "partial-preset-fail",
            "refuse-start",
            "abort-on-start",
            "stall-on-start",
        }
        if self.scenario in known_fault_scenarios:
            self.faults.add(self.scenario)

        self._connected = False
        self._callback: NotifyCallback | None = None
        self._disconnect_cb: DisconnectCallback | None = None

    def set_disconnect_callback(self, callback: DisconnectCallback | None) -> None:
        self._disconnect_cb = callback

    @property
    def kind(self) -> Literal["sim", "ble", "replay"]:
        return "sim"

    @property
    def simulated(self) -> bool:
        return True

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def discover(self, timeout_s: float = 5.0) -> list[DiscoveredDevice]:
        return [
            DiscoveredDevice(
                name="XBLOOM SIM001",
                address="sim://xbloom-studio-j15",
                rssi=-42,
                transport="sim",
            )
        ]

    async def connect(
        self, address: str | None = None, timeout_s: float = 10.0
    ) -> DiscoveredDevice:
        if "second-central" in self.faults:
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_FOUND,
                "Simulated BLE failure: peripheral already connected to another central (official app).",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
                hint="Disconnect the official xBloom Coffee mobile app and retry.",
                retryable=True,
            )
        self._connected = True
        self.state.handshaked = False
        self.state.handshake_count = 0
        self.state.last_dose_8102 = None
        self.state.cup_set_8104 = False
        self.state.slot_write_count = 0
        return (await self.discover())[0]

    async def subscribe(self, callback: NotifyCallback) -> None:
        self._callback = callback

    async def disconnect(self) -> None:
        self._connected = False

    def _drop_link(self) -> None:
        self._connected = False
        if self._disconnect_cb is not None:
            self._disconnect_cb()

    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(
            transport="sim",
            simulated=True,
            max_write_without_response=185,
            write_without_response_required=True,
            notes=[
                f"Hostile firmware simulator (scenario={self.scenario}, faults={sorted(self.faults)})"
            ],
        )

    async def write(self, data: bytes, *, response: bool = False) -> None:
        if not self._connected:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                "SimTransport is not connected.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        if response:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Simulated macOS CoreBluetooth rejection (CBATTErrorDomain 14): Write Without Response required.",
                exit_code=ExitCode.SAFETY_REJECTED,
            )

        try:
            pf = inspector.parse_frame(data)
        except Exception:
            return
        if not pf.crc_valid:
            return

        self.state.received_opcodes.append(pf.opcode)

        # Handshake 8100 MUST be sent with literal [185, 1] before any command works
        if pf.opcode == spec.CMD_HANDSHAKE:
            if len(pf.payload) == 8 and struct.unpack("<II", pf.payload) == (185, 1):
                self.state.handshaked = True
                self.state.handshake_count += 1
                send_info = not (
                    "no-machine-info" in self.faults
                    or ("no-refresh-info" in self.faults and self.state.handshake_count > 1)
                )
                if send_info:
                    if "truncated-machine-info" in self.faults:
                        await self._send_frame(self._build_truncated_machine_info_frame())
                    else:
                        await self._send_frame(self._build_machine_info_frame())
                await self._send_frame(self._build_ack_frame(spec.CMD_HANDSHAKE))
                if self.state.water_enough == 0:
                    await self._send_frame(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_LACK_OF_WATER,
                            struct.pack("<I", 0),
                        )
                    )
                if "busy-brewing" in self.faults:
                    await self._send_frame(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_MACHINE_ACTIVITY,
                            struct.pack("<I", 34),
                        )
                    )
                if "fault-active" in self.faults:
                    await self._send_frame(
                        inspector.build_inbound_frame(40517, struct.pack("<I", 1))
                    )
                if (
                    "disconnect-on-watch" in self.faults
                    and self.state.armed_recipe_blob is not None
                    and self.state.handshake_count >= 2
                ):
                    self._drop_link()
            return

        if not self.state.handshaked:
            return

        if pf.opcode == spec.CMD_EXECUTE:
            if self.state.armed_recipe_blob is None or "refuse-start" in self.faults:
                await self._send_frame(self._build_refusal_frame(pf.opcode, refusal_code=256))
                return
            self.state.start_opcode_received = True
            self.state.hot_water_dispensed = True
            await self._send_frame(self._build_ack_frame(pf.opcode))
            await self._emit_simulated_brew_run()
            return

        if pf.opcode in spec.PERMANENTLY_FORBIDDEN_OPCODES:
            self.state.start_opcode_received = True
            self.state.hot_water_dispensed = True
            await self._send_frame(self._build_ack_frame(pf.opcode))
            return

        if pf.opcode == spec.CMD_MODE_TYPE:
            if pf.payload.hex() == "00000000":
                self.state.mode = "pro"
            elif pf.payload.hex() == "91327856":
                self.state.mode = "auto"
            await self._send_frame(self._build_ack_frame(pf.opcode))
            await self._send_frame(self._build_machine_info_frame())
            return

        if pf.opcode == spec.CMD_QUIT_RECIPE:
            self.state.armed_recipe_blob = None
            self.state.unloaded_via_8017 = True
            await self._send_frame(self._build_ack_frame(pf.opcode))
            return

        if pf.opcode in (spec.CMD_BACK_TO_HOME, spec.CMD_BREW_STOP):
            await self._send_frame(self._build_ack_frame(pf.opcode))
            return

        if (
            pf.opcode
            in (
                spec.CMD_BYPASS_DOSE,
                spec.CMD_SET_CUP,
                spec.CMD_RECIPE_GRIND,
                spec.CMD_RECIPE_NO_GRIND,
                spec.CMD_SLOT_RECIPE_SEND,
            )
            and self.state.mode != "pro"
        ):
            return

        if "busy" in self.faults and pf.opcode in (
            spec.CMD_RECIPE_GRIND,
            spec.CMD_RECIPE_NO_GRIND,
            spec.CMD_SLOT_RECIPE_SEND,
        ):
            await self._send_frame(self._build_refusal_frame(pf.opcode, refusal_code=256))
            return

        if pf.opcode == spec.CMD_BYPASS_DOSE:
            if len(pf.payload) == 12:
                _, _, dose = struct.unpack("<III", pf.payload)
                self.state.last_dose_8102 = dose
                await self._send_frame(self._build_ack_frame(pf.opcode))
                if "low-water-mid-load" in self.faults:
                    self.state.water_enough = 0
                    await self._send_frame(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_LACK_OF_WATER,
                            struct.pack("<I", 0),
                        )
                    )
                if "disconnect-after-dose" in self.faults:
                    self._drop_link()
            return

        if pf.opcode == spec.CMD_SET_CUP:
            if len(pf.payload) == 8:
                self.state.cup_set_8104 = True
                await self._send_frame(self._build_ack_frame(pf.opcode))
            return

        if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
            if "drop-ack" in self.faults:
                return
            decoded = inspector.decode_recipe_blob(pf.payload)
            self.state.armed_recipe_blob = pf.payload

            if (
                pf.opcode == spec.CMD_RECIPE_GRIND
                and "stale-grind" not in self.faults
                and self.state.last_dose_8102 is not None
            ):
                gate_target = inspector.firmware_gate_target_ml(
                    decoded["ratio_byte"], self.state.last_dose_8102
                )
                if gate_target == decoded["wire_total_ml"] and 1 <= decoded["grinder_byte"] <= 80:
                    self.state.grind_size_current = decoded["grinder_byte"]

            await self._send_frame(self._build_ack_frame(pf.opcode))
            if "complete-on-watch" in self.faults:
                await self._send_frame(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_WATER_VOLUME,
                        struct.pack("<f", float(decoded["wire_total_ml"]) * 1000.0),
                    )
                )
                await self._send_frame(
                    inspector.build_inbound_frame(spec.NOTIFY_ENJOY, b"\x00\x00\x00\x00")
                )
            return

        if pf.opcode == spec.CMD_SLOT_RECIPE_SEND:
            if len(pf.payload) < 9:
                return
            self.state.slot_write_count += 1
            if "partial-preset-fail" in self.faults and self.state.slot_write_count == 2:
                return  # Drop ACK on slot B after slot A succeeded
            slot_idx = pf.payload[0]
            blob = pf.payload[2:]
            inspector.decode_recipe_blob(blob)
            self.state.slots[slot_idx] = blob
            await self._send_frame(self._build_ack_frame(pf.opcode))
            return

    def _build_ack_frame(self, opcode: int) -> bytes:
        return inspector.build_inbound_frame(opcode, b"\x00\x00\x00\x00")

    async def _emit_simulated_brew_run(self) -> None:
        """Emit realistic simulated brew progression telemetry after CMD_EXECUTE (8002)."""
        blob = self.state.armed_recipe_blob
        pours: list[dict[str, int]] = []
        grinder_byte = 0
        if blob is not None:
            try:
                decoded = inspector.decode_recipe_blob(blob)
                pours = decoded["pours"]
                grinder_byte = int(decoded["grinder_byte"])
            except Exception:
                pours = []

        await self._send_frame(inspector.build_inbound_frame(40502, b"\x00\x00\x00\x00"))
        await self._send_frame(
            inspector.build_inbound_frame(
                spec.NOTIFY_MACHINE_ACTIVITY,
                struct.pack("<I", 34 if grinder_byte > 0 else 35),
            )
        )
        if "stall-on-start" in self.faults:
            return
        await self._send_frame(
            inspector.build_inbound_frame(spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 16))
        )

        cum_ml = 0.0
        for idx, pour in enumerate(pours, start=1):
            await self._send_frame(
                inspector.build_inbound_frame(spec.NOTIFY_BLOOM, struct.pack("<I", idx))
            )
            step_ml = float(pour["volume_ml"])
            if "abort-on-start" in self.faults and idx > max(1, len(pours) // 2):
                await self._send_frame(
                    inspector.build_inbound_frame(spec.NOTIFY_BREW_ABANDONED, b"\x00\x00\x00\x00")
                )
                return
            for frac in (0.5, 1.0):
                val = cum_ml + step_ml * frac
                await self._send_frame(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_WATER_VOLUME, struct.pack("<f", val * 1000.0)
                    )
                )
                await self._send_frame(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_WEIGHT_2, struct.pack("<f", max(0.0, val * 0.85))
                    )
                )
            cum_ml += step_ml

        await self._send_frame(
            inspector.build_inbound_frame(spec.NOTIFY_ENJOY, b"\x00\x00\x00\x00")
        )

    def _build_refusal_frame(self, opcode: int, refusal_code: int) -> bytes:
        payload = bytearray(16)
        payload[12:15] = refusal_code.to_bytes(3, "big")
        return inspector.build_inbound_frame(opcode, bytes(payload))

    def _build_truncated_machine_info_frame(self) -> bytes:
        # Only 35 bytes: includes serial/model/fw/water_enough, lacks grind byte 37 & mode bytes 51..55
        buf = bytearray(35)
        buf[0:13] = self.state.serial.encode("ascii")[:13].ljust(13, b"\x00")
        buf[13:19] = self.state.model.encode("ascii")[:6].ljust(6, b"\x00")
        buf[19:29] = self.state.fw_version.encode("ascii")[:10].ljust(10, b"\x00")
        buf[29:33] = struct.pack("<f", 101.32)
        buf[33] = self.state.water_enough & 0xFF
        buf[34] = 0
        return inspector.build_inbound_frame(spec.NOTIFY_MACHINE_INFO, bytes(buf))

    def _build_machine_info_frame(self) -> bytes:
        buf = bytearray(63)
        buf[0:13] = self.state.serial.encode("ascii")[:13].ljust(13, b"\x00")
        buf[13:19] = self.state.model.encode("ascii")[:6].ljust(6, b"\x00")
        buf[19:29] = self.state.fw_version.encode("ascii")[:10].ljust(10, b"\x00")
        buf[29:33] = struct.pack("<f", 101.32)
        buf[33] = self.state.water_enough & 0xFF
        buf[34] = 0
        buf[35] = 1
        buf[36] = 1 if self.state.water_source == "tap" else 0
        buf[37] = (self.state.grind_size_current + spec.GRIND_REPORT_OFFSET) & 0xFF
        buf[38] = 1
        buf[39] = 220
        buf[40] = 1
        buf[41] = 1
        buf[42] = 0
        mode_hex = "91327856" if self.state.mode == "auto" else "00000000"
        buf[51:55] = bytes.fromhex(mode_hex)
        return inspector.build_inbound_frame(spec.NOTIFY_MACHINE_INFO, bytes(buf))

    async def _send_frame(self, frame: bytes) -> None:
        if self._callback is None:
            return
        if "fragment-notify" in self.faults:
            for i in range(0, len(frame), 7):
                chunk = frame[i : i + 7]
                res = self._callback(chunk)
                if asyncio.iscoroutine(res):
                    await res
        else:
            res = self._callback(frame)
            if asyncio.iscoroutine(res):
                await res
