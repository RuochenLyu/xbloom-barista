"""Real macOS/Linux Bluetooth LE transport backed by ``bleak`` (lazily imported).

Enforces:
  - Write Without Response on FFE1 (required by macOS CoreBluetooth; WWR=False triggers CBATTErrorDomain 14)
  - GATT service & FFE1/FFE2 characteristic verification before handshake
  - Explicit multi-device disambiguation (honors configured ``device_name``; refuses blind pick)
  - Disconnect callback propagation & bounded disconnect timeout
  - Dynamic ``max_write_without_response_size`` inspection at write time
  - Optional ``bleak-retry-connector`` support when installed
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Literal

from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from .base import DisconnectCallback, DiscoveredDevice, NotifyCallback, TransportCapabilities


def _import_bleak() -> tuple[Any, Any, Any]:
    try:
        from bleak import BleakClient, BleakScanner  # type: ignore[import-not-found]
    except ImportError as exc:
        raise XBarError(
            ErrorCode.E_BLE_UNAVAILABLE,
            "Real BLE transport requires the optional 'ble' dependencies (`bleak`).",
            exit_code=ExitCode.DEVICE_UNAVAILABLE,
            hint="Install BLE extras: `pip install -e '.[ble]'`.",
        ) from exc
    establish_connection: Any = None
    with contextlib.suppress(ImportError):
        from bleak_retry_connector import (  # type: ignore[import-not-found]
            establish_connection as _establish,
        )

        establish_connection = _establish
    return BleakClient, BleakScanner, establish_connection


class BleakTransport:
    def __init__(
        self,
        *,
        device_name_prefix: str = spec.BLE_DEVICE_NAME_PREFIX,
        preferred_device_name: str | None = None,
        post_subscribe_delay_s: float = 0.25,
    ) -> None:
        self._prefix = device_name_prefix
        self._preferred_name = preferred_device_name
        self._post_subscribe_delay_s = post_subscribe_delay_s
        self._client: Any = None
        self._ffe1_char: Any = None
        self._connected_device: DiscoveredDevice | None = None
        self._max_wwr: int = 185
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._disconnect_cb: DisconnectCallback | None = None

    def set_disconnect_callback(self, callback: DisconnectCallback | None) -> None:
        self._disconnect_cb = callback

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
        _, BleakScanner, _ = _import_bleak()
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
                        "Check macOS System Settings > Privacy & Security > Bluetooth for your terminal app "
                        "(CoreBluetooth requires Bluetooth permission in an interactive terminal session)."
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

    def _select_device(self, devices: list[DiscoveredDevice]) -> DiscoveredDevice:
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
        if self._preferred_name:
            needle = self._preferred_name.strip().lower()
            matched = [d for d in devices if needle in d.name.lower()]
            if len(matched) == 1:
                return matched[0]
            if len(matched) > 1:
                devices = matched
            else:
                raise XBarError(
                    ErrorCode.E_DEVICE_NOT_FOUND,
                    f"Configured device_name '{self._preferred_name}' matched none of {[d.name for d in devices]}.",
                    exit_code=ExitCode.DEVICE_UNAVAILABLE,
                    details={"candidates": [d.__dict__ for d in devices]},
                )
        if len(devices) > 1:
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_FOUND,
                f"Multiple xBloom Studio devices found ({len(devices)}); specify --address or device_name.",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
                hint="Pass `--address <UUID>` or configure `device_name` / `device_address` in config.toml.",
                details={"candidates": [d.__dict__ for d in devices]},
            )
        return devices[0]

    async def connect(
        self, address: str | None = None, timeout_s: float = 10.0
    ) -> DiscoveredDevice:
        BleakClient, BleakScanner, establish_connection = _import_bleak()
        target: DiscoveredDevice
        ble_device_obj: Any = None

        if address is None:
            devices = await self.discover(timeout_s=min(timeout_s, 6.0))
            target = self._select_device(devices)
            address = target.address
        else:
            target = DiscoveredDevice(
                name=self._preferred_name or "XBLOOM", address=address, transport="ble"
            )

        def _on_disconnected(_client: Any) -> None:
            if self._disconnect_cb is not None:
                self._disconnect_cb()

        try:
            if establish_connection is not None and hasattr(BleakScanner, "find_device_by_address"):
                with contextlib.suppress(Exception):
                    ble_device_obj = await BleakScanner.find_device_by_address(
                        address, timeout=min(timeout_s, 4.0)
                    )
            if establish_connection is not None and ble_device_obj is not None:
                client = await establish_connection(
                    BleakClient,
                    ble_device_obj,
                    target.name,
                    disconnected_callback=_on_disconnected,
                    max_attempts=2,
                )
            else:
                client = BleakClient(
                    address, timeout=timeout_s, disconnected_callback=_on_disconnected
                )
                await client.connect()
        except XBarError:
            raise
        except Exception as exc:
            raise XBarError(
                ErrorCode.E_DEVICE_NOT_FOUND,
                f"Failed to connect to xBloom Studio at {address}: {exc}",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
                hint="Disconnect the official xBloom Coffee mobile app and retry.",
                retryable=True,
            ) from exc

        # Verify expected xBloom GATT service & characteristics exist
        services = client.services
        svc = services.get_service(spec.BLE_SERVICE_UUID) if services else None
        ffe1 = services.get_characteristic(spec.BLE_FFE1_WRITE_UUID) if services else None
        ffe2 = services.get_characteristic(spec.BLE_FFE2_NOTIFY_UUID) if services else None
        if (
            ffe1 is None
            or ffe2 is None
            or (services and hasattr(services, "get_service") and svc is None)
        ):
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise XBarError(
                ErrorCode.E_DEVICE_REFUSED,
                "Connected BLE peripheral does not expose expected xBloom E0FF/FFE1/FFE2 GATT characteristics.",
                exit_code=ExitCode.DEVICE_UNAVAILABLE,
            )

        self._ffe1_char = ffe1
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

        try:
            await self._client.start_notify(spec.BLE_FFE2_NOTIFY_UUID, _on_notify)
        except Exception as exc:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                f"Failed to subscribe to FFE2 notifications: {exc}",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                retryable=True,
            ) from exc

        if self._post_subscribe_delay_s > 0:
            await asyncio.sleep(self._post_subscribe_delay_s)

    def _current_max_wwr(self) -> int:
        if self._ffe1_char is not None:
            reported = int(getattr(self._ffe1_char, "max_write_without_response_size", 0) or 0)
            if reported > 0:
                self._max_wwr = reported
        return self._max_wwr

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
        max_wwr = self._current_max_wwr()
        # CoreBluetooth can briefly report 20 bytes before MTU negotiation finishes
        if len(data) > max_wwr and max_wwr <= 23:
            await asyncio.sleep(0.2)
            max_wwr = self._current_max_wwr()
        if len(data) > max_wwr:
            raise XBarError(
                ErrorCode.E_WIRE_ROUNDTRIP,
                f"Frame length {len(data)} exceeds BLE max_write_without_response_size ({max_wwr}).",
                exit_code=ExitCode.DEVICE_REFUSED,
            )
        try:
            await self._client.write_gatt_char(spec.BLE_FFE1_WRITE_UUID, data, response=False)
        except XBarError:
            raise
        except Exception as exc:
            raise XBarError(
                ErrorCode.E_LINK_LOST,
                f"BLE GATT write failed: {exc}",
                exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                retryable=True,
            ) from exc

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        self._ffe1_char = None
        if client is not None:
            with contextlib.suppress(TimeoutError, Exception):
                async with asyncio.timeout(3.0):
                    if getattr(client, "is_connected", False):
                        with contextlib.suppress(Exception):
                            await client.stop_notify(spec.BLE_FFE2_NOTIFY_UUID)
                        await client.disconnect()

    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(
            transport="ble",
            simulated=False,
            max_write_without_response=self._current_max_wwr(),
            write_without_response_required=True,
            notes=["macOS/Linux Bleak CoreBluetooth/BlueZ transport"],
        )
