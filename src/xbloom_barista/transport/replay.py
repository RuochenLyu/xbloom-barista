"""JSONL BLE trace recorder and deterministic ReplayTransport for CI regression testing."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..protocol import inspector
from .base import DiscoveredDevice, NotifyCallback, TransportCapabilities


@dataclass
class TraceEvent:
    relative_time_ms: int
    direction: Literal["tx", "rx"]
    characteristic: str
    raw_hex: str
    opcode: int | None = None
    opcode_name: str | None = None

    def to_json_line(self) -> str:
        return json.dumps(
            {
                "relative_time_ms": self.relative_time_ms,
                "direction": self.direction,
                "characteristic": self.characteristic,
                "raw_hex": self.raw_hex,
                "opcode": self.opcode,
                "opcode_name": self.opcode_name,
            },
            ensure_ascii=False,
        )


class TraceRecorder:
    """Appends sanitized tx/rx BLE frames to a JSONL file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._start = time.monotonic()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self, direction: Literal["tx", "rx"], raw: bytes, characteristic: str = "FFE1"
    ) -> None:
        elapsed_ms = int((time.monotonic() - self._start) * 1000)
        opcode: int | None = None
        opcode_name: str | None = None
        try:
            pf = inspector.parse_frame(raw)
            opcode = pf.opcode
            opcode_name = pf.opcode_name
        except Exception:
            pass
        ev = TraceEvent(
            relative_time_ms=elapsed_ms,
            direction=direction,
            characteristic=characteristic,
            raw_hex=raw.hex(),
            opcode=opcode,
            opcode_name=opcode_name,
        )
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(ev.to_json_line() + "\n")


class ReplayTransport:
    """Replays recorded BLE traces, asserting outbound tx matches and injecting recorded rx."""

    def __init__(self, trace_path: Path, *, strict_bytes: bool = False) -> None:
        self.trace_path = trace_path
        self.strict_bytes = strict_bytes
        self._events = self._load_trace(trace_path)
        self._cursor = 0
        self._connected = False
        self._callback: NotifyCallback | None = None

    @staticmethod
    def _load_trace(path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            raise XBarError(
                ErrorCode.E_NOT_FOUND,
                f"Replay trace file not found: {path}",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        events: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                events.append(json.loads(line))
        return events

    @property
    def kind(self) -> Literal["sim", "ble", "replay"]:
        return "replay"

    @property
    def simulated(self) -> bool:
        return True

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def discover(self, timeout_s: float = 5.0) -> list[DiscoveredDevice]:
        return [
            DiscoveredDevice(
                name="XBLOOM REPLAY",
                address=f"replay://{self.trace_path.name}",
                rssi=-45,
                transport="replay",
            )
        ]

    async def connect(
        self, address: str | None = None, timeout_s: float = 10.0
    ) -> DiscoveredDevice:
        self._connected = True
        self._cursor = 0
        return (await self.discover())[0]

    async def subscribe(self, callback: NotifyCallback) -> None:
        self._callback = callback

    async def write(self, data: bytes, *, response: bool = False) -> None:
        if not self._connected:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                "ReplayTransport is not connected.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        # Advance to next expected tx event
        while self._cursor < len(self._events) and self._events[self._cursor]["direction"] == "rx":
            rx_bytes = bytes.fromhex(self._events[self._cursor]["raw_hex"])
            self._cursor += 1
            await self._emit(rx_bytes)

        if self._cursor >= len(self._events):
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                "Unexpected extra write beyond end of replay trace.",
                exit_code=ExitCode.DEVICE_REFUSED,
            )

        expected = self._events[self._cursor]
        if self.strict_bytes and expected["raw_hex"] != data.hex():
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                f"Replay tx byte mismatch at event #{self._cursor}.",
                exit_code=ExitCode.DEVICE_REFUSED,
            )
        actual_pf = inspector.parse_frame(data)
        expected_pf = inspector.parse_frame(bytes.fromhex(expected["raw_hex"]))
        if actual_pf.opcode != expected_pf.opcode:
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                f"Replay opcode mismatch: expected {expected_pf.opcode}, got {actual_pf.opcode}.",
                exit_code=ExitCode.DEVICE_REFUSED,
            )
        self._cursor += 1

        # Emit all consecutive rx events triggered by this tx
        while self._cursor < len(self._events) and self._events[self._cursor]["direction"] == "rx":
            rx_bytes = bytes.fromhex(self._events[self._cursor]["raw_hex"])
            self._cursor += 1
            await self._emit(rx_bytes)

    async def _emit(self, raw: bytes) -> None:
        if self._callback is not None:
            res = self._callback(raw)
            if asyncio.iscoroutine(res):
                await res

    async def disconnect(self) -> None:
        self._connected = False

    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(
            transport="replay",
            simulated=True,
            max_write_without_response=185,
            notes=[f"Replaying trace {self.trace_path.name}"],
        )
