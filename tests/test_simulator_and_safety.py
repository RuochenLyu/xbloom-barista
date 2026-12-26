"""Hostile stateful simulator, safety state machine, mutex, preset 3-slot, and replay tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from xbloom_barista.config import AppConfig
from xbloom_barista.device.session import DeviceSession, device_mutex
from xbloom_barista.device.state_machine import BrewState
from xbloom_barista.domain import spec
from xbloom_barista.domain.errors import ErrorCode, XBarError
from xbloom_barista.domain.models import GrinderConfig, PourStep, Recipe
from xbloom_barista.protocol import xbloom_adapter
from xbloom_barista.services import brew_service
from xbloom_barista.transport.replay import ReplayTransport, TraceRecorder
from xbloom_barista.transport.simulator import SimTransport
from xbloom_barista.validation.validator import compile_recipe


def _sample_recipe(grind_size: int = 55) -> Recipe:
    return Recipe(
        id=f"sim-test-g{grind_size}",
        name="Sim Test",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=grind_size, rpm=90),
        pours=[
            PourStep(volume_ml=45, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=35),
            PourStep(volume_ml=65, temperature=93, flow_ml_s=3.2, pattern="spiral", pause_s=15),
            PourStep(volume_ml=70, temperature=92, flow_ml_s=3.2, pattern="circular", pause_s=15),
            PourStep(volume_ml=60, temperature=91, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )


async def test_load_arms_machine_never_sends_start_and_updates_grind() -> None:
    sim = SimTransport(initial_grind=40, initial_mode="pro")
    recipe = _sample_recipe(grind_size=55)
    compiled, _ = compile_recipe(recipe)

    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        outcome = await session.load_recipe(recipe, compiled)

    assert outcome.load_state == BrewState.ARMED
    assert outcome.start_command_sent is False
    assert outcome.acknowledged_opcodes == [8100, 8102, 8104, 8001]
    assert outcome.readback_grind == 55
    assert sim.state.grind_size_current == 55
    assert sim.state.start_opcode_received is False
    assert sim.state.hot_water_dispensed is False
    assert spec.CMD_EXECUTE not in sim.state.received_opcodes


async def test_hostile_sim_silently_drops_commands_without_handshake() -> None:
    sim = SimTransport(initial_grind=40)
    await sim.connect()
    received: list[bytes] = []
    await sim.subscribe(lambda data: received.append(data))
    # Send 8102 without 8100 handshake -> firmware silently drops it
    await sim.write(xbloom_adapter.build_bypass_dose_frame(15), response=False)
    assert received == []
    assert sim.state.last_dose_8102 is None
    await sim.disconnect()


async def test_write_with_response_rejected_like_macos_corebluetooth() -> None:
    sim = SimTransport()
    await sim.connect()
    with pytest.raises(XBarError) as exc_info:
        await sim.write(xbloom_adapter.build_handshake_frame(), response=True)
    assert exc_info.value.code == ErrorCode.E_SAFETY_POLICY
    await sim.disconnect()


async def test_auto_mode_blocks_load_unless_auto_switch_pro_enabled() -> None:
    recipe = _sample_recipe(grind_size=58)
    compiled, _ = compile_recipe(recipe)

    # Blocked by default in Auto mode
    sim_auto = SimTransport(scenario="auto-mode")
    async with DeviceSession(sim_auto, command_timeout_s=1.0) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, auto_switch_pro=False)
        assert exc_info.value.code == ErrorCode.E_DEVICE_NOT_PRO_MODE

    # Succeeds when --auto-switch-pro explicitly enabled
    sim_auto2 = SimTransport(scenario="auto-mode")
    async with DeviceSession(sim_auto2, command_timeout_s=1.0) as session:
        outcome = await session.load_recipe(recipe, compiled, auto_switch_pro=True)
        assert outcome.readback_grind == 58
        assert sim_auto2.state.mode == "pro"


async def test_stale_grind_bug_caught_by_readback() -> None:
    sim = SimTransport(scenario="stale-grind", initial_grind=40)
    recipe = _sample_recipe(grind_size=62)
    compiled, _ = compile_recipe(recipe)

    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, verify_grind_readback=True)
        assert exc_info.value.code == ErrorCode.E_GRIND_NOT_COMMITTED
        assert session.state.brew == BrewState.REJECTED


async def test_low_water_busy_drop_ack_and_disconnect_faults() -> None:
    recipe = _sample_recipe(grind_size=55)
    compiled, _ = compile_recipe(recipe)

    # Low water
    async with DeviceSession(SimTransport(scenario="low-water"), command_timeout_s=1.0) as s:
        with pytest.raises(XBarError) as exc:
            await s.load_recipe(recipe, compiled)
        assert exc.value.code == ErrorCode.E_DEVICE_LOW_WATER

    # Busy refusal frame (bit 256)
    async with DeviceSession(SimTransport(scenario="busy"), command_timeout_s=1.0) as s:
        with pytest.raises(XBarError) as exc:
            await s.load_recipe(recipe, compiled)
        assert exc.value.code == ErrorCode.E_DEVICE_REFUSED

    # Dropped ACK -> timeout
    async with DeviceSession(SimTransport(scenario="drop-ack"), command_timeout_s=0.2) as s:
        with pytest.raises(XBarError) as exc:
            await s.load_recipe(recipe, compiled)
        assert exc.value.code == ErrorCode.E_COMMAND_TIMEOUT

    # Mid-load disconnect after 8102
    async with DeviceSession(
        SimTransport(scenario="disconnect-after-dose"), command_timeout_s=0.5
    ) as s:
        with pytest.raises(XBarError) as exc:
            await s.load_recipe(recipe, compiled)
        assert exc.value.code == ErrorCode.E_LINK_LOST


async def test_fragmented_ble_notifications_reassemble_cleanly() -> None:
    sim = SimTransport(scenario="fragment-notify", initial_grind=40)
    recipe = _sample_recipe(grind_size=52)
    compiled, _ = compile_recipe(recipe)

    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        outcome = await session.load_recipe(recipe, compiled)
        assert outcome.readback_grind == 52
        assert outcome.acknowledged_opcodes == [8100, 8102, 8104, 8001]


async def test_trace_record_and_replay_regression(tmp_path: Path) -> None:
    trace_path = tmp_path / "load-trace.jsonl"
    recipe = _sample_recipe(grind_size=56)
    compiled, _ = compile_recipe(recipe)

    # Record from SimTransport
    sim = SimTransport(initial_grind=40)
    recorder = TraceRecorder(trace_path)
    async with DeviceSession(sim, command_timeout_s=1.0, trace_recorder=recorder) as session:
        await session.load_recipe(recipe, compiled)
    assert trace_path.is_file()

    # Replay back deterministically without simulator
    replay = ReplayTransport(trace_path, strict_bytes=True)
    async with DeviceSession(replay, command_timeout_s=1.0) as session:
        outcome = await session.load_recipe(recipe, compiled)
        assert outcome.readback_grind == 56
        assert outcome.acknowledged_opcodes == [8100, 8102, 8104, 8001]


async def test_three_slot_preset_sync_requires_confirm_hash(tmp_path: Path) -> None:
    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    manifest = Path(__file__).resolve().parents[1] / "examples/presets/three-slots.yaml"
    planned = brew_service.plan_preset_sync(cfg, manifest)
    plan_hash = planned["plan"]["plan_hash"]
    assert planned["plan"]["contains_start_opcode"] is False
    assert len(planned["plan"]["frames"]) == 3

    # Missing/wrong confirm hash rejected
    with pytest.raises(XBarError) as exc:
        await brew_service.sync_presets_to_device(
            cfg, manifest, confirm_plan_hash="sha256:wrong", cli_transport="sim"
        )
    assert exc.value.code == ErrorCode.E_SAFETY_POLICY

    # Valid confirm hash succeeds on simulator
    kind, simulated, res = await brew_service.sync_presets_to_device(
        cfg, manifest, confirm_plan_hash=plan_hash, cli_transport="sim"
    )
    assert kind == "sim"
    assert simulated is True
    assert res["acknowledged_opcodes"] == [8100, 11510, 11510, 11510]


def test_device_mutex_blocks_concurrent_holder(tmp_path: Path) -> None:
    lock = tmp_path / "ble.lock"
    with device_mutex(lock), pytest.raises(XBarError) as exc, device_mutex(lock):
        pass
    assert exc.value.code == ErrorCode.E_DEVICE_LOCKED


@pytest.mark.parametrize(
    "scenario,expected_code",
    [
        ("no-machine-info", ErrorCode.E_MACHINE_INFO_TIMEOUT),
        ("no-refresh-info", ErrorCode.E_MACHINE_INFO_TIMEOUT),
        ("truncated-machine-info", ErrorCode.E_MACHINE_INFO_INVALID),
        ("busy-brewing", ErrorCode.E_DEVICE_BUSY),
        ("fault-active", ErrorCode.E_DEVICE_FAULT),
        ("low-water-mid-load", ErrorCode.E_DEVICE_LOW_WATER),
    ],
)
async def test_hostile_p0_scenarios_block_unsafe_loads(
    scenario: str, expected_code: ErrorCode
) -> None:
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)
    sim = SimTransport(scenario=scenario, initial_grind=40)
    async with DeviceSession(sim, command_timeout_s=0.25) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan)
        assert exc_info.value.code == expected_code


async def test_plumbed_config_cannot_override_device_tank_limit() -> None:
    # 25g * 1:21 = 525 mL passes offline validation with water_source="plumbed",
    # but MUST be rejected at load time when machine reports tank water source!
    recipe = Recipe(
        id="plumbed-over-500",
        name="Plumbed Over 500",
        dripper="other",
        dose_g=25,
        ratio=21.0,
        grinder=GrinderConfig(enabled=True, size=64, rpm=90),
        pours=[
            PourStep(volume_ml=125, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=200, temperature=92, flow_ml_s=3.2, pattern="spiral", pause_s=15),
            PourStep(volume_ml=200, temperature=91, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )
    compiled, plan = compile_recipe(recipe, water_source="plumbed")
    sim = SimTransport(initial_grind=40)
    sim.state.water_source = "tank"
    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan, config_water_source="plumbed")
        assert exc_info.value.code == ErrorCode.E_WATER_TANK_LIMIT


async def test_stale_grind_sends_8017_unload_and_reports_details() -> None:
    sim = SimTransport(scenario="stale-grind", initial_grind=40)
    recipe = _sample_recipe(grind_size=62)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan, verify_grind_readback=True)
        assert exc_info.value.code == ErrorCode.E_GRIND_NOT_COMMITTED
        assert exc_info.value.details.get("unload_acked") is True
    assert spec.CMD_QUIT_RECIPE in sim.state.received_opcodes


async def test_complete_on_watch_updates_brew_record_and_status(tmp_path: Path) -> None:
    from xbloom_barista.storage.journal import JournalStore

    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    recipe = _sample_recipe(grind_size=55)
    _, simulated, res = await brew_service.load_recipe_to_device(
        cfg,
        recipe.model_dump(mode="json"),
        cli_transport="sim",
        scenario="complete-on-watch",
        watch_s=0.3,
    )
    assert simulated is True
    assert res["load_state"] == "ARMED"
    assert res["observed_brew_state"] == "COMPLETED"
    assert res["state"] == "COMPLETED"
    assert res["brew_started"] is True
    assert res["start_command_sent"] is False
    assert res["watch_end_reason"] in ("brew_completed", "completed_duration")
    assert res["telemetry_event_count"] >= 2

    stored = JournalStore(cfg).get_brew(res["brew_id"])
    assert stored.execution.status == "completed"


async def test_disconnect_on_watch_reports_link_lost() -> None:
    sim = SimTransport(scenario="disconnect-on-watch", initial_grind=40)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(sim, command_timeout_s=1.0) as session:
        outcome = await session.load_recipe(recipe, compiled, plan=plan)
        assert outcome.load_state == BrewState.ARMED
        summary = await session.watch_events(duration_s=0.3)
        assert summary.end_reason == "link_lost"


async def test_partial_preset_sync_raises_e_preset_partial_sync(tmp_path: Path) -> None:
    cfg = AppConfig(home_dir=tmp_path / "xbar_home", command_timeout_s=0.15)
    manifest = Path(__file__).resolve().parents[1] / "examples/presets/three-slots.yaml"
    plan_hash = brew_service.plan_preset_sync(cfg, manifest)["plan"]["plan_hash"]

    with pytest.raises(XBarError) as exc_info:
        await brew_service.sync_presets_to_device(
            cfg,
            manifest,
            confirm_plan_hash=plan_hash,
            cli_transport="sim",
            scenario="partial-preset-fail",
        )
    assert exc_info.value.code == ErrorCode.E_PRESET_PARTIAL_SYNC
    assert exc_info.value.details.get("acknowledged_slots") == ["A"]
    assert exc_info.value.details.get("failed_slot") == "B"


async def test_post_load_journal_failure_preserves_armed_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xbloom_barista.storage.journal import JournalStore

    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    recipe = _sample_recipe(grind_size=55)

    def _boom(self: JournalStore, record: object) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(JournalStore, "save_brew", _boom)

    _, simulated, res = await brew_service.load_recipe_to_device(
        cfg,
        recipe.model_dump(mode="json"),
        cli_transport="sim",
    )
    assert simulated is True
    assert res["state"] == "ARMED"
    assert res["journal_saved"] is False
    assert any(
        "journal" in (w.get("message", "") if isinstance(w, dict) else str(w)).lower()
        for w in res["warnings"]
    )


async def test_bleak_transport_disambiguation_disconnect_and_mtu_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types
    from typing import ClassVar

    from xbloom_barista.transport.bleak_transport import BleakTransport

    class _FakeDev:
        def __init__(self, address: str, name: str) -> None:
            self.address = address
            self.name = name

    class _FakeAdv:
        def __init__(self, rssi: int = -50, uuids: list[str] | None = None) -> None:
            self.rssi = rssi
            self.service_uuids = uuids or [spec.BLE_SERVICE_UUID]

    class _FakeScanner:
        devices: ClassVar[dict[str, tuple[_FakeDev, _FakeAdv]]] = {}

        @classmethod
        async def discover(cls, timeout: float = 5.0, return_adv: bool = False):
            return cls.devices

    class _FakeServices:
        def __init__(self, max_wwr: int = 20) -> None:
            self._ffe1 = types.SimpleNamespace(
                uuid=spec.BLE_FFE1_WRITE_UUID, max_write_without_response_size=max_wwr
            )
            self._ffe2 = types.SimpleNamespace(uuid=spec.BLE_FFE2_NOTIFY_UUID)
            self._svc = types.SimpleNamespace(uuid=spec.BLE_SERVICE_UUID)

        def get_service(self, uuid: str):
            return self._svc if uuid.lower() == spec.BLE_SERVICE_UUID else None

        def get_characteristic(self, uuid: str):
            if uuid.lower() == spec.BLE_FFE1_WRITE_UUID:
                return self._ffe1
            if uuid.lower() == spec.BLE_FFE2_NOTIFY_UUID:
                return self._ffe2
            return None

    class _FakeClient:
        last_disconnect_cb = None

        def __init__(self, device, timeout: float = 10.0, disconnected_callback=None) -> None:
            self.is_connected = False
            self.services = _FakeServices(max_wwr=20)
            _FakeClient.last_disconnect_cb = disconnected_callback

        async def connect(self) -> None:
            self.is_connected = True

        async def disconnect(self) -> None:
            self.is_connected = False

        async def start_notify(self, uuid: str, cb) -> None:
            pass

        async def stop_notify(self, uuid: str) -> None:
            pass

        async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
            pass

    fake_bleak = types.ModuleType("bleak")
    fake_bleak.BleakClient = _FakeClient  # type: ignore[attr-defined]
    fake_bleak.BleakScanner = _FakeScanner  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "bleak", fake_bleak)
    monkeypatch.setitem(sys.modules, "bleak_retry_connector", None)  # type: ignore[arg-type]

    # 1. Multiple matching devices without address -> clear disambiguation error
    _FakeScanner.devices = {
        "ADDR-1": (_FakeDev("ADDR-1", "xBloom Studio A"), _FakeAdv(-55)),
        "ADDR-2": (_FakeDev("ADDR-2", "xBloom Studio B"), _FakeAdv(-60)),
    }
    tr = BleakTransport(post_subscribe_delay_s=0.0)
    with pytest.raises(XBarError) as exc_multi:
        await tr.connect()
    assert exc_multi.value.code == ErrorCode.E_DEVICE_NOT_FOUND
    assert len(exc_multi.value.details.get("candidates", [])) == 2

    # 2. Single device connects, propagates disconnect callback, and checks oversized write against MTU
    _FakeScanner.devices = {
        "ADDR-1": (_FakeDev("ADDR-1", "xBloom Studio"), _FakeAdv(-55)),
    }
    disconnected_seen = False

    def _on_disc() -> None:
        nonlocal disconnected_seen
        disconnected_seen = True

    tr.set_disconnect_callback(_on_disc)
    dev = await tr.connect()
    assert dev.address == "ADDR-1"
    with pytest.raises(XBarError) as exc_mtu:
        await tr.write(b"x" * 60, response=False)
    assert exc_mtu.value.code == ErrorCode.E_WIRE_ROUNDTRIP

    assert _FakeClient.last_disconnect_cb is not None
    _FakeClient.last_disconnect_cb(tr._client)
    assert disconnected_seen is True
    await tr.disconnect()


class _FakeRealBleTransport:
    """In-memory non-simulated (`simulated=False`) BLE transport for deterministic real-J15 tests."""

    def __init__(
        self,
        *,
        initial_ui_state: int = 1,
        initial_grind: int = 54,
        mode_hex: str = "00000000",
        sleep_first_conn: bool = False,
        drop_8001_ack_after_arm: bool = False,
        refuse_8017_exit: bool = False,
        drop_first_11510: bool = False,
    ) -> None:
        self.ui_state = initial_ui_state
        self.grind = initial_grind
        self.mode_hex = mode_hex
        self.sleep_first_conn = sleep_first_conn
        self.drop_8001_ack_after_arm = drop_8001_ack_after_arm
        self.refuse_8017_exit = refuse_8017_exit
        self.drop_first_11510 = drop_first_11510
        self.connect_count = 0
        self.tx_opcodes: list[int] = []
        self._connected = False
        self._cb = None
        self._disc_cb = None

    @property
    def kind(self):
        return "ble"

    @property
    def simulated(self) -> bool:
        return False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def set_disconnect_callback(self, cb) -> None:
        self._disc_cb = cb

    async def discover(self, timeout_s: float = 5.0):
        from xbloom_barista.transport.base import DiscoveredDevice

        return [
            DiscoveredDevice(name="XBLOOM TEST", address="FAKE-BLE-UUID", rssi=-60, transport="ble")
        ]

    async def connect(self, address: str | None = None, timeout_s: float = 10.0):
        from xbloom_barista.transport.base import DiscoveredDevice

        self.connect_count += 1
        self._connected = True
        return DiscoveredDevice(
            name="XBLOOM TEST", address=address or "FAKE-BLE-UUID", rssi=-60, transport="ble"
        )

    async def subscribe(self, callback) -> None:
        self._cb = callback

    async def disconnect(self) -> None:
        self._connected = False

    def capabilities(self):
        from xbloom_barista.transport.base import TransportCapabilities

        return TransportCapabilities(
            transport="ble",
            simulated=False,
            max_write_without_response=244,
            write_without_response_required=True,
        )

    def _emit(self, frame: bytes) -> None:
        if self._cb is not None:
            self._cb(frame)

    def _machine_info_frame(self) -> bytes:
        import struct

        from xbloom_barista.protocol import inspector

        buf = bytearray(63)
        buf[0:13] = b"XBJ15TEST0001"
        buf[19:29] = b"V12.0D.500"
        buf[29:33] = struct.pack("<f", 101325.0)
        buf[33] = 1
        buf[36] = 0
        buf[37] = (self.grind + spec.GRIND_REPORT_OFFSET) & 0xFF
        buf[39] = 220
        buf[40] = 1
        buf[41] = 0
        buf[42] = self.ui_state & 0xFF
        buf[51:55] = bytes.fromhex(self.mode_hex)
        return inspector.build_inbound_frame(spec.NOTIFY_MACHINE_INFO, bytes(buf))

    async def write(self, data: bytes, *, response: bool = False) -> None:
        import struct

        from xbloom_barista.protocol import inspector

        pf = inspector.parse_frame(data)
        self.tx_opcodes.append(pf.opcode)

        if self.sleep_first_conn and self.connect_count == 1:
            return  # Deep sleep: zero inbound frames on first connection

        if pf.opcode == spec.CMD_HANDSHAKE:
            self._emit(inspector.build_inbound_frame(spec.CMD_HANDSHAKE, b"\x00\x00\x00\x00"))
            self._emit(self._machine_info_frame())
            self._emit(
                inspector.build_inbound_frame(spec.NOTIFY_WATER_VOLUME, struct.pack("<f", 0.0))
            )
            self._emit(inspector.build_inbound_frame(spec.NOTIFY_WEIGHT_2, struct.pack("<f", 0.0)))
            if self.ui_state in spec.ACTIVITY_IDLE_CODES:
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 29)
                    )
                )
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", self.ui_state)
                    )
                )
            return

        if pf.opcode in (spec.CMD_BYPASS_DOSE, spec.CMD_SET_CUP):
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
            return

        if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
            self.ui_state = spec.ACTIVITY_HELD_CODE
            if self.drop_8001_ack_after_arm:
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", spec.ACTIVITY_HELD_CODE)
                    )
                )
                return  # Drop 8001 ACK even though machine entered ui_state=31
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
            self._emit(
                inspector.build_inbound_frame(
                    spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", spec.ACTIVITY_HELD_CODE)
                )
            )
            return

        if pf.opcode == spec.CMD_QUIT_RECIPE:
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
            if not self.refuse_8017_exit:
                self.ui_state = 1
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 1)
                    )
                )
            return

        if pf.opcode == spec.CMD_BREW_STOP:
            self.ui_state = 1
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
            return

        if pf.opcode == spec.CMD_MODE_TYPE:
            if pf.payload.hex() == "00000000":
                self.mode_hex = "00000000"
                self.ui_state = spec.ACTIVITY_PRO_HOME_CODE
            elif pf.payload.hex() == "91327856":
                self.mode_hex = "91327856"
                self.ui_state = spec.ACTIVITY_AUTO_HOME_CODE
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
            self._emit(
                inspector.build_inbound_frame(
                    spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", self.ui_state)
                )
            )
            return

        if pf.opcode == spec.CMD_SLOT_RECIPE_SEND:
            if self.drop_first_11510:
                self.drop_first_11510 = False
                return
            self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))


async def test_real_ble_load_deferred_grind_and_ui_31_stays_armed() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=1, initial_grind=54)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(tr, command_timeout_s=0.3) as session:
        outcome = await session.load_recipe(recipe, compiled, plan=plan)
        assert outcome.load_state == BrewState.ARMED
        assert session.state.brew == BrewState.ARMED
        assert session.state.ui_state == 31
        assert outcome.readback_grind == 54
        assert outcome.readback_status == "deferred"
        assert session.state.reported_water_ml == 0.0
        assert session.state.last_scale_g == 0.0


async def test_real_ble_cold_connect_ui_31_blocks_load_and_cancel_uses_8017() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=31, initial_grind=54)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(tr, command_timeout_s=0.3) as session:
        assert session.state.brew == BrewState.HELD_UNKNOWN
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan)
        assert exc_info.value.code == ErrorCode.E_DEVICE_BUSY

        op = await session.cancel_brew()
        assert op == spec.CMD_QUIT_RECIPE
        assert tr.ui_state == 1


async def test_real_ble_cancel_held_unknown_falls_back_to_40519_when_8017_fails() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=31, refuse_8017_exit=True)
    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        assert session.state.brew == BrewState.HELD_UNKNOWN
        op = await session.cancel_brew()
        assert op == spec.CMD_BREW_STOP
        assert spec.CMD_QUIT_RECIPE in tr.tx_opcodes
        assert spec.CMD_BREW_STOP in tr.tx_opcodes


async def test_real_ble_8001_timeout_probes_ui_31_and_unloads_without_resending() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=1, drop_8001_ack_after_arm=True)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan)
        assert exc_info.value.code == ErrorCode.E_COMMAND_TIMEOUT
        assert exc_info.value.details.get("unload_acked") is True
        assert exc_info.value.details.get("machine_may_be_armed") is False
        # Must NOT blindly resend 8001 after observing ui_state=31!
        assert tr.tx_opcodes.count(spec.CMD_RECIPE_GRIND) == 1
        assert spec.CMD_QUIT_RECIPE in tr.tx_opcodes


async def test_real_ble_sleep_reconnect_on_zero_inbound_handshake() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=1, sleep_first_conn=True)
    async with DeviceSession(
        tr, command_timeout_s=0.1, handshake_retries=2, sleep_reconnect_delay_s=0.01
    ) as session:
        assert tr.connect_count == 2
        assert session.state.brew == BrewState.IDLE
        assert session.state.mode == "pro"


async def test_real_ble_preset_sync_never_retries_11510(tmp_path: Path) -> None:
    from xbloom_barista.services.brew_service import _load_manifest_and_recipes

    tr = _FakeRealBleTransport(initial_ui_state=1, drop_first_11510=True)
    manifest_path = Path(__file__).resolve().parents[1] / "examples/presets/three-slots.yaml"
    manifest, slot_recipes, plan = _load_manifest_and_recipes(manifest_path, water_source="tank")
    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.sync_presets(manifest, slot_recipes, plan=plan)
        assert exc_info.value.code == ErrorCode.E_COMMAND_TIMEOUT
        assert tr.tx_opcodes.count(spec.CMD_SLOT_RECIPE_SEND) == 1


async def test_strict_mode_bytes_reject_unknown_hex_as_none() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=1, mode_hex="deadbeef")
    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        assert session.state.mode is None


async def test_cold_busy_ui_state_stays_brewing_and_unknown_ui_stays_unknown() -> None:
    for busy_code in (16, 34, 36):
        tr = _FakeRealBleTransport(initial_ui_state=busy_code)
        async with DeviceSession(tr, command_timeout_s=0.2) as session:
            assert session.state.brew == BrewState.BREWING

    tr_unk = _FakeRealBleTransport(initial_ui_state=99)
    async with DeviceSession(tr_unk, command_timeout_s=0.2) as session:
        assert session.state.brew == BrewState.UNKNOWN


async def test_link_drop_after_8001_reports_machine_may_be_armed_true() -> None:
    class _DropOn8001Transport(_FakeRealBleTransport):
        async def write(self, data: bytes, *, response: bool = False) -> None:
            from xbloom_barista.protocol import inspector

            pf = inspector.parse_frame(data)
            if pf.opcode == spec.CMD_RECIPE_GRIND:
                self.tx_opcodes.append(pf.opcode)
                self._connected = False
                if self._disc_cb is not None:
                    self._disc_cb()
                return
            await super().write(data, response=response)

    tr = _DropOn8001Transport(initial_ui_state=1)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)
    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan)
        assert exc_info.value.code == ErrorCode.E_LINK_LOST
        assert exc_info.value.details.get("machine_may_be_armed") is True


async def test_40519_without_idle_confirmation_raises_instead_of_false_cancel() -> None:
    class _Stuck40519Transport(_FakeRealBleTransport):
        async def write(self, data: bytes, *, response: bool = False) -> None:
            from xbloom_barista.protocol import inspector

            pf = inspector.parse_frame(data)
            if pf.opcode == spec.CMD_BREW_STOP:
                self.tx_opcodes.append(pf.opcode)
                self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
                return  # Remains stuck at ui_state=31
            await super().write(data, response=response)

    tr = _Stuck40519Transport(initial_ui_state=31, refuse_8017_exit=True)
    async with DeviceSession(tr, command_timeout_s=0.2) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.cancel_brew()
        assert exc_info.value.code == ErrorCode.E_COMMAND_TIMEOUT


def test_scale_settle_activity_4_5_does_not_clobber_brew_state() -> None:
    from xbloom_barista.device.state_machine import DeviceSafetyState

    for start_state in (BrewState.IDLE, BrewState.LOADING, BrewState.ARMED, BrewState.COMPLETED):
        st = DeviceSafetyState(brew=start_state)
        st.apply_activity(4)
        st.apply_activity(5)
        assert st.brew == start_state


async def test_real_ble_mode_switch_fast_8023_and_load_skips_redundant_8100() -> None:
    tr = _FakeRealBleTransport(initial_ui_state=65, initial_grind=54, mode_hex="91327856")
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(tr, command_timeout_s=0.3) as session:
        assert session.state.mode == "auto"
        # Auto -> Pro confirmed directly by 8023=1 without sending an extra 8100
        switched = await session.set_mode("pro")
        assert switched is True
        assert session.state.mode == "pro"
        assert session.state.ui_state == 1
        assert tr.tx_opcodes.count(spec.CMD_HANDSHAKE) == 1

        # Idempotent no-op when already in Pro
        assert await session.set_mode("pro") is False

        # Load recipe: 8023=31 confirms ARMED directly without an extra post-8001 8100
        outcome = await session.load_recipe(recipe, compiled, plan=plan)
        assert outcome.load_state == BrewState.ARMED
        assert outcome.readback_status == "deferred"
        assert tr.tx_opcodes.count(spec.CMD_HANDSHAKE) == 1

        # Unload and switch back Pro -> Auto via 11511 + 8023=65
        assert await session.unload_recipe() is True
        switched_back = await session.set_mode("auto")
        assert switched_back is True
        assert session.state.mode == "auto"
        assert session.state.ui_state == 65
        assert tr.tx_opcodes.count(spec.CMD_MODE_TYPE) == 2


async def test_real_ble_sleep_reconnect_supports_two_wake_cycles() -> None:
    class _TwoSleepTransport(_FakeRealBleTransport):
        async def write(self, data: bytes, *, response: bool = False) -> None:
            if self.connect_count <= 2:
                return  # Deep sleep across first 2 attempts
            await super().write(data, response=response)

    tr = _TwoSleepTransport(initial_ui_state=1)
    async with DeviceSession(
        tr,
        command_timeout_s=0.1,
        handshake_retries=1,
        sleep_reconnect_delay_s=0.01,
        sleep_reconnect_attempts=2,
    ) as session:
        assert tr.connect_count == 3
        assert session.state.brew == BrewState.IDLE


async def test_bleak_transport_filtered_service_scan_and_no_double_scan(monkeypatch) -> None:
    import sys
    import types

    from xbloom_barista.transport.bleak_transport import BleakTransport

    scan_calls: list[dict[str, object]] = []

    class _FakeChar:
        max_write_without_response_size = 244

    class _FakeServices:
        def get_service(self, uuid: str):
            return object() if uuid == spec.BLE_SERVICE_UUID else None

        def get_characteristic(self, uuid: str):
            return _FakeChar()

    class _FakeDev:
        def __init__(self, address: str, name: str) -> None:
            self.address = address
            self.name = name

    class _FakeClient:
        connect_calls = 0

        def __init__(self, target, timeout: float = 10.0, disconnected_callback=None) -> None:
            self.target = target
            self.is_connected = False
            self.services = _FakeServices()

        async def connect(self) -> None:
            _FakeClient.connect_calls += 1
            self.is_connected = True

        async def disconnect(self) -> None:
            self.is_connected = False

        async def stop_notify(self, uuid: str) -> None:
            pass

    class _FakeScanner:
        return_on_filtered = True
        return_on_unfiltered = False

        @classmethod
        async def find_device_by_address(cls, addr: str, timeout: float = 4.0, **kwargs):
            scan_calls.append({"addr": addr, "timeout": timeout, **kwargs})
            if kwargs.get("service_uuids") and cls.return_on_filtered:
                return _FakeDev(addr, "XBLOOM FAST")
            if not kwargs.get("service_uuids") and cls.return_on_unfiltered:
                return _FakeDev(addr, "XBLOOM FALLBACK")
            return None

    fake_bleak = types.ModuleType("bleak")
    fake_bleak.BleakClient = _FakeClient  # type: ignore[attr-defined]
    fake_bleak.BleakScanner = _FakeScanner  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "bleak", fake_bleak)
    monkeypatch.setitem(sys.modules, "bleak_retry_connector", None)  # type: ignore[arg-type]

    # 1. Fast path: filtered service_uuids succeeds in 1 scan call
    tr = BleakTransport(post_subscribe_delay_s=0.0)
    await tr.connect(address="UUID-FAST")
    assert len(scan_calls) == 1
    assert scan_calls[0].get("service_uuids") == [spec.BLE_SERVICE_UUID]
    await tr.disconnect()

    # 2. Miss path: filtered -> unfiltered fallback -> raises E_DEVICE_NOT_FOUND (no 3rd scan via BleakClient)
    scan_calls.clear()
    _FakeScanner.return_on_filtered = False
    _FakeScanner.return_on_unfiltered = False
    _FakeClient.connect_calls = 0
    with pytest.raises(XBarError) as exc_miss:
        await tr.connect(address="UUID-MISSING")
    assert exc_miss.value.code == ErrorCode.E_DEVICE_NOT_FOUND
    assert len(scan_calls) == 2
    assert _FakeClient.connect_calls == 0

    # 3. Bluetooth turned off / permission error must map to E_BLE_PERMISSION even with explicit address
    class _OffScanner(_FakeScanner):
        @classmethod
        async def find_device_by_address(cls, addr: str, timeout: float = 4.0, **kwargs):
            raise RuntimeError("Bluetooth device is turned off")

    fake_bleak.BleakScanner = _OffScanner  # type: ignore[attr-defined]
    with pytest.raises(XBarError) as exc_off:
        await tr.connect(address="UUID-OFF")
    assert exc_off.value.code == ErrorCode.E_BLE_PERMISSION


async def test_p0_load_31_then_user_exit_1_refuses_arm_and_blocks_8002() -> None:
    import struct

    from xbloom_barista.protocol import inspector

    class _ExitAfterArmTransport(_FakeRealBleTransport):
        async def write(self, data: bytes, *, response: bool = False) -> None:
            pf = inspector.parse_frame(data)
            if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
                self.tx_opcodes.append(pf.opcode)
                self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", spec.ACTIVITY_HELD_CODE)
                    )
                )
                # Machine exits armed screen back to home 1 immediately after 31
                self.ui_state = 1
                self._emit(
                    inspector.build_inbound_frame(
                        spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 1)
                    )
                )
                return
            await super().write(data, response=response)

    tr = _ExitAfterArmTransport(initial_ui_state=1, initial_grind=54)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)
    async with DeviceSession(tr, command_timeout_s=0.3) as session:
        with pytest.raises(XBarError) as exc_info:
            await session.load_recipe(recipe, compiled, plan=plan)
        assert exc_info.value.code == ErrorCode.E_DEVICE_REFUSED
        assert session.state.brew != BrewState.ARMED
        with pytest.raises(XBarError) as exc_exec:
            await session.execute_armed_recipe()
        assert exc_exec.value.code == ErrorCode.E_SAFETY_POLICY
        assert spec.CMD_EXECUTE not in tr.tx_opcodes


async def test_p0_execute_rechecks_state_after_quiet_wait_before_8002() -> None:
    import struct

    from xbloom_barista.protocol import inspector

    for scenario in ("exit_to_home", "cup_removed", "fault"):
        tr = _FakeRealBleTransport(initial_ui_state=1, initial_grind=54)
        recipe = _sample_recipe(grind_size=55)
        compiled, plan = compile_recipe(recipe)
        async with DeviceSession(tr, command_timeout_s=0.3) as session:
            await session.load_recipe(recipe, compiled, plan=plan)
            assert session.state.brew == BrewState.ARMED

            # Force a brief quiet wait and inject a hazardous event mid-sleep
            async def _inject_during_wait(
                _min_gap: float = 1.5,
                _sc: str = scenario,
                _tr: _FakeRealBleTransport = tr,
            ) -> None:
                if _sc == "exit_to_home":
                    _tr._emit(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 1)
                        )
                    )
                elif _sc == "cup_removed":
                    _tr._emit(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_WEIGHT_2, struct.pack("<f", -200.0)
                        )
                    )
                elif _sc == "fault":
                    _tr._emit(inspector.build_inbound_frame(40517, struct.pack("<I", 1)))

            session._wait_quiet_after_handshake = _inject_during_wait  # type: ignore[method-assign]
            with pytest.raises(XBarError):
                await session.execute_armed_recipe()
            assert spec.CMD_EXECUTE not in tr.tx_opcodes


async def test_p1_sleep_ui_state_10_reconnect_and_restore_mode_retry_on_real_ble() -> None:
    import struct

    from xbloom_barista.protocol import inspector

    class _Sleep10AndEnjoyRetryTransport(_FakeRealBleTransport):
        def __init__(self) -> None:
            super().__init__(initial_ui_state=10, mode_hex="91327856")
            self.mode_11511_calls = 0

        async def write(self, data: bytes, *, response: bool = False) -> None:
            pf = inspector.parse_frame(data)
            if pf.opcode == spec.CMD_HANDSHAKE and self.connect_count == 2:
                self.ui_state = 65  # Woke up on reconnect
            if pf.opcode == spec.CMD_MODE_TYPE and pf.payload.hex() == "91327856":
                self.tx_opcodes.append(pf.opcode)
                self.mode_11511_calls += 1
                if self.mode_11511_calls == 1:
                    # First attempt refused on post-brew Enjoy screen; then home 1 arrives
                    payload = bytearray(16)
                    payload[12:15] = (256).to_bytes(3, "big")
                    self._emit(inspector.build_inbound_frame(pf.opcode, bytes(payload)))
                    self.ui_state = 1
                    self._emit(
                        inspector.build_inbound_frame(
                            spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 1)
                        )
                    )
                    return
            await super().write(data, response=response)

    tr = _Sleep10AndEnjoyRetryTransport()
    async with DeviceSession(
        tr, command_timeout_s=0.2, sleep_reconnect_delay_s=0.01, sleep_reconnect_attempts=2
    ) as session:
        assert tr.connect_count == 2
        assert session.state.ui_state == 65
        assert session.state.brew == BrewState.IDLE

        # Switch Auto -> Pro, simulate completed brew, then restore_mode_after_brew retries cleanly
        assert await session.set_mode("pro") is True
        session.state.brew = BrewState.COMPLETED
        res = await session.restore_mode_after_brew("auto")
        assert res["switched"] is True
        assert session.state.mode == "auto"
        assert tr.mode_11511_calls == 2


async def test_p1_lost_8023_31_fallback_40521_executes_and_manual_start_preserves_running() -> None:
    import struct

    from xbloom_barista.protocol import inspector

    class _Drop8023ArmTransport(_FakeRealBleTransport):
        async def write(self, data: bytes, *, response: bool = False) -> None:
            pf = inspector.parse_frame(data)
            if pf.opcode in (spec.CMD_RECIPE_GRIND, spec.CMD_RECIPE_NO_GRIND):
                self.tx_opcodes.append(pf.opcode)
                self.ui_state = spec.ACTIVITY_HELD_CODE
                # ACK 8001, but drop 8023=31 so load_recipe must fall back to 40521 (leaving activity=1/29)
                self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
                return
            if pf.opcode == spec.CMD_EXECUTE:
                self.tx_opcodes.append(pf.opcode)
                self._emit(inspector.build_inbound_frame(pf.opcode, b"\x00\x00\x00\x00"))
                self._emit(inspector.build_inbound_frame(40502, b"\x00\x00\x00\x00"))
                return
            await super().write(data, response=response)

    tr = _Drop8023ArmTransport(initial_ui_state=1, initial_grind=54)
    recipe = _sample_recipe(grind_size=55)
    compiled, plan = compile_recipe(recipe)

    async with DeviceSession(tr, command_timeout_s=0.3) as session:
        await session.load_recipe(recipe, compiled, plan=plan)
        assert session.state.brew == BrewState.ARMED
        # Even if wake code 29 arrives after 40521(ui_state=31), armed evidence stays valid
        tr._emit(inspector.build_inbound_frame(spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 29)))

        async def _no_wait(_gap: float = 1.5) -> None:
            return

        session._wait_quiet_after_handshake = _no_wait  # type: ignore[method-assign]
        exec_out = await session.execute_armed_recipe()
        assert exec_out.confirmed_running is True
        assert spec.CMD_EXECUTE in tr.tx_opcodes

    # Manual start + subsequent low water during quiet wait must NOT send 8017 and MUST set brew_may_be_running=True
    tr2 = _FakeRealBleTransport(initial_ui_state=1, initial_grind=54)
    async with DeviceSession(tr2, command_timeout_s=0.3) as session2:
        await session2.load_recipe(recipe, compiled, plan=plan)

        async def _manual_start_then_low_water(_gap: float = 1.5) -> None:
            tr2._emit(
                inspector.build_inbound_frame(spec.NOTIFY_MACHINE_ACTIVITY, struct.pack("<I", 34))
            )
            tr2._emit(
                inspector.build_inbound_frame(spec.NOTIFY_LACK_OF_WATER, struct.pack("<I", 0))
            )

        session2._wait_quiet_after_handshake = _manual_start_then_low_water  # type: ignore[method-assign]
        with pytest.raises(XBarError) as exc_manual:
            await session2.execute_armed_recipe()
        assert exc_manual.value.details.get("brew_may_be_running") is True
        assert spec.CMD_QUIT_RECIPE not in tr2.tx_opcodes
        assert spec.CMD_EXECUTE not in tr2.tx_opcodes
