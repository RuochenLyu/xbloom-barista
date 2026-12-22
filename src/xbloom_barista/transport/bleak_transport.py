"""Real macOS/Linux Bluetooth LE transport backed by ``bleak`` (lazily imported).

Enforces:
  - Write Without Response on FFE1 (required by macOS CoreBluetooth; WWR=False triggers CBATTErrorDomain 14)
  - GATT service & characteristic verification before handshake
  - Optional ``max_write_without_response_size`` guard
  - Clean diagnostic hints for macOS Bluetooth TCC permissions and single-central conflicts
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Literal

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from .base import DiscoveredDevice, NotifyCallback, TransportCapabilities


def _import_bleak() -> tuple[Any, Any]:
    try:
        from bleak import BleakClient, BleakScanner  # type: ignore[import-not-found]
    except ImportError as exc:
        raise XBarError(
            ErrorCode.E_BLE_UNAVAILABLE,
            "Real BLE transport requires the optional 'ble' dependencies (`bleak`).",
            exit_code=ExitCode.DEVICE_UNAVAILABLE,
            hint="Install BLE extras on your home Mac: `pip install -e '.[ble]'`.",
        ) from exc
    return BleakClient, BleakScanner


class BleakTransport:
    def __init__(self, *, device_name_prefix: str = spec.BLE_DEVICE_NAME_PREFIX) -> None:
        self._prefix = device_name_prefix
        self._client: Any = None
        self._connected_device: DiscoveredDevice | None = None
        self._max_wwr: int = 185
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    @property
    def kind(self) -> Literal["sim", "ble", "replay"]:
        return "ble"

    @property
    def simulated(self) -> bool:
        return False

    @property
    def is_connected(self) -> bool:
        return bool(self._client is not None and getattr(self._client, "is_connected", False))

    async def discover(self, timeout_s: float = 5.0) -> list[DiscoveredDevice]:
        _, BleakScanner = _import_bleak()
        try:
            devices = await BleakScanner.discover(timeout=timeout_s, return_adv=True)
        except Exception as exc:
            msg = str(exc)
            if (
                "not authorized" in msg.lower()
                or "tcc" in msg.lower()
                or "bluetooth" in msg.lower()
            ):
                raise XBarError(
                    ErrorCode.E_BLE_PERMISSION,
                    f"Bluetooth scan failed: {msg}",
                    exit_code=ExitCode.DEVICE_UNAVAILABLE,
                    hint=(
                        "Check macOS System Settings > Privacy & Security > Bluetooth for your terminal app. "
                        "If running remotely, prefer a Rex GUI terminal session over plain SSH."
                    ),
                ) from exc
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_FOUND,
                f"BLE scan failed: {msg}",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
            ) from exc

        found: list[DiscoveredDevice] = []
        for _addr, (dev, adv) in devices.items():
            name = (dev.name or getattr(adv, "local_name", None) or "").strip()
            if name.upper().startswith(self._prefix):
                found.append(
                    DiscoveredDevice(
                        name=name,
                        address=str(dev.address),
                        rssi=getattr(adv, "rssi", None),
                        transport="ble",
                    )
                )
        return found

    async def connect(
        self, address: str | None = None, timeout_s: float = 10.0
    ) -> DiscoveredDevice:
        BleakClient, _ = _import_bleak()
        target: DiscoveredDevice | None = None
        if address is None:
            devices = await self.discover(timeout_s=min(timeout_s, 6.0))
            if not devices:
                raise XBarError(
                    ErrorCode.E_DEVICE_NOT_FOUND,
                    "No xBloom Studio found nearby over Bluetooth LE.",
                    exit_code=ExitCode.DEVICE_UNAVAILABLE,
                    hint=(
                        "Ensure xBloom Studio is powered on, within BLE range, and the official "
                        "xBloom Coffee phone app is fully disconnected (BLE allows only 1 central)."
                    ),
                    retryable=True,
                )
            target = devices[0]
            address = target.address
        else:
            target = DiscoveredDevice(name="XBLOOM", address=address, transport="ble")

        client = BleakClient(address, timeout=timeout_s)
        try:
            await client.connect()
        except Exception as exc:
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_FOUND,
                f"Failed to connect to xBloom Studio at {address}: {exc}",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
                hint="Disconnect the official xBloom Coffee mobile app and retry.",
                retryable=True,
            ) from exc

        # Verify expected GATT characteristics exist
        services = client.services
        ffe1 = services.get_characteristic(spec.BLE_FFE1_WRITE_UUID) if services else None
        ffe2 = services.get_characteristic(spec.BLE_FFE2_NOTIFY_UUID) if services else None
        if ffe1 is None or ffe2 is None:
            await client.disconnect()
            raise XBarError(
                ErrorCode.E_DEVICE_REFUSED,
                "Connected BLE peripheral does not expose xBloom FFE1/FFE2 GATT characteristics.",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
            )

        self._max_wwr = int(getattr(ffe1, "max_write_without_response_size", 185) or 185)
        self._client = client
        self._connected_device = target
        return target

    async def subscribe(self, callback: NotifyCallback) -> None:
        if not self.is_connected:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                "Cannot subscribe before BLE connection is established.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )

        def _on_notify(_sender: Any, data: bytearray) -> None:
            res = callback(bytes(data))
            if asyncio.iscoroutine(res):
                task = asyncio.create_task(res)
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)

        await self._client.start_notify(spec.BLE_FFE2_NOTIFY_UUID, _on_notify)

    async def write(self, data: bytes, *, response: bool = False) -> None:
        if not self.is_connected:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                "BLE connection lost before write.",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            )
        if response:
            raise XBarError(
                ErrorCode.E_SAFETY_POLICY,
                "Write With Response is disabled on xBloom Studio (causes CBATTErrorDomain 14 on macOS).",
                exit_code=ExitCode.SAFETY_REJECTED,
            )
        if len(data) > self._max_wwr:
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                f"Frame length {len(data)} exceeds BLE max_write_without_response_size ({self._max_wwr}).",
                exit_code=ExitCode.DEVICE_REFUSED,
            )
        await self._client.write_gatt_char(spec.BLE_FFE1_WRITE_UUID, data, response=False)

    async def disconnect(self) -> None:
        if self._client is not None:
            try:
                if getattr(self._client, "is_connected", False):
                    with contextlib.suppress(Exception):
                        await self._client.stop_notify(spec.BLE_FFE2_NOTIFY_UUID)
                    await self._client.disconnect()
            finally:
                self._client = None

    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(
            transport="ble",
            simulated=False,
            max_write_without_response=self._max_wwr,
            write_without_response_required=True,
            notes=["macOS/Linux Bleak CoreBluetooth transport"],
        )
