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

    assert outcome.brew_state == BrewState.ARMED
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
    with device_mutex(lock):
        with pytest.raises(XBarError) as exc:
            with device_mutex(lock):
                pass
        assert exc.value.code == ErrorCode.E_DEVICE_LOCKED
