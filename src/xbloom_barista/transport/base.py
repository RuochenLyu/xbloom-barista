"""Byte-level async Transport protocol shared by SimTransport, ReplayTransport, and BleakTransport.

High-level operations (load, slot sync, mode switch) MUST NEVER live on Transport.
Keeping the seam strictly at the byte level ensures the exact same handshake,
ACK gating, notification reassembly, and safety checks run in both offline tests
and real BLE sessions.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

NotifyCallback = Callable[[bytes], Awaitable[None] | None]
DisconnectCallback = Callable[[], None]


@dataclass(frozen=True)
class DiscoveredDevice:
    name: str
    address: str
    rssi: int | None = None
    transport: Literal["sim", "ble", "replay"] = "sim"


@dataclass(frozen=True)
class TransportCapabilities:
    transport: Literal["sim", "ble", "replay"]
    simulated: bool
    max_write_without_response: int = 185
    write_without_response_required: bool = True
    notes: list[str] = field(default_factory=list)


class Transport(Protocol):
    @property
    def kind(self) -> Literal["sim", "ble", "replay"]: ...

    @property
    def simulated(self) -> bool: ...

    @property
    def is_connected(self) -> bool: ...

    async def discover(self, timeout_s: float = 5.0) -> list[DiscoveredDevice]: ...

    async def connect(
        self, address: str | None = None, timeout_s: float = 10.0
    ) -> DiscoveredDevice: ...

    async def subscribe(self, callback: NotifyCallback) -> None: ...

    async def write(self, data: bytes, *, response: bool = False) -> None: ...

    async def disconnect(self) -> None: ...

    def capabilities(self) -> TransportCapabilities: ...
