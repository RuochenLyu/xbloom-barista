"""Lean, high-signal tests for opt-in brew start (8002), active-watch stop signaling,
UNKNOWN settle, host-restart reconciliation, dedup windows, v6 Brew Result Cards, and 3-step context.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import struct
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from xbloom_barista.cli.main import app
from xbloom_barista.config import AppConfig, load_config
from xbloom_barista.device.session import (
    DeviceSession,
    device_mutex,
    resolve_lock_path,
    resolve_stop_file,
    resolve_stop_result_file,
)
from xbloom_barista.device.state_machine import (
    BrewState,
    DeviceSafetyState,
    LinkState,
    MachineInfoSnapshot,
)
from xbloom_barista.domain import spec
from xbloom_barista.domain.errors import ErrorCode, XBarError
from xbloom_barista.domain.models import (
    Bean,
    BrewExecution,
    BrewRecord,
    GrinderConfig,
    PourStep,
    Recipe,
)
from xbloom_barista.protocol import inspector, xbloom_adapter
from xbloom_barista.services import brew_service, card_service, journal_service
from xbloom_barista.storage.journal import JournalStore
from xbloom_barista.transport.simulator import SimTransport
from xbloom_barista.validation.validator import compile_recipe


def _sample_recipe(
    *, grinder_enabled: bool = True, pour_count: int = 4, method_name: str | None = None
) -> Recipe:
    if pour_count == 6:
        pours = [
            PourStep(
                volume_ml=45,
                temperature=95 - i // 2,
                flow_ml_s=3.0,
                pattern="center" if i in (0, 5) else ("spiral" if i % 2 else "circular"),
                pause_s=30 if i == 0 else (0 if i == 5 else 15),
            )
            for i in range(6)
        ]
        ratio = 18.0
    elif pour_count == 5:
        pours = [
            PourStep(volume_ml=45, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=50, temperature=93, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=55, temperature=92, flow_ml_s=3.0, pattern="circular", pause_s=15),
            PourStep(volume_ml=50, temperature=91, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=40, temperature=90, flow_ml_s=3.0, pattern="center", pause_s=0),
        ]
        ratio = 16.0
    else:
        pours = [
            PourStep(volume_ml=45, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=35),
            PourStep(volume_ml=65, temperature=92, flow_ml_s=3.1, pattern="spiral", pause_s=15),
            PourStep(volume_ml=70, temperature=91, flow_ml_s=3.0, pattern="circular", pause_s=15),
            PourStep(volume_ml=60, temperature=89, flow_ml_s=3.0, pattern="center", pause_s=0),
        ]
        ratio = 16.0
    return Recipe(
        id=f"v2-test-{'g' if grinder_enabled else 'nog'}-{pour_count}p",
        name="翡翠庄园绿标钻石山",
        method_name=method_name,
        dripper="omni",
        dose_g=15,
        ratio=ratio,
        grinder=GrinderConfig(
            enabled=grinder_enabled,
            size=55 if grinder_enabled else None,
            rpm=100 if grinder_enabled else None,
        ),
        pours=pours,
    )


def _make_record(
    recipe: Recipe,
    *,
    brew_id: str = "brew_TEST01",
    created_at: datetime | None = None,
    bean_id: str | None = "bean_TEST01",
    days_off_roast: int | None = 20,
    status: str = "completed",
    transport: str = "ble",
    simulated: bool = False,
    worker_pid: int | None = None,
    watch_end_reason: str | None = "brew_completed",
    reported_water_ml: float | None = None,
    total_time_s: int | None = None,
    card_copy: str | None = "预计入口清亮柑橘与红茶香，回甘柔和。",
) -> BrewRecord:
    return BrewRecord(
        id=brew_id,
        created_at=created_at or datetime(2026, 12, 23, 8, 30, tzinfo=UTC),
        bean_id=bean_id,
        days_off_roast=days_off_roast,
        recipe_id=recipe.id,
        recipe_hash=f"sha256:{brew_id}",
        recipe_snapshot=recipe.model_dump(mode="json"),
        compiled_summary={"wire_total_ml": recipe.total_pour_water_ml},
        execution=BrewExecution(
            transport=transport,  # type: ignore[arg-type]
            simulated=simulated,
            status=status,  # type: ignore[arg-type]
            firmware_version="V12.0D.500",
            device_serial="J15SECRET9999",
            planned_water_ml=recipe.total_pour_water_ml,
            reported_water_ml=(
                float(recipe.total_pour_water_ml)
                if reported_water_ml is None
                else reported_water_ml
            ),
            total_time_s=total_time_s,
            start_command_sent=True,
            start_mode="remote",
            worker_pid=worker_pid,
            watch_end_reason=watch_end_reason,
        ),
        card_copy=card_copy,
    )


def test_execute_frame_vector_and_firewall_boundaries() -> None:
    frame = xbloom_adapter.build_execute_frame()
    assert frame.hex() == "580101421f0c000000017fcf"
    parsed = inspector.parse_frame(frame)
    assert parsed.opcode == spec.CMD_EXECUTE and parsed.crc_valid

    for op in ("load", "preset_sync"):
        with pytest.raises(XBarError) as exc:
            inspector.assert_safe_frames(
                [frame], allowed_opcodes=frozenset({spec.CMD_EXECUTE}), operation=op
            )
        assert exc.value.code == ErrorCode.E_SAFETY_FORBIDDEN_OPCODE

    inspector.assert_safe_frames(
        [frame], allowed_opcodes=spec.ALLOWED_START_OPCODES, operation="brew_start"
    )
    for bad_op in spec.PERMANENTLY_FORBIDDEN_OPCODES:
        hdr = b"\x58\x01\x01" + bad_op.to_bytes(2, "little") + (12).to_bytes(4, "little") + b"\x01"
        bad_frame = hdr + inspector.crc16_kermit(hdr).to_bytes(2, "little")
        with pytest.raises(XBarError) as exc:
            inspector.assert_safe_frames(
                [bad_frame], allowed_opcodes=frozenset({bad_op}), operation="brew_start"
            )
        assert exc.value.code == ErrorCode.E_SAFETY_FORBIDDEN_OPCODE


async def test_execute_prechecks_cup_removal_low_water_pre_stop_and_silent_ack(
    tmp_path: Path,
) -> None:
    recipe = _sample_recipe()
    compiled, plan = compile_recipe(recipe)

    # 1. Idle rejected; cup removed (-106g) blocks 8002 + unloads 8017
    sim = SimTransport(initial_grind=40)
    async with DeviceSession(sim, command_timeout_s=0.5) as sess:
        with pytest.raises(XBarError, match="ARMED"):
            await sess.execute_armed_recipe()
        await sess.load_recipe(recipe, compiled, plan=plan)
        sess.state.last_scale_g = -106.0
        with pytest.raises(XBarError) as exc_cup:
            await sess.execute_armed_recipe()
        assert exc_cup.value.code == ErrorCode.E_SAFETY_POLICY
        assert exc_cup.value.details["unload_acked"] is True
        assert sim.state.start_opcode_received is False and sim.state.unloaded_via_8017

    # 2. Low water before 8002 raises E_DEVICE_LOW_WATER + unloads 8017
    sim_lw = SimTransport(initial_grind=40)
    async with DeviceSession(sim_lw, command_timeout_s=0.5) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        sess.state.water_enough = False
        with pytest.raises(XBarError) as exc_lw:
            await sess.execute_armed_recipe()
        assert exc_lw.value.code == ErrorCode.E_DEVICE_LOW_WATER
        assert sim_lw.state.start_opcode_received is False and sim_lw.state.unloaded_via_8017

    # 3. Pre-8002 stop_file aborts cleanly via 8017 and writes result handshake
    lock_path = resolve_lock_path(tmp_path, "sim", None)
    stop_file = resolve_stop_file(lock_path)
    stop_file.write_text(json.dumps({"request_id": "pre_stop_1"}), encoding="utf-8")
    sim_stop = SimTransport(initial_grind=40)
    async with DeviceSession(sim_stop, command_timeout_s=0.5) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        with pytest.raises(XBarError) as exc_stop:
            await sess.execute_armed_recipe(stop_file=stop_file)
        assert exc_stop.value.details["stop_requested"] is True
        assert sim_stop.state.start_opcode_received is False and sim_stop.state.unloaded_via_8017
    stop_res = json.loads(resolve_stop_result_file(lock_path).read_text(encoding="utf-8"))
    assert (
        stop_res["request_id"] == "pre_stop_1" and stop_res["opcode_sent"] == spec.CMD_QUIT_RECIPE
    )

    # 4. Auto-tare 0.0g allowed; silent ACK without 40502/activity sets confirmed_running=False
    class _SilentAckSim(SimTransport):
        async def _emit_simulated_brew_run(self) -> None:
            return

    sim_tare = SimTransport(initial_grind=40)
    async with DeviceSession(sim_tare, command_timeout_s=0.5) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        sess.state.last_scale_g = 0.0
        outcome = await sess.execute_armed_recipe()
        assert outcome.opcode_sent == spec.CMD_EXECUTE and outcome.confirmed_running

    sim_silent = _SilentAckSim(initial_grind=40)
    async with DeviceSession(sim_silent, command_timeout_s=0.5) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        outcome = await sess.execute_armed_recipe()
        assert outcome.acknowledged and not outcome.confirmed_running


async def test_active_watch_stop_signaling_failure_safety_and_silence_timeout(
    tmp_path: Path,
) -> None:
    cfg = AppConfig(home_dir=tmp_path / "stop_home", allow_remote_start=True)
    lock_path = resolve_lock_path(cfg.home_dir, "sim", None)
    stop_file = resolve_stop_file(lock_path)
    recipe = _sample_recipe()
    compiled, plan = compile_recipe(recipe)

    # 1. Failed 40519 inside watch MUST raise (never fake cancelled=True); retry succeeds
    sim = SimTransport(initial_grind=40, scenario="stall-on-start")
    async with DeviceSession(sim, command_timeout_s=0.3) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        await sess.execute_armed_recipe()

        fail_once = {"fail": True}
        orig_cancel = sess.cancel_brew

        async def _flaky_cancel() -> int:
            if fail_once["fail"]:
                fail_once["fail"] = False
                raise XBarError(ErrorCode.E_COMMAND_TIMEOUT, "simulated 40519 failure")
            return await orig_cancel()

        sess.cancel_brew = _flaky_cancel  # type: ignore[method-assign]
        with device_mutex(lock_path):
            watch_task = asyncio.create_task(sess.watch_events(duration_s=3.0, stop_file=stop_file))
            await asyncio.sleep(0.05)
            with pytest.raises(XBarError) as exc_fail:
                await brew_service.stop_active_brew(cfg, cli_transport="sim", signal_timeout_s=1.0)
            assert exc_fail.value.details.get("cancelled") is False and not watch_task.done()

            _, _, ok_res = await brew_service.stop_active_brew(
                cfg, cli_transport="sim", signal_timeout_s=1.0
            )
            assert ok_res["cancelled"] is True and ok_res["acknowledged"] is True
            summary = await watch_task
            assert (
                summary.end_reason == "stop_requested"
                and spec.CMD_BREW_STOP in sim.state.received_opcodes
            )

    # 2. Silence timeout marks link_lost; unresponsive lock holder fails stop loudly
    sim_sil = SimTransport(initial_grind=40, scenario="stall-on-start")
    async with DeviceSession(sim_sil, command_timeout_s=0.5) as sess:
        await sess.load_recipe(recipe, compiled, plan=plan)
        await sess.execute_armed_recipe()
        sil_sum = await sess.watch_events(duration_s=1.5, silence_timeout_s=0.15)
    assert sil_sum.end_reason == "link_lost" and sil_sum.final_brew_state == BrewState.UNKNOWN

    with device_mutex(lock_path), pytest.raises(XBarError) as exc_to:
        await brew_service.stop_active_brew(cfg, cli_transport="sim", signal_timeout_s=0.3)
    assert exc_to.value.details.get("cancelled") is False


async def test_background_worker_telemetry_privacy_and_v1_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "bg_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))

    cfg = AppConfig(home_dir=home_dir, allow_remote_start=True)
    recipe = _sample_recipe()
    _, simulated, started = await brew_service.start_brew_on_device(
        cfg,
        recipe.model_dump(mode="json"),
        cli_transport="sim",
        background=True,
        card_copy="预计入口清亮柑橘与红茶香。",
        export_png=False,
    )
    assert simulated and started["start_command_sent"] and started["background_watching"]

    res = await brew_service.get_brew_result(cfg, started["brew_id"], wait_s=5.0, export_png=False)
    assert res["in_progress"] is False and res["status"] == "completed" and res["card_generated"]
    assert Path(res["card_svg_path"]).is_file()

    store = JournalStore(cfg)
    events = store.read_telemetry(started["brew_id"])
    assert len(events) >= 3 and all(isinstance(ev.get("t_ms"), (int, float)) for ev in events)
    assert all("serial" not in ev for ev in events)

    # Legacy schema_version=1 BrewRecord YAML still loads cleanly
    legacy_path = cfg.brews_dir / "2026" / "12" / "brew_LEGACY0001.yaml"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "id": "brew_LEGACY0001",
                "created_at": datetime.now(UTC).isoformat(),
                "bean_id": None,
                "days_off_roast": None,
                "recipe_id": recipe.id,
                "recipe_hash": "sha256:legacy",
                "recipe_snapshot": recipe.model_dump(mode="json"),
                "compiled_summary": {"wire_total_ml": 240},
                "execution": {
                    "transport": "ble",
                    "simulated": False,
                    "status": "completed",
                    "planned_water_ml": 240,
                    "reported_water_ml": 238.0,
                    "start_command_sent": False,
                },
                "tasting": None,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    loaded = store.get_brew("brew_LEGACY0001")
    assert loaded.schema_version == 1 and loaded.execution.start_mode == "manual"


async def test_unknown_state_settle_and_diagnostic_safety_boundary() -> None:
    recipe = _sample_recipe()
    compiled, plan = compile_recipe(recipe)

    class _TransitionalUnknownSim(SimTransport):
        def __init__(self, *, settle_on_handshake: int | None) -> None:
            super().__init__(initial_grind=40)
            self._settle_on_handshake = settle_on_handshake

        def _build_machine_info_frame(self) -> bytes:
            parsed = inspector.parse_frame(super()._build_machine_info_frame())
            buf = bytearray(parsed.payload)
            buf[42] = (
                99
                if (
                    self._settle_on_handshake is None
                    or self.state.handshake_count < self._settle_on_handshake
                )
                else 1
            )
            return inspector.build_inbound_frame(spec.NOTIFY_MACHINE_INFO, bytes(buf))

    # 1. Transitional UNKNOWN settling on 2nd 8100 succeeds
    sim_ok = _TransitionalUnknownSim(settle_on_handshake=2)
    async with DeviceSession(sim_ok, command_timeout_s=0.5) as sess:
        assert sess.state.brew == BrewState.UNKNOWN and sess.state.ui_state == 99
        outcome = await sess.load_recipe(recipe, compiled, plan=plan)
        assert outcome.state.brew == BrewState.ARMED and sim_ok.state.handshake_count >= 2

    # 2. Persistent UNKNOWN refuses with retryable=True, real ui_state, and ZERO write opcodes
    sim_stuck = _TransitionalUnknownSim(settle_on_handshake=None)
    async with DeviceSession(sim_stuck, command_timeout_s=0.5) as sess:
        with pytest.raises(XBarError) as exc_stuck:
            await sess.load_recipe(recipe, compiled, plan=plan)
        assert exc_stuck.value.code == ErrorCode.E_SAFETY_POLICY and exc_stuck.value.retryable
        assert "ui_state=99" in exc_stuck.value.message
        assert "no verified MachineInfo" not in exc_stuck.value.message
    write_ops = {
        spec.CMD_BYPASS_DOSE,
        spec.CMD_SET_CUP,
        spec.CMD_RECIPE_GRIND,
        spec.CMD_RECIPE_NO_GRIND,
        spec.CMD_EXECUTE,
    }
    assert not (set(sim_stuck.state.received_opcodes) & write_ops)

    # 3. Missing 40521 vs ui_state=36 brew-finished hint
    with pytest.raises(XBarError, match=r"no verified MachineInfo \(40521\)"):
        DeviceSafetyState(link=LinkState.READY).assert_can_load()

    st36 = DeviceSafetyState(link=LinkState.READY)
    st36.apply_machine_info(
        MachineInfoSnapshot(
            seq=1,
            received_at_monotonic=0.0,
            serial="J15TEST",
            firmware_version="V12.0D.500",
            mode="auto",
            water_enough=False,
            water_source="tank",
            ui_state=36,
        )
    )
    # Both assert_can_switch_mode() and assert_can_load() surface ui_state=36 + low_water together
    # in one call, and NEVER mislabel the finish screen as BREWING / brew cancel.
    with pytest.raises(XBarError) as exc_sw36:
        st36.assert_can_switch_mode()
    assert exc_sw36.value.code == ErrorCode.E_DEVICE_BUSY
    assert exc_sw36.value.details["blockers"] == ["brew_done_screen", "low_water"]
    assert "BREWING" not in exc_sw36.value.message and "brew cancel" not in (
        exc_sw36.value.hint or ""
    )

    with pytest.raises(XBarError) as exc_36:
        st36.assert_can_load()
    assert exc_36.value.code == ErrorCode.E_DEVICE_BUSY
    assert exc_36.value.details["blockers"] == ["brew_done_screen", "low_water"]
    assert (
        "ui_state=36" in (exc_36.value.hint or "") and "water" in (exc_36.value.hint or "").lower()
    )


async def test_host_restart_reconciliation_dedup_windows_and_confirm_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = AppConfig(home_dir=tmp_path / "restart_home", allow_remote_start=True)
    store = JournalStore(cfg)
    recipe_a = _sample_recipe(method_name="四段阶梯降温")
    recipe_b = _sample_recipe(pour_count=5, method_name="五段均衡冲煮")
    now = datetime.now(UTC)
    monkeypatch.setattr(brew_service, "_system_boot_time_utc", lambda: now - timedelta(seconds=30))

    # 1. Pre-boot brew with PID reuse MUST reconcile to unknown + host_restarted + worker_pid=None
    rec_recent = _make_record(
        recipe_a,
        brew_id="brew_RESTART01",
        created_at=now - timedelta(seconds=60),
        bean_id="bean_A",
        status="brewing",
        transport="sim",
        simulated=True,
        worker_pid=os.getpid(),  # alive PID reused after reboot
        watch_end_reason=None,
        reported_water_ml=0.0,
    )
    store.save_brew(rec_recent)
    reconciled = brew_service.reconcile_stale_brew_record(cfg, store, rec_recent)
    assert reconciled.execution.status == "unknown"
    assert reconciled.execution.watch_end_reason == "host_restarted"
    assert reconciled.execution.worker_pid is None

    # 2. Within window, starting a DIFFERENT bean is blocked truthfully without --again shortcut
    bean_b = {
        "name": "柠檬树庄园 黄帕卡马拉",
        "origin": "尼加拉瓜",
        "process": "蜜处理",
        "roast_level": "light",
    }
    _, _, blocked = await brew_service.start_brew_on_device(
        cfg,
        recipe_b.model_dump(mode="json"),
        raw_bean=bean_b,
        cli_transport="sim",
        export_png=False,
    )
    assert blocked["deduplicated"] and not blocked["brew_started"]
    assert blocked["dedup_reason"] == "uncertain_brew"
    assert "--confirm-finished" in blocked["next_step"] and "--again" not in blocked["next_step"]

    # 3. --confirm-finished closes record, preserves host_restarted, records audit flag, unblocks Cup #2
    confirmed = await brew_service.get_brew_result(
        cfg, "brew_RESTART01", confirm_finished=True, export_png=False
    )
    assert confirmed["status"] == "completed" and confirmed["user_confirmed_finished"] is True
    assert confirmed["watch_end_reason"] == "host_restarted" and not confirmed["share_recommended"]

    _, _, cup2 = await brew_service.start_brew_on_device(
        cfg,
        recipe_b.model_dump(mode="json"),
        raw_bean=bean_b,
        cli_transport="sim",
        export_png=False,
    )
    assert cup2["brew_started"] and not cup2["deduplicated"]
    assert cup2["estimated_total_s"] == recipe_b.estimated_brew_time_s

    # 4. Past-window unknown brew does NOT block a different bean AND does NOT mask recent completed same-bean dedup
    store.save_brew(
        _make_record(
            recipe_a,
            brew_id="brew_OLDUNK01",
            created_at=now - timedelta(seconds=600),
            bean_id="bean_OLD",
            status="unknown",
            transport="sim",
            simulated=True,
            watch_end_reason="host_restarted",
        )
    )
    bean_c = {"name": "古吉罕贝拉 Buku Abel", "origin": "埃塞俄比亚", "process": "日晒"}
    _, _, cup3 = await brew_service.start_brew_on_device(
        cfg,
        recipe_a.model_dump(mode="json"),
        raw_bean=bean_c,
        cli_transport="sim",
        export_png=False,
    )
    assert cup3["brew_started"] and not cup3["deduplicated"]

    _, _, cup3_dup = await brew_service.start_brew_on_device(
        cfg,
        recipe_a.model_dump(mode="json"),
        raw_bean=bean_c,
        cli_transport="sim",
        export_png=False,
    )
    assert cup3_dup["deduplicated"] and cup3_dup["dedup_reason"] == "recent_same_brew"

    # 5. 3-day-old unknown brew must NOT be mislabeled host_restarted on today's reboot
    rec_3d = _make_record(
        recipe_a,
        brew_id="brew_OLD3D01",
        created_at=now - timedelta(days=3),
        status="unknown",
        transport="sim",
        simulated=True,
        watch_end_reason=None,
    )
    store.save_brew(rec_3d)
    assert (
        brew_service.reconcile_stale_brew_record(cfg, store, rec_3d).execution.watch_end_reason
        is None
    )

    # 6. Concise in-progress result omits bulky summary & warns if --confirm-finished is ignored
    rec_live = _make_record(
        recipe_b,
        brew_id="brew_LIVE01",
        created_at=now - timedelta(seconds=10),
        status="brewing",
        worker_pid=os.getpid(),
        watch_end_reason=None,
        reported_water_ml=95.0,
    )
    store.save_brew(rec_live)
    live = await brew_service.get_brew_result(cfg, "brew_LIVE01", wait_s=0.0, confirm_finished=True)
    assert live["in_progress"] and "summary" not in live and live["reported_water_ml"] == 95.0
    assert any(w.get("code") == "W_CONFIRM_FINISHED_IGNORED_ACTIVE" for w in live["warnings"])

    # 7. Uncertain 8002 timeout persists dedup guard against blind retry
    async def _raise_timeout(self: Any, *, stop_file: Any = None) -> Any:
        raise XBarError(
            ErrorCode.E_COMMAND_TIMEOUT, "uncertain 8002", details={"brew_may_be_running": True}
        )

    monkeypatch.setattr(DeviceSession, "execute_armed_recipe", _raise_timeout)
    bean_d = {"name": "耶加沃卡", "origin": "埃塞俄比亚", "process": "水洗"}
    with pytest.raises(XBarError, match="uncertain 8002"):
        await brew_service.start_brew_on_device(
            cfg,
            recipe_a.model_dump(mode="json"),
            raw_bean=bean_d,
            cli_transport="sim",
            export_png=False,
        )
    _, _, blocked_retry = await brew_service.start_brew_on_device(
        cfg,
        recipe_a.model_dump(mode="json"),
        raw_bean=bean_d,
        cli_transport="sim",
        export_png=False,
    )
    assert blocked_retry["deduplicated"] and not blocked_retry["start_command_sent"]


def test_brew_result_card_v6_duration_states_typography_privacy_and_en(tmp_path: Path) -> None:
    bean = Bean(
        id="bean_PACA",
        name="柠檬树庄园 黄帕卡马拉",
        origin="尼加拉瓜",
        process="蜜处理",
        roast_level="light",
        tasting_notes=["橘子", "杏子", "红糖"],
    )
    recipe = _sample_recipe(grinder_enabled=True, pour_count=5, method_name="五段均衡冲煮")
    telem = [
        {"cmd": 40506, "t_ms": 10000.0},
        {"cmd": 40507, "t_ms": 44600.0},
        {"cmd": 40510, "t_ms": 50000.0},
        {"cmd": 40523, "water_ml": 0.0, "t_ms": 50000.0},
        {"cmd": 40523, "water_ml": 45.0, "t_ms": 65000.0},
        {"cmd": 40510, "t_ms": 114200.0},
        {"cmd": 40523, "water_ml": 95.0, "t_ms": 131000.0},
        {"cmd": 40510, "t_ms": 145200.0},
        {"cmd": 40523, "water_ml": 150.0, "t_ms": 163000.0},
        {"cmd": 40510, "t_ms": 173200.0},
        {"cmd": 40523, "water_ml": 200.0, "t_ms": 190000.0},
        {"cmd": 40510, "t_ms": 201200.0},
        {"cmd": 40523, "water_ml": 240.0, "t_ms": 218000.0},
        {"cmd": 40511, "t_ms": 218000.0},
        {"cmd": 40512, "t_ms": 240600.0},
        {"cmd": 40523, "water_ml": 240.0, "t_ms": 243100.0},  # +2.5s settle tail excluded
    ]

    def _assert_v6(svg: str) -> None:
        assert set(re.findall(r'font-size="(\d+)"', svg)) <= {"72", "36", "28"}
        assert 'text-anchor="middle"' not in svg and 'text-anchor="end"' not in svg
        assert "<tspan" not in svg and "J15SECRET9999" not in svg and "V12.0D.500" not in svg

    # 1. Completed real brew: exact 40512 duration (190.6s = 3分11秒), single-PNG default (no duplicate SVG)
    long_copy = "预计入口是饱满的热带果汁与李子果甜，中段浮现乌龙茶香，尾韵带柔和红糖甜感。"
    rec_done = _make_record(recipe, bean_id=bean.id, total_time_s=232, card_copy=long_copy)
    svg_done, png_done = tmp_path / "done.svg", tmp_path / "done.png"
    out_done = card_service.generate_brew_card(
        rec_done,
        svg_path=svg_done,
        png_path=png_done,
        bean=bean,
        telemetry_events=telem,
        export_png=(sys.platform == "darwin"),
    )
    assert out_done["card_generated"] and out_done["share_recommended"]
    assert out_done["summary"].actual_duration_s == pytest.approx(190.6, abs=0.1)
    assert recipe.estimated_brew_time_s > recipe.estimated_pour_time_s
    if sys.platform == "darwin":
        assert struct.unpack(">II", Path(out_done["png_path"]).read_bytes()[16:24]) == (1080, 1080)
        assert out_done["svg_path"] is None and not svg_done.exists()
    # Direct SVG & inline embed HTML assertions
    done_svg = card_service.render_brew_card_svg(
        out_done["summary"], created_at=rec_done.created_at, lang="zh"
    )
    _assert_v6(done_svg)
    assert "3 分 11 秒" in done_svg and "五段均衡冲煮" in done_svg and "…" not in done_svg
    assert 'y="882.0"' in done_svg and 'y="1024.0"' in done_svg

    embed_html = card_service.render_brew_card_embed_html(
        out_done["summary"], created_at=rec_done.created_at, lang="zh"
    )
    assert (
        "<!DOCTYPE html>" in embed_html and "<svg " in embed_html and "五段均衡冲煮" in embed_html
    )
    assert not re.search(r'(?:src|href)\s*=\s*["\']https?://', embed_html)

    # Saved summary preserves curve & duration even after raw telemetry JSONL is pruned
    rec_done.summary = out_done["summary"]
    rebuilt = card_service.build_brew_summary(rec_done, bean=bean, telemetry_events=[], lang="zh")
    assert rebuilt.curve_complete is True
    assert rebuilt.actual_duration_s == pytest.approx(190.6, abs=0.1)
    assert len(rebuilt.curve_points) == len(out_done["summary"].curve_points)

    # 2. Partial host-restarted (zero pours vs mid-pour) preserves card_copy & sets share_recommended=False
    rec_part = _make_record(
        recipe,
        bean_id=bean.id,
        status="unknown",
        total_time_s=20,
        watch_end_reason="host_restarted",
        card_copy="预计入口清亮，带有成熟黄桃与柑橘微酸。",
    )
    out_p0 = card_service.generate_brew_card(
        rec_part,
        svg_path=tmp_path / "p0.svg",
        bean=bean,
        telemetry_events=[*telem[:2], {"cmd": 40523, "water_ml": 0.0, "t_ms": 15000.0}],
        export_png=False,
    )
    assert out_p0["card_generated"] and not out_p0["share_recommended"]
    assert out_p0["summary"].actual_duration_s is None
    p0_svg = (tmp_path / "p0.svg").read_text(encoding="utf-8")
    _assert_v6(p0_svg)
    assert (
        "电脑重启，注水过程未记录" in p0_svg and "预计入口清亮" in p0_svg and "计划水量" in p0_svg
    )

    card_service.generate_brew_card(
        rec_part,
        svg_path=tmp_path / "pmid.svg",
        bean=bean,
        telemetry_events=telem[:6],
        export_png=False,
    )
    assert "电脑重启，后半段未记录" in (tmp_path / "pmid.svg").read_text(encoding="utf-8")

    # 3. Simulated, hot-water-only, aborted, 6-pour XML escape, and English rendering
    card_service.generate_brew_card(
        _make_record(recipe, simulated=True, transport="sim"),
        svg_path=tmp_path / "sim.svg",
        bean=bean,
        telemetry_events=telem,
        export_png=False,
    )
    sim_svg = (tmp_path / "sim.svg").read_text(encoding="utf-8")
    _assert_v6(sim_svg)
    assert "模拟演示，不是真实冲煮。" in sim_svg
    bg_m = re.search(r'<rect width="1080" height="592" fill="(#[0-9A-F]{6})"/>', sim_svg)
    assert bg_m and card_service.contrast_ratio(card_service.SOFT, bg_m.group(1)) >= 5.2

    out_water = card_service.generate_brew_card(
        _make_record(_sample_recipe(grinder_enabled=False)),
        svg_path=tmp_path / "water.svg",
        bean=bean,
        telemetry_events=telem,
        export_png=False,
    )
    assert "热水试运行，没有放咖啡粉。" in (tmp_path / "water.svg").read_text(encoding="utf-8")
    assert "—粉" in out_water["text_card"]

    out_abort = card_service.generate_brew_card(
        _make_record(recipe, status="aborted"),
        svg_path=tmp_path / "aborted.svg",
        bean=bean,
        telemetry_events=telem[:3],
        export_png=False,
    )
    assert not out_abort["card_generated"] and not (tmp_path / "aborted.svg").exists()

    card_service.generate_brew_card(
        _make_record(_sample_recipe(pour_count=6)),
        svg_path=tmp_path / "six.svg",
        bean=Bean(id="bean_X", name="A&B <Geisha> Aricha", origin="Ethiopia", process="Natural"),
        telemetry_events=telem,
        export_png=False,
        lang="en",
    )
    six_svg = (tmp_path / "six.svg").read_text(encoding="utf-8")
    _assert_v6(six_svg)
    assert (
        "A&amp;B &lt;Geisha&gt;" in six_svg and ">Ethiopia<" in six_svg and ">Natural<" in six_svg
    )
    assert six_svg.count(">45 mL<") == 2

    # Verbatim bean origin/process pass-through, zero fabricated fallback copy, roast-only HSL,
    # and no-bloom recipe labels pour 1 as '第一段' / 'Pour 1' (never '闷蒸' / 'Bloom')
    nobloom_recipe = _sample_recipe(pour_count=3)
    nobloom_recipe.pours[0].pause_s = 0
    out_nobloom_zh = card_service.generate_brew_card(
        _make_record(nobloom_recipe, card_copy=None),
        svg_path=tmp_path / "nobloom_zh.svg",
        bean=Bean(id="bean_NB", name="自定义微批次", origin="埃塞俄比亚", process="鲜花拼配处理"),
        telemetry_events=telem,
        export_png=False,
        lang="zh",
    )
    assert out_nobloom_zh["summary"].card_copy is None
    assert out_nobloom_zh["summary"].stages[0].label == "第一段"
    nb_zh_svg = (tmp_path / "nobloom_zh.svg").read_text(encoding="utf-8")
    assert ">鲜花拼配处理<" in nb_zh_svg

    out_nobloom_en = card_service.generate_brew_card(
        _make_record(nobloom_recipe),
        svg_path=tmp_path / "nobloom_en.svg",
        bean=Bean(id="bean_NB", name="Custom Lot", origin="埃塞俄比亚", process="鲜花拼配处理"),
        telemetry_events=telem,
        export_png=False,
        lang="en",
    )
    assert out_nobloom_en["summary"].stages[0].label == "Pour 1"
    nb_en_svg = (tmp_path / "nobloom_en.svg").read_text(encoding="utf-8")
    assert ">埃塞俄比亚<" in nb_en_svg and ">鲜花拼配处理<" in nb_en_svg
    assert card_service.compute_coffee_hsl(
        roast_level="light", process="Washed", tasting_notes=["jasmine"]
    ) == card_service.compute_coffee_hsl(
        roast_level="light", process="Anaerobic Berry", tasting_notes=["strawberry"]
    )

    # 4. Widow avoidance & clause-boundary trim
    assert card_service._wrap_prose(long_copy, 36, 612.0, max_lines=3) == [
        "预计入口是饱满的热带果汁与李子果甜，",
        "中段浮现乌龙茶香，",
        "尾韵带柔和红糖甜感。",
    ]
    trimmed = card_service._wrap_prose(
        "预计入口清亮多汁，带有柑橘和杏子果香，中段甜润扎实，尾韵绵长，冷却后还有蜂蜜回甘。",
        36,
        612.0,
        max_lines=2,
    )
    assert len(trimmed) == 2 and trimmed[-1].endswith("。") and not trimmed[-1].endswith("…")


def test_context_menu_bean_dedup_aliases_fork_and_card_copy_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "ctx_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    cfg = AppConfig(home_dir=home_dir, allow_remote_start=True)

    # 1. Bean dedup + alias priority (canonical beats alias) + no Chinese alias hardcoding
    norm, warns = journal_service.normalize_bean_input(
        {
            "name": "测试豆",
            "country": "旧国",
            "origin": "玻利维亚",
            "variety": "卡杜拉",
            "flavor_notes": "橘子/杏子/红糖",
            "生产日期": "2026-12-01",
            "extra_ignored": "ok",
        }
    )
    assert norm["origin"] == "玻利维亚" and norm["varietal"] == "卡杜拉"
    assert norm["tasting_notes"] == ["橘子", "杏子", "红糖"]
    assert "roast_date" not in norm
    warn_codes = {w["code"] for w in warns}
    assert {"W_BEAN_ALIAS_CONFLICT", "W_BEAN_UNKNOWN_FIELDS_IGNORED"} <= warn_codes

    b1 = journal_service.add_bean(
        cfg,
        {
            "name": "波奎特绿标微批次",
            "origin": "巴拿马",
            "process": "水洗",
            "roast_date": "2026-12-02",
        },
    )
    b2 = journal_service.add_bean(cfg, {"name": "波奎特绿标微批次", "origin": "巴拿马"})
    assert b1.id == b2.id

    proc_warns: list[dict[str, Any]] = []
    b3 = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标微批次", "origin": "巴拿马", "process": "日晒"},
        warnings_out=proc_warns,
    )
    assert b3.id == b1.id
    assert any(w["code"] == "W_BEAN_PROCESS_DIFFERS" for w in proc_warns)

    b_fork = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标微批次", "origin": "巴拿马", "process": "日晒", "fork": True},
    )
    assert b_fork.id != b1.id

    # 2. CLI `xbar context` defaults to unbiased menu (<= 10 KiB), and `brew start --request` warns W_CARD_COPY_LONG
    runner = CliRunner()
    bean_yaml = (
        "name: 柠檬树庄园 黄帕卡马拉\norigin: 尼加拉瓜\nvariety: 黄帕卡马拉\n"
        "process: 蜜处理\nroast_level: light\nflavor_notes: 橘子/杏子/红糖\nextra_note: ignored\n"
    )
    r_compact = runner.invoke(app, ["context", "--bean-file", "-", "--json"], input=bean_yaml)
    assert r_compact.exit_code == 0, r_compact.stdout
    assert len(r_compact.stdout.encode("utf-8")) <= 10_240
    env_c = json.loads(r_compact.stdout)
    assert env_c["data"]["menu"]["count"] >= 40 and "plan" not in env_c["data"]
    assert any(w.get("code") == "W_BEAN_UNKNOWN_FIELDS_IGNORED" for w in env_c["warnings"])

    req_yaml = (
        f"bean: {env_c['data']['bean']['id']}\n"
        "base: recipe-ethiopia-yirgacheffe-floral\n"
        "why: 验证超长文案提醒\n"
    )
    r_start = runner.invoke(
        app,
        [
            "brew",
            "start",
            "--request",
            "-",
            "--transport",
            "sim",
            "--no-png",
            "--card-copy",
            "入口预计是清晰干净的橘子、杏子果香与明亮果酸，尾韵带柔和红糖甜感，整体清甜利落。",
            "--json",
        ],
        input=req_yaml,
    )
    assert r_start.exit_code == 0, r_start.stdout
    env_s = json.loads(r_start.stdout)
    assert env_s["data"]["brew_started"] and isinstance(env_s["data"]["estimated_total_s"], int)
    assert any(w.get("code") == "W_CARD_COPY_LONG" for w in env_s["warnings"])


async def test_auto_switch_pro_and_post_brew_mode_restore_and_single_shot_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "mode_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    # 1. Config-driven auto_switch_pro=true + post_brew_mode="auto" switches Auto -> Pro -> brew -> Auto
    (home_dir / "config.toml").write_text(
        'allow_remote_start = true\nauto_switch_pro = true\npost_brew_mode = "auto"\n',
        encoding="utf-8",
    )
    cfg = load_config(home_dir)
    assert cfg.auto_switch_pro is True and cfg.post_brew_mode == "auto"

    sample_raw = yaml.safe_load(
        (
            Path(__file__).resolve().parents[1] / "examples/recipes/ethiopia-washed-v1.yaml"
        ).read_text(encoding="utf-8")
    )
    _, _, res = await brew_service.start_brew_on_device(
        cfg,
        sample_raw,
        cli_transport="sim",
        scenario="auto-mode",
        background=False,
        export_png=False,
    )
    assert res["state"] == "COMPLETED"
    assert res["initial_mode"] == "auto"
    assert res["final_mode"] == "auto"
    assert res["post_brew_mode_switched"] is True
    assert res["card_generated"] is True

    # 2. Non-fatal warning when post-brew mode restore fails (completed brew & card remain intact)
    async def _boom_restore(self, target_mode):
        raise XBarError(ErrorCode.E_DEVICE_REFUSED, "Simulated enjoy screen refusal")

    monkeypatch.setattr(
        "xbloom_barista.device.session.DeviceSession.restore_mode_after_brew", _boom_restore
    )
    _, _, res_warn = await brew_service.start_brew_on_device(
        cfg,
        sample_raw,
        cli_transport="sim",
        scenario="auto-mode",
        background=False,
        force_again=True,
        export_png=False,
    )
    assert res_warn["state"] == "COMPLETED"
    assert res_warn["card_generated"] is True
    assert res_warn["post_brew_mode_switched"] is False
    assert any(w["code"] == "W_POST_BREW_MODE_SWITCH_FAILED" for w in res_warn["warnings"])

    # brew result surfaces the recorded post-brew mode warning on BOTH card and --no-card paths
    res_q = await brew_service.get_brew_result(cfg, res_warn["brew_id"], export_png=False)
    assert any(w["code"] == "W_POST_BREW_MODE_SWITCH_FAILED" for w in res_q["warnings"])
    res_q_nocard = await brew_service.get_brew_result(
        cfg, res_warn["brew_id"], render_card=False, export_png=False
    )
    assert res_q_nocard["initial_mode"] == "auto"
    assert res_q_nocard["final_mode"] == "pro"
    assert any(w["code"] == "W_POST_BREW_MODE_SWITCH_FAILED" for w in res_q_nocard["warnings"])

    # 3. `post_brew_mode = "restore"` restores auto when started in auto, and leaves pro in pro
    monkeypatch.undo()
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    (home_dir / "config.toml").write_text(
        'allow_remote_start = true\nauto_switch_pro = true\npost_brew_mode = "restore"\n',
        encoding="utf-8",
    )
    cfg_restore = load_config(home_dir)
    _, _, res_rest_auto = await brew_service.start_brew_on_device(
        cfg_restore,
        sample_raw,
        cli_transport="sim",
        scenario="auto-mode",
        background=False,
        force_again=True,
        export_png=False,
    )
    assert res_rest_auto["initial_mode"] == "auto"
    assert res_rest_auto["final_mode"] == "auto"
    assert res_rest_auto["post_brew_mode_switched"] is True

    _, _, res_rest_pro = await brew_service.start_brew_on_device(
        cfg_restore,
        sample_raw,
        cli_transport="sim",
        background=False,
        force_again=True,
        export_png=False,
    )
    assert res_rest_pro["initial_mode"] == "pro"
    assert res_rest_pro["final_mode"] == "pro"
    assert res_rest_pro["post_brew_mode_switched"] is False

    # 4. Execute-time refusal after Auto->Pro switch rolls machine back to Auto cleanly
    orig_make = brew_service.make_transport
    created_sims: list[Any] = []

    def _make_auto_refuse(*args: Any, **kwargs: Any) -> Any:
        sim = orig_make(*args, **kwargs)
        sim.state.mode = "auto"
        sim.faults.add("refuse-start")
        created_sims.append(sim)
        return sim

    monkeypatch.setattr(brew_service, "make_transport", _make_auto_refuse)
    with pytest.raises(XBarError) as exc_ref:
        await brew_service.start_brew_on_device(
            cfg_restore,
            sample_raw,
            cli_transport="sim",
            background=False,
            force_again=True,
            export_png=False,
        )
    assert exc_ref.value.code == ErrorCode.E_DEVICE_REFUSED
    assert created_sims and created_sims[-1].state.mode == "auto"


def test_cli_device_mode_and_request_brew_start_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "cli_mode_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text(
        'allow_remote_start = true\nauto_switch_pro = true\npost_brew_mode = "auto"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    # 1. CLI `xbar device mode pro|auto`
    runner = CliRunner()
    r_mode = runner.invoke(
        app, ["device", "mode", "pro", "--transport", "sim", "--scenario", "auto-mode", "--json"]
    )
    assert r_mode.exit_code == 0, r_mode.stdout
    mode_env = json.loads(r_mode.stdout)
    assert mode_env["data"]["previous_mode"] == "auto"
    assert mode_env["data"]["mode"] == "pro"
    assert mode_env["data"]["switched"] is True

    # 2. `xbar context --bean-file -` registers bean & preserves input warnings; `brew start --request -` executes
    bean_yaml = (
        "name: 波奎特绿标微批次\norigin: 巴拿马\nvarietal: 瑰夏\nvariety: 波旁\n"
        "process: 水洗\nroast_level: light\nextra_field: ignored\n"
    )
    r_ctx = runner.invoke(app, ["context", "--bean-file", "-", "--json"], input=bean_yaml)
    assert r_ctx.exit_code == 0, r_ctx.stdout
    ctx_env = json.loads(r_ctx.stdout)
    bean_id = ctx_env["data"]["bean"]["id"]
    warn_codes = {w["code"] for w in ctx_env["warnings"]}
    assert {"W_BEAN_ALIAS_CONFLICT", "W_BEAN_UNKNOWN_FIELDS_IGNORED"} <= warn_codes

    req_yaml = (
        f"bean: {bean_id}\n"
        "base: recipe-four-six-sweet-5pour\n"
        "set:\n  dose_g: 16\n"
        "why: 16g 偏甜 4:6\n"
        "card_copy: 预计入口柑橘与红茶清甜。\n"
    )
    r_start = runner.invoke(
        app,
        [
            "brew",
            "start",
            "--request",
            "-",
            "--post-brew-mode",
            "keep",
            "--no-png",
            "--transport",
            "sim",
            "--json",
        ],
        input=req_yaml,
    )
    assert r_start.exit_code == 0, r_start.stdout
    start_env = json.loads(r_start.stdout)
    assert start_env["data"]["brew_started"] is True
    assert start_env["data"]["dose_g"] == 16
    assert start_env["data"]["resolved"]["bean_id"] == bean_id

    # 3. Incompatible flags (`<recipe>` + `--request`, or `--request` + `--bean`) fail fast with E_SCHEMA
    sample_path = str(
        Path(__file__).resolve().parents[1] / "examples/recipes/ethiopia-washed-v1.yaml"
    )
    r_bad_flags = runner.invoke(
        app,
        ["brew", "start", sample_path, "--request", "-", "--transport", "sim", "--json"],
        input=req_yaml,
    )
    assert r_bad_flags.exit_code == 2
    assert json.loads(r_bad_flags.stdout)["errors"][0]["code"] == "E_SCHEMA"

    # 4. Iced `--request` requires explicit `--ice-ready` confirmation before starting
    iced_req = f"bean: {bean_id}\nbase: recipe-omni-iced-1-10-bright-three-pour\nwhy: 冰手冲\n"
    r_iced_block = runner.invoke(
        app,
        ["brew", "start", "--request", "-", "--transport", "sim", "--json"],
        input=iced_req,
    )
    assert r_iced_block.exit_code == 3
    iced_err = json.loads(r_iced_block.stdout)["errors"][0]
    assert iced_err["code"] == "E_SAFETY_POLICY"
    assert iced_err["details"]["requires_ice_confirmation"] is True
    assert iced_err["details"]["ice_g"] > 0

    r_iced_ok = runner.invoke(
        app,
        [
            "brew",
            "start",
            "--request",
            "-",
            "--ice-ready",
            "--no-png",
            "--transport",
            "sim",
            "--json",
        ],
        input=iced_req,
    )
    assert r_iced_ok.exit_code == 0, r_iced_ok.stdout
    assert json.loads(r_iced_ok.stdout)["data"]["brew_started"] is True

    # 5. `--request` MUST honor allow_remote_start = false BEFORE writing any plans or brews
    fresh_home = tmp_path / "denied_home"
    fresh_home.mkdir(parents=True, exist_ok=True)
    (fresh_home / "config.toml").write_text("allow_remote_start = false\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(fresh_home))
    r_blocked = runner.invoke(
        app,
        ["brew", "start", "--request", "-", "--transport", "sim", "--json"],
        input="base: recipe-ethiopia-yirgacheffe-floral\nwhy: 测试拦截\n",
    )
    assert r_blocked.exit_code == 3
    assert json.loads(r_blocked.stdout)["errors"][0]["code"] == "E_SAFETY_POLICY"
    assert not (fresh_home / "brews").exists()
    assert not (fresh_home / ".plans").exists()


async def test_consecutive_brew_low_water_warning_cache_pruning_and_data_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "clean_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("max_cached_cards = 2\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    cfg = load_config(home_dir)
    assert cfg.max_cached_cards == 2
    store = JournalStore(cfg)

    recipe = _sample_recipe(pour_count=4, method_name="四段阶梯降温")
    rec_low = _make_record(recipe, brew_id="brew_LOWWATER1")
    rec_low.execution.water_enough_at_end = False
    rec_low.execution.final_ui_state = 36
    store.save_brew(rec_low)
    store.append_telemetry(
        "brew_LOWWATER1",
        [
            {"cmd": 40510, "t_ms": 1000.0},
            {"cmd": 40523, "water_ml": 240.0, "t_ms": 120000.0},
            {"cmd": 40512, "t_ms": 130000.0},
        ],
    )

    # 1. brew result surfaces low-water warning for next cup
    res_low = await brew_service.get_brew_result(cfg, "brew_LOWWATER1", export_png=False)
    assert res_low["water_enough_at_end"] is False
    assert res_low["final_ui_state"] == 36
    assert any(w["code"] == "W_LOW_WATER_FOR_NEXT_BREW" for w in res_low["warnings"])

    # 2. Aborted brew refuses embed-html card fabrication
    rec_aborted = _make_record(recipe, brew_id="brew_ABORT01", status="aborted")
    store.save_brew(rec_aborted)
    emb_ab = brew_service.render_journal_card(cfg, "brew_ABORT01", embed_html=True)
    assert emb_ab["card_generated"] is False and emb_ab["embed_html"] is None

    # 3. Custom `-o out.png` keeps only PNG (no leftover sibling .svg)
    if sys.platform == "darwin":
        out_png = tmp_path / "custom_out.png"
        card_out = brew_service.render_journal_card(
            cfg, "brew_LOWWATER1", output_svg=out_png, export_png=True
        )
        assert out_png.is_file() and not out_png.with_suffix(".svg").exists()
        assert card_out["card_svg_path"] is None

    # 4. Simulate legacy duplicate SVGs + 4 cached PNGs + stale plans, then run `xbar data clean`
    store.ensure_dirs()
    for idx in range(4):
        png = cfg.cards_dir / f"brew_OLD0{idx}.png"
        svg = cfg.cards_dir / f"brew_OLD0{idx}.svg"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        svg.write_text("<svg/>", encoding="utf-8")
        ts = 1_700_000_000 + idx * 100
        os.utime(png, (ts, ts))
        os.utime(svg, (ts, ts))
    plans_dir = cfg.home_dir / ".plans"
    plans_dir.mkdir(exist_ok=True)
    for idx in range(12):
        p = plans_dir / f"plan_{idx:02d}.yaml"
        p.write_text("id: p\n", encoding="utf-8")
        os.utime(p, (1_700_000_000 + idx, 1_700_000_000 + idx))

    runner = CliRunner()
    r_clean = runner.invoke(
        app, ["data", "clean", "--keep-cards", "2", "--prune-telemetry-days", "0", "--json"]
    )
    assert r_clean.exit_code == 0, r_clean.stdout
    stats = json.loads(r_clean.stdout)["data"]
    assert stats["duplicate_svgs_removed"] >= 4
    assert stats["old_cards_removed"] >= 2
    assert stats["old_plans_removed"] >= 2
    assert stats["old_telemetry_removed"] >= 1
    assert len(list(cfg.cards_dir.glob("*.png"))) <= 2
    assert not (cfg.telemetry_dir / "brew_LOWWATER1.jsonl").exists()

    # Even after raw telemetry JSONL was pruned, re-rendering preserves the exact curve & duration!
    rerender = brew_service.render_journal_card(cfg, "brew_LOWWATER1", embed_html=True)
    assert rerender["card_generated"] is True
    assert rerender["summary"]["curve_complete"] is True
    assert rerender["summary"]["actual_duration_s"] == pytest.approx(129.0, abs=0.2)

    # 5. Post-abort (40513) water reset to 0.0 must NOT wipe real poured water; RPM scales grind time
    sim = SimTransport(initial_grind=54)
    async with DeviceSession(sim, command_timeout_s=0.5) as sess:
        sess.state.brew = BrewState.BREWING
        sess._on_raw_notification(
            inspector.build_inbound_frame(
                spec.NOTIFY_WATER_VOLUME, struct.pack("<f", 240.0 * 1000.0)
            )
        )
        assert sess.state.reported_water_ml == pytest.approx(240.0)
        sess._on_raw_notification(inspector.build_inbound_frame(spec.NOTIFY_BREW_ABANDONED, b""))
        sess._on_raw_notification(
            inspector.build_inbound_frame(spec.NOTIFY_WATER_VOLUME, struct.pack("<f", 0.0))
        )
        assert sess.state.brew == BrewState.ABORTED
        assert sess.state.reported_water_ml == pytest.approx(240.0)

    r_fast = _sample_recipe().model_copy(
        update={"grinder": GrinderConfig(enabled=True, size=55, rpm=120)}
    )
    r_slow = _sample_recipe().model_copy(
        update={"grinder": GrinderConfig(enabled=True, size=65, rpm=60)}
    )
    assert r_slow.estimated_brew_time_s > r_fast.estimated_brew_time_s + 12

    # 6. New batch of same bean links other_batches without mutating bloom automatically
    old_roast = (datetime.now(UTC) - timedelta(days=42)).date().isoformat()
    new_roast = (datetime.now(UTC) - timedelta(days=15)).date().isoformat()
    b_old = journal_service.add_bean(
        cfg,
        {
            "name": "波奎特绿标微批次",
            "roaster": "测试烘豆",
            "origin": "巴拿马",
            "varietal": "瑰夏",
            "process": "水洗",
            "roast_level": "light",
            "roast_date": old_roast,
        },
    )
    rec_old = _make_record(recipe, brew_id="brew_OLDBATCH1", bean_id=b_old.id)
    store.save_brew(rec_old)
    ctx_old = journal_service.build_menu_context(cfg, bean_id=b_old.id)
    assert ctx_old["bean"]["days_off_roast"] == 42

    ctx_new = journal_service.build_menu_context(
        cfg,
        raw_bean={
            "name": "波奎特绿标微批次",
            "roaster": "测试烘豆",
            "origin": "巴拿马",
            "varietal": "瑰夏",
            "process": "水洗",
            "roast_level": "light",
            "roast_date": new_roast,
        },
    )
    assert ctx_new["bean"]["id"] != b_old.id
    assert len(ctx_new["other_batches"]) == 1
    assert ctx_new["other_batches"][0]["brew"] == "brew_OLDBATCH1"
