"""Device diagnostics, BLE session orchestration, arm-only brew loading, opt-in brew start, and 3-slot presets."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ..config import AppConfig, PostBrewMode, TransportKind, resolve_transport_name
from ..device.session import (
    DeviceSession,
    WatchSummary,
    device_mutex,
    resolve_lock_path,
    resolve_stop_file,
    resolve_stop_result_file,
)
from ..device.state_machine import BrewState
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import (
    Bean,
    BrewDecisionRecord,
    BrewExecution,
    BrewRecord,
    CommandPlan,
    FrameSpec,
    Recipe,
    SlotManifest,
    SlotName,
)
from ..i18n import Language, resolve_lang, t
from ..protocol import inspector, xbloom_adapter
from ..storage.journal import JournalStore, generate_ulid
from ..transport.base import Transport
from ..transport.bleak_transport import BleakTransport
from ..transport.replay import ReplayTransport, TraceRecorder
from ..transport.simulator import SimTransport
from ..validation.validator import (
    compile_recipe,
    parse_recipe_text,
    verify_slot_frame_matches_recipe,
)
from . import card_service, journal_service
from .recipe_service import compile_from_raw


def run_doctor(
    config: AppConfig, *, lang: Language | None = None, redact: bool = False
) -> dict[str, Any]:
    """Inspect runtime health, optional extras, storage permissions, and hardware verification flags."""
    eff_lang = resolve_lang(lang, config.language)
    bleak_installed = importlib.util.find_spec("bleak") is not None
    aiohttp_installed = importlib.util.find_spec("aiohttp") is not None
    mcp_installed = importlib.util.find_spec("mcp") is not None

    home_writable = False
    try:
        config.home_dir.mkdir(parents=True, exist_ok=True)
        probe = config.home_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        home_writable = True
    except Exception:
        home_writable = False

    unverified = [
        name
        for name, meta in spec.HARDWARE_CAPABILITIES.items()
        if not meta.get("verified_on_hardware", False)
    ]
    home_display = "<REDACTED_XBAR_HOME>" if redact else str(config.home_dir)
    py_exec = "<REDACTED_PYTHON>" if redact else sys.executable
    return {
        "python_version": platform.python_version(),
        "python_executable": py_exec,
        "platform": platform.platform(),
        "home_dir": home_display,
        "home_writable": home_writable,
        "config_file_exists": config.config_file.is_file(),
        "default_transport": config.default_transport,
        "water_source": config.water_source,
        "default_dripper": config.default_dripper,
        "preferred_ratio": config.preferred_ratio,
        "preferred_pours": config.preferred_pours,
        "language": eff_lang,
        "allow_remote_start": config.allow_remote_start,
        "auto_switch_pro": config.auto_switch_pro,
        "post_brew_mode": config.post_brew_mode,
        "extras": {
            "bleak": bleak_installed,
            "aiohttp": aiohttp_installed,
            "mcp": mcp_installed,
        },
        "hardware_capabilities": spec.HARDWARE_CAPABILITIES,
        "unverified_hardware_count": len(unverified),
        "notes": [
            t("doctor.note_default_sim", eff_lang),
            t(
                "doctor.note_remote_start_enabled"
                if config.allow_remote_start
                else "doctor.note_no_remote_start",
                eff_lang,
            ),
        ],
    }


def make_transport(
    kind: TransportKind,
    *,
    config: AppConfig | None = None,
    scenario: str | None = None,
    replay_trace: Path | None = None,
) -> Transport:
    """Construct the requested transport; never silently fall back from 'ble' to 'sim'."""
    if kind == "sim":
        return SimTransport(scenario=scenario)
    if kind == "replay":
        if replay_trace is None:
            raise XBarError(
                ErrorCode.E_STORAGE,
                "Transport 'replay' requires --replay-trace <path.jsonl>.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        return ReplayTransport(replay_trace)
    if kind == "ble":
        return BleakTransport(
            preferred_device_name=config.device_name if config else None,
        )
    raise XBarError(
        ErrorCode.E_CONFIG,
        f"Unsupported transport '{kind}'.",
        exit_code=ExitCode.VALIDATION_ERROR,
    )


async def scan_devices(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    timeout_s: float = 5.0,
    scenario: str | None = None,
    replay_trace: Path | None = None,
) -> tuple[TransportKind, bool, list[dict[str, Any]]]:
    kind = resolve_transport_name(cli_transport, config)
    transport = make_transport(kind, config=config, scenario=scenario, replay_trace=replay_trace)
    devices = await transport.discover(timeout_s=timeout_s)
    return (
        kind,
        transport.simulated,
        [
            {
                "name": d.name,
                "address": d.address,
                "rssi": d.rssi,
                "transport": d.transport,
            }
            for d in devices
        ],
    )


async def get_device_info(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    with device_mutex(lock_path):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            dev = await session.connect_and_handshake(address=target_addr)
            st = session.state
            return (
                kind,
                transport.simulated,
                {
                    "device": {"name": dev.name, "address": dev.address, "rssi": dev.rssi},
                    "link_state": st.link.value,
                    "brew_state": st.brew.value,
                    "serial": st.serial,
                    "model": st.model,
                    "firmware_version": st.firmware_version,
                    "mode": st.mode,
                    "water_enough": st.water_enough,
                    "water_source": st.water_source,
                    "grind_size_current": st.grind_size_current,
                    "ui_state": st.ui_state,
                    "activity": st.activity,
                    "fault_code": st.fault_code,
                    "capabilities": transport.capabilities().__dict__,
                },
            )
        finally:
            await session.close()


def _resolve_post_brew_mode(
    cli_value: str | None,
    config: AppConfig,
) -> PostBrewMode:
    raw = config.post_brew_mode if cli_value is None else cli_value.strip().lower()
    if raw not in ("keep", "restore", "auto", "pro"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid post_brew_mode '{cli_value}'. Expected one of: keep, restore, auto, pro.",
            exit_code=ExitCode.VALIDATION_ERROR,
            path="post_brew_mode",
        )
    return raw  # type: ignore[return-value]


def _compute_target_post_mode(
    policy: PostBrewMode,
    initial_mode: str | None,
) -> Literal["pro", "auto"] | None:
    if policy == "keep":
        return None
    if policy == "auto":
        return "auto"
    if policy == "pro":
        return "pro"
    if policy == "restore":
        if initial_mode == "auto":
            return "auto"
        if initial_mode == "pro":
            return "pro"
    return None


async def _maybe_rollback_mode_after_error(
    session: DeviceSession,
    *,
    initial_mode: str | None,
    eff_post_mode: PostBrewMode,
    exc: XBarError,
) -> None:
    """Best-effort restore Auto mode if we switched Auto->Pro before a confirmed non-starting failure."""
    if initial_mode != "auto" or session.state.mode != "pro":
        return
    if (
        eff_post_mode in ("auto", "restore")
        and not exc.details.get("machine_may_be_armed")
        and not exc.details.get("brew_may_be_running")
        and session.transport.is_connected
        and session.state.fault_code is None
        and session.state.brew in (BrewState.IDLE, BrewState.REJECTED, BrewState.ABORTED)
    ):
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5.0):
                await session.set_mode("auto")
    if session.state.mode == "pro":
        exc.details["mode_changed"] = "auto->pro"


def _format_mode_switch_error(target_mode: str, exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return f"Post-brew switch to '{target_mode}' mode timed out after 8s."
    detail = str(exc).strip() or type(exc).__name__
    return f"Post-brew switch to '{target_mode}' mode failed: {detail}"


async def set_device_mode(
    config: AppConfig,
    target_mode: str,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
    record_trace: Path | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Switch xBloom Studio operating mode between 'pro' and 'auto' (Preset) via 11511."""
    norm_mode = target_mode.strip().lower()
    if norm_mode not in ("pro", "auto"):
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Invalid mode '{target_mode}'. Expected 'pro' or 'auto'.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    with device_mutex(lock_path):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            dev = await session.connect_and_handshake(address=target_addr)
            prev_mode = session.state.mode
            switched = await session.set_mode(norm_mode)  # type: ignore[arg-type]
            st = session.state
            return (
                kind,
                transport.simulated,
                {
                    "device": {"name": dev.name, "address": dev.address, "rssi": dev.rssi},
                    "previous_mode": prev_mode,
                    "mode": st.mode,
                    "switched": switched,
                    "ui_state": st.ui_state,
                    "brew_state": st.brew.value,
                    "firmware_version": st.firmware_version,
                },
            )
        finally:
            await session.close()


async def watch_device_events(
    config: AppConfig,
    *,
    duration_s: float = 15.0,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Connect, perform read-only 8100 handshake, and collect live telemetry notifications."""
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    with device_mutex(lock_path):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            dev = await session.connect_and_handshake(address=target_addr)
            summary = await session.watch_events(duration_s=duration_s)
            if summary.end_reason == "link_lost":
                raise XBarError(
                    ErrorCode.E_LINK_LOST,
                    f"BLE connection lost during watch after {summary.actual_duration_s}s.",
                    exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
                    retryable=True,
                    details={
                        "actual_duration_s": summary.actual_duration_s,
                        "event_count": len(summary.events),
                        "crc_error_count": summary.crc_error_count,
                    },
                )
            st = session.state
            return (
                kind,
                transport.simulated,
                {
                    "device": {"name": dev.name, "address": dev.address, "rssi": dev.rssi},
                    "requested_duration_s": duration_s,
                    "actual_duration_s": summary.actual_duration_s,
                    "end_reason": summary.end_reason,
                    "crc_error_count": summary.crc_error_count,
                    "mode": st.mode,
                    "brew_state": st.brew.value,
                    "firmware_version": st.firmware_version,
                    "water_enough": st.water_enough,
                    "grind_size_current": st.grind_size_current,
                    "reported_water_ml": summary.reported_water_ml,
                    "last_scale_g": summary.last_scale_g,
                    "event_count": len(summary.events),
                    "events": summary.events,
                    "trace_path": str(record_trace) if record_trace else None,
                },
            )
        finally:
            await session.close()


def _next_step_message(
    *,
    simulated: bool,
    observed_state: BrewState,
    lang: Language,
    readback_status: str = "not_applicable",
    grind_size: int = 0,
    ratio_byte: int = 0,
) -> str:
    if simulated:
        return t("brew.load.next_step_sim", lang)
    if observed_state == BrewState.COMPLETED:
        return t("brew.load.next_step_completed", lang)
    if observed_state == BrewState.ABORTED:
        return t("brew.load.next_step_aborted", lang)
    if observed_state in (BrewState.BREWING, BrewState.PAUSED):
        return t("brew.load.next_step_brewing", lang)
    if observed_state == BrewState.ARMED:
        if readback_status in ("deferred", "inconclusive") and grind_size > 0:
            ratio_disp = str(ratio_byte // 10) if ratio_byte % 10 == 0 else f"{ratio_byte / 10:.1f}"
            return t(
                "brew.load.next_step_screen_verify",
                lang,
                grind_size=grind_size,
                ratio=ratio_disp,
            )
        return t("brew.load.next_step", lang)
    return t("brew.load.next_step_unknown", lang)


async def load_recipe_to_device(
    config: AppConfig,
    raw_recipe: dict[str, Any],
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    auto_switch_pro: bool | None = None,
    post_brew_mode: str | None = None,
    watch_s: float = 0.0,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
    save_journal: bool = True,
    decision: BrewDecisionRecord | None = None,
    lang: Language | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Validate, compile, and load an arm-only recipe onto xBloom Studio.

    Guarantees CMD_EXECUTE (8002) is NEVER sent. Separates hardware outcome from
    post-load journal persistence so a storage error never falsely reports ok=False
    when the machine is already armed.
    """
    eff_lang = resolve_lang(lang, config.language)
    kind = resolve_transport_name(cli_transport, config)
    eff_auto_switch = config.auto_switch_pro if auto_switch_pro is None else auto_switch_pro
    eff_post_mode = _resolve_post_brew_mode(post_brew_mode, config)
    target_addr = address or config.device_address
    recipe, compiled, plan = compile_from_raw(raw_recipe, water_source=config.water_source)
    if plan.contains_start_opcode:
        raise XBarError(
            ErrorCode.E_SAFETY_FORBIDDEN_OPCODE,
            "Refusing load: compiled plan unexpectedly contains a start/execute opcode.",
            exit_code=ExitCode.SAFETY_REJECTED,
        )

    transport = make_transport(kind, config=config, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)

    post_warnings: list[dict[str, Any]] = []
    if recipe.ice_g and recipe.ice_g > 0:
        post_warnings.append(
            {
                "code": "W_ICE_REQUIRED",
                "message": (
                    f"冰手冲配方需在壶底提前放入 {recipe.ice_g}g 冰块再按 ▶ 开冲。"
                    if eff_lang == "zh"
                    else f"Flash-iced recipe requires {recipe.ice_g}g ice in the server before pressing ▶."
                ),
            }
        )
    watch_summary = WatchSummary()
    brew_id: str | None = None
    journal_saved = False
    store: JournalStore | None = None
    record: BrewRecord | None = None
    initial_mode: str | None = None
    final_mode: str | None = None
    post_brew_mode_switched = False
    post_brew_mode_note: str | None = None

    with device_mutex(lock_path):
        stop_file = resolve_stop_file(lock_path)
        with contextlib.suppress(OSError):
            stop_file.unlink()
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            await session.connect_and_handshake(address=target_addr)
            if session.state.last_machine_info is None or session.state.mode is None:
                with contextlib.suppress(XBarError):
                    await session.refresh_info(require_fresh=False)
            initial_mode = session.state.mode
            if eff_post_mode == "restore" and initial_mode is None:
                post_warnings.append(
                    {
                        "code": "W_POST_BREW_MODE_UNKNOWN_INITIAL",
                        "message": "Initial operating mode was unavailable at handshake; post_brew_mode='restore' cannot restore original mode.",
                    }
                )
            try:
                outcome = await session.load_recipe(
                    recipe,
                    compiled,
                    plan=plan,
                    config_water_source=config.water_source,
                    auto_switch_pro=eff_auto_switch,
                    verify_grind_readback=True,
                )
            except XBarError as load_exc:
                await _maybe_rollback_mode_after_error(
                    session,
                    initial_mode=initial_mode,
                    eff_post_mode=eff_post_mode,
                    exc=load_exc,
                )
                raise

            # Immediately persist initial ARMED record BEFORE watch so Ctrl-C never loses the brew log
            if save_journal:
                try:
                    store = JournalStore(config)
                    brew_id = generate_ulid("brew")
                    days_off_roast: int | None = None
                    if recipe.bean_id:
                        try:
                            bean = store.get_bean(recipe.bean_id)
                            days_off_roast = bean.days_off_roast()
                        except XBarError:
                            pass
                    store.save_recipe(recipe, allow_overwrite=True)
                    initial_status = _brew_state_to_record_status(session.state.brew)
                    record = BrewRecord(
                        id=brew_id,
                        created_at=datetime.now(UTC),
                        bean_id=recipe.bean_id,
                        days_off_roast=days_off_roast,
                        recipe_id=recipe.id,
                        recipe_hash=compiled.recipe_hash,
                        recipe_snapshot=recipe.model_dump(mode="json"),
                        compiled_summary={
                            "ratio_byte": compiled.ratio_byte,
                            "wire_total_ml": compiled.wire_total_ml,
                            "grind_wire_byte": compiled.grind_wire_byte,
                            "rpm_wire_byte": compiled.rpm_wire_byte,
                            "recipe_cmd": compiled.recipe_cmd,
                            "commit_gate_passed": compiled.commit_gate_passed,
                        },
                        execution=BrewExecution(
                            transport=kind,
                            simulated=transport.simulated,
                            status=initial_status,
                            firmware_version=session.state.firmware_version,
                            device_serial=session.state.serial,
                            acknowledged_opcodes=outcome.acknowledged_opcodes,
                            readback_grind=outcome.readback_grind,
                            readback_status=outcome.readback_status,
                            planned_water_ml=compiled.wire_total_ml,
                            reported_water_ml=session.state.reported_water_ml,
                            raw_scale_g=session.state.last_scale_g,
                            start_command_sent=False,
                            start_mode="manual",
                        ),
                        decision=decision,
                    )
                    store.save_brew(record)
                    journal_saved = True
                except Exception as exc:
                    post_warnings.append(
                        {
                            "code": "W_JOURNAL_WRITE_FAILED",
                            "message": f"Machine is ARMED, but saving brew journal failed: {exc}",
                        }
                    )

            # Optional live telemetry watch (polls stop_file so `brew stop` works while watching)
            if watch_s > 0:
                watch_summary = await session.watch_events(
                    duration_s=watch_s,
                    stop_file=stop_file,
                )
                if watch_summary.end_reason == "link_lost":
                    post_warnings.append(
                        {
                            "code": "W_WATCH_LINK_LOST",
                            "message": (
                                f"BLE link dropped during watch after {watch_summary.actual_duration_s}s; "
                                "check xBloom Studio physical display."
                            ),
                        }
                    )

            # Snapshot final observed state BEFORE post-brew mode switch & close()
            observed_state = session.state.brew
            final_ui_state = session.state.ui_state
            final_reported_water = session.state.reported_water_ml
            final_scale_g = session.state.last_scale_g
            final_mode = session.state.mode
            water_enough_at_end = session.state.water_enough

            target_post_mode = _compute_target_post_mode(eff_post_mode, initial_mode)
            if (
                watch_s > 0
                and target_post_mode is not None
                and observed_state == BrewState.COMPLETED
                and watch_summary.end_reason == "brew_completed"
                and session.transport.is_connected
                and session.state.fault_code is None
                and session.state.mode != target_post_mode
            ):
                try:
                    async with asyncio.timeout(8.0):
                        mode_res = await session.restore_mode_after_brew(target_post_mode)
                    post_brew_mode_switched = bool(mode_res.get("switched"))
                    final_mode = session.state.mode
                    final_ui_state = session.state.ui_state
                except Exception as mode_exc:
                    post_brew_mode_note = _format_mode_switch_error(target_post_mode, mode_exc)
                    post_warnings.append(
                        {"code": "W_POST_BREW_MODE_SWITCH_FAILED", "message": post_brew_mode_note}
                    )
            elif (
                watch_s > 0
                and eff_post_mode != "keep"
                and initial_mode == "auto"
                and final_mode == "pro"
                and observed_state != BrewState.COMPLETED
            ):
                post_warnings.append(
                    {
                        "code": "W_MODE_LEFT_IN_PRO",
                        "message": "Machine was switched from auto to pro before brew and remains in pro mode because brew did not finish normally.",
                    }
                )
        finally:
            await session.close()
            for cw in session.close_warnings:
                post_warnings.append({"code": "W_BLE_DISCONNECT", "message": cw})

    brew_started = observed_state in (
        BrewState.BREWING,
        BrewState.PAUSED,
        BrewState.COMPLETED,
        BrewState.ABORTED,
    )

    # Update brew record with final watch telemetry snapshot
    if save_journal and store is not None and record is not None and brew_id is not None:
        try:
            record.execution.status = _brew_state_to_record_status(observed_state)
            record.execution.initial_mode = initial_mode
            record.execution.final_mode = final_mode
            record.execution.final_ui_state = final_ui_state
            record.execution.water_enough_at_end = water_enough_at_end
            record.execution.post_brew_mode_note = post_brew_mode_note
            if final_reported_water is not None:
                record.execution.reported_water_ml = final_reported_water
            if final_scale_g is not None:
                record.execution.raw_scale_g = final_scale_g
            if watch_s > 0:
                if watch_summary.brew_duration_s is not None:
                    record.execution.total_time_s = round(watch_summary.brew_duration_s)
                elif watch_summary.actual_duration_s > 0 and brew_started:
                    record.execution.total_time_s = round(watch_summary.actual_duration_s)
            store.save_brew(record)
            if watch_summary.events:
                store.append_telemetry(brew_id, watch_summary.events)
        except Exception as exc:
            journal_saved = False
            post_warnings.append(
                {
                    "code": "W_JOURNAL_UPDATE_FAILED",
                    "message": f"Post-watch journal update failed: {exc}",
                }
            )

    return (
        kind,
        transport.simulated,
        {
            "brew_id": brew_id,
            "state": observed_state.value,
            "load_state": outcome.load_state.value,
            "observed_brew_state": observed_state.value,
            "recipe_id": recipe.id,
            "recipe_hash": compiled.recipe_hash,
            "plan_hash": plan.plan_hash,
            "dose_g": recipe.dose_g,
            "water_ml": compiled.wire_total_ml,
            "ratio_byte": compiled.ratio_byte,
            "grind_size": recipe.grinder.size if recipe.grinder.enabled else 0,
            "readback_grind": outcome.readback_grind,
            "readback_status": outcome.readback_status,
            "ui_state": final_ui_state,
            "commit_gate": "passed" if compiled.commit_gate_passed else "failed",
            "acknowledged_opcodes": outcome.acknowledged_opcodes,
            "start_command_sent": False,
            "brew_started": brew_started,
            "journal_saved": journal_saved,
            "reported_water_ml": final_reported_water,
            "raw_scale_g": final_scale_g,
            "telemetry_event_count": len(watch_summary.events),
            "watch_end_reason": watch_summary.end_reason if watch_s > 0 else None,
            "initial_mode": initial_mode,
            "final_mode": final_mode,
            "final_ui_state": final_ui_state,
            "water_enough_at_end": water_enough_at_end,
            "post_brew_mode": eff_post_mode,
            "post_brew_mode_switched": post_brew_mode_switched,
            "warnings": post_warnings,
            "next_step": _next_step_message(
                simulated=transport.simulated,
                observed_state=observed_state,
                lang=eff_lang,
                readback_status=outcome.readback_status,
                grind_size=recipe.grinder.size
                if recipe.grinder.enabled and recipe.grinder.size
                else 0,
                ratio_byte=compiled.ratio_byte,
            ),
        },
    )


def _brew_state_to_record_status(
    state: BrewState,
) -> Any:
    mapping = {
        BrewState.ARMED: "armed",
        BrewState.BREWING: "brewing",
        BrewState.PAUSED: "paused",
        BrewState.COMPLETED: "completed",
        BrewState.ABORTED: "aborted",
        BrewState.REJECTED: "failed",
    }
    return mapping.get(state, "unknown")


def _is_lock_held(lock_path: Path) -> bool:
    """Non-blocking probe to check whether another xbar process holds the device lock."""
    if not lock_path.exists():
        return False
    fh = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return True
    else:
        with contextlib.suppress(Exception):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
        return False


def _is_pid_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _system_boot_time_utc() -> datetime | None:
    """Best-effort OS boot timestamp in UTC for detecting host-restarted interrupted brews."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["sysctl", "-n", "kern.boottime"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            m = re.search(r"sec\s*=\s*(\d+)", out.stdout)
            if m:
                return datetime.fromtimestamp(int(m.group(1)), tz=UTC)
        elif sys.platform.startswith("linux"):
            stat_path = Path("/proc/stat")
            if stat_path.is_file():
                for line in stat_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("btime "):
                        return datetime.fromtimestamp(int(line.split()[1]), tz=UTC)
    except Exception:
        return None
    return None


def reconcile_stale_brew_record(
    config: AppConfig,
    store: JournalStore,
    record: BrewRecord,
    *,
    boot_time: datetime | None = None,
) -> BrewRecord:
    """Reconcile a brew whose worker died (or whose host rebooted) into truthful state."""
    eff_boot = boot_time if boot_time is not None else _system_boot_time_utc()
    created = record.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    restarted = eff_boot is not None and (eff_boot - created).total_seconds() > 1.0
    restarted_during_brew = (
        restarted
        and eff_boot is not None
        and (eff_boot - created).total_seconds() <= _expected_brew_window_s(record)
        and not record.execution.error_message
    )

    changed = False
    if record.execution.status in ("brewing", "paused"):
        # After a host reboot, any pre-boot worker_pid cannot belong to our brew worker (PID reuse guard).
        worker_alive = (not restarted) and _is_pid_alive(record.execution.worker_pid)
        lp = resolve_lock_path(config.home_dir, record.execution.transport, config.device_address)
        lock_held = _is_lock_held(lp)
        # If worker PID is gone (or no PID and host restarted / lock not held), mark unknown
        if (record.execution.worker_pid is not None and not worker_alive) or (
            record.execution.worker_pid is None and (restarted or not lock_held)
        ):
            record.execution.status = "unknown"
            record.execution.worker_pid = None
            changed = True
    elif (
        record.execution.status == "unknown"
        and record.execution.worker_pid is not None
        and (restarted or not _is_pid_alive(record.execution.worker_pid))
    ):
        record.execution.worker_pid = None
        changed = True

    if (
        record.execution.status == "unknown"
        and record.execution.watch_end_reason is None
        and restarted_during_brew
    ):
        record.execution.watch_end_reason = "host_restarted"
        changed = True
        # Clean up stale pre-boot worker job files
        jobs_dir = config.home_dir / ".jobs"
        if jobs_dir.is_dir() and eff_boot is not None:
            boot_ts = eff_boot.timestamp()
            for jf in jobs_dir.glob("*.json"):
                with contextlib.suppress(OSError):
                    if jf.stat().st_mtime < boot_ts:
                        jf.unlink()

    if changed:
        store.save_brew_preserving_tasting(record)
    return record


def _ephemeral_dedup_path(lock_path: Path) -> Path:
    """Short-lived per-device dedup ledger used even when `--no-log` disables journal writes."""
    return lock_path.with_suffix(".recent.json")


def _load_ephemeral_starts(lock_path: Path, *, within_s: float = 900.0) -> list[dict[str, Any]]:
    path = _ephemeral_dedup_path(lock_path)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
    except Exception:
        return []
    now = time.time()
    return [
        e for e in raw if isinstance(e, dict) and 0.0 <= (now - float(e.get("ts", 0.0))) <= within_s
    ]


def _save_ephemeral_starts(lock_path: Path, entries: list[dict[str, Any]]) -> None:
    path = _ephemeral_dedup_path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".recent.tmp")
    tmp.write_text(json.dumps(entries[-20:], ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _upsert_ephemeral_start(
    lock_path: Path,
    *,
    brew_id: str,
    recipe_id: str,
    recipe_hash: str,
    physical_hash: str,
    bean_id: str | None,
    dose_g: int,
    water_ml: int,
    grind_size: int,
    simulated: bool,
    status: str,
    expected_window_s: float,
) -> None:
    entries = [e for e in _load_ephemeral_starts(lock_path) if e.get("brew_id") != brew_id]
    entries.append(
        {
            "brew_id": brew_id,
            "recipe_id": recipe_id,
            "recipe_hash": recipe_hash,
            "physical_hash": physical_hash,
            "bean_id": bean_id,
            "dose_g": dose_g,
            "water_ml": water_ml,
            "grind_size": grind_size,
            "simulated": simulated,
            "status": status,
            "expected_window_s": expected_window_s,
            "ts": time.time(),
        }
    )
    _save_ephemeral_starts(lock_path, entries)


def _remove_ephemeral_start(lock_path: Path, brew_id: str) -> None:
    entries = [e for e in _load_ephemeral_starts(lock_path) if e.get("brew_id") != brew_id]
    _save_ephemeral_starts(lock_path, entries)


def _bean_display_name_for_record(store: JournalStore, rec: BrewRecord) -> str:
    if rec.bean_id:
        with contextlib.suppress(XBarError):
            return store.get_bean(rec.bean_id).name
    if rec.summary and rec.summary.bean_name:
        return rec.summary.bean_name
    snap_name = rec.recipe_snapshot.get("name")
    return str(snap_name) if snap_name else rec.recipe_id


def _expected_brew_window_s(rec: BrewRecord) -> float:
    with contextlib.suppress(Exception):
        r = Recipe.model_validate(rec.recipe_snapshot)
        return max(240.0, float(r.estimated_brew_time_s) + 90.0)
    return 300.0


def _check_duplicate_start(
    config: AppConfig,
    store: JournalStore,
    recipe: Recipe,
    compiled: Any,
    *,
    kind: TransportKind,
    lock_path: Path | None = None,
    force_again: bool,
    eff_lang: Language,
) -> tuple[TransportKind, bool, dict[str, Any]] | None:
    """Unified, truthful duplicate & active-brew guard using physical wire parameters.

    ``--again`` (``force_again=True``) ONLY bypasses a recent *completed* identical cup;
    active (``brewing``/``paused``) or unresolved ``unknown`` brews are NEVER bypassed by ``--again``.
    """
    from ..validation.validator import physical_recipe_hash

    simulated = kind != "ble"
    now = datetime.now(UTC)
    boot_time = _system_boot_time_utc()
    phys_hash = physical_recipe_hash(recipe)

    active_or_uncertain = store.find_active_or_uncertain_brew(within_s=900.0, simulated=simulated)
    if active_or_uncertain is not None:
        active_or_uncertain = reconcile_stale_brew_record(
            config, store, active_or_uncertain, boot_time=boot_time
        )

    blocking: BrewRecord | None = None
    dedup_reason: str | None = None
    msg_key = "brew.start.next_step_dedup"

    if active_or_uncertain is not None:
        st = active_or_uncertain.execution.status
        created = active_or_uncertain.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        age_s = max(0.0, (now - created).total_seconds())
        prev_phys: str | None = None
        with contextlib.suppress(Exception):
            prev_phys = physical_recipe_hash(
                Recipe.model_validate(active_or_uncertain.recipe_snapshot)
            )
        if prev_phys is None and active_or_uncertain.decision:
            prev_phys = active_or_uncertain.decision.physical_hash
        same_brew = (
            active_or_uncertain.recipe_hash == compiled.recipe_hash
            or (prev_phys is not None and prev_phys == phys_hash)
        ) and (
            recipe.bean_id is None
            or active_or_uncertain.bean_id is None
            or active_or_uncertain.bean_id == recipe.bean_id
        )
        if st in ("brewing", "paused"):
            blocking = active_or_uncertain
            dedup_reason = "active_brew"
            msg_key = "brew.start.next_step_dedup_active"
        elif st == "unknown":
            in_window = age_s <= _expected_brew_window_s(active_or_uncertain)
            if in_window or same_brew:
                # Unresolved unknown cups (in-window OR same-recipe past-window) are NEVER
                # bypassed by `--again`; user must visually confirm & close via `--confirm-finished`.
                blocking = active_or_uncertain
                dedup_reason = "uncertain_brew"
                msg_key = "brew.start.next_step_dedup_unknown"

    if blocking is None and not force_again:
        recent_completed = store.find_recent_started_brew(
            compiled.recipe_hash,
            physical_hash=phys_hash,
            bean_id=recipe.bean_id,
            within_s=900.0,
            simulated=simulated,
            include_active_or_uncertain=False,
        )
        if recent_completed is not None and recent_completed.execution.status == "completed":
            blocking = recent_completed
            dedup_reason = "recent_same_brew"
            msg_key = "brew.start.next_step_dedup"

    if blocking is not None:
        bean_label = _bean_display_name_for_record(store, blocking)
        msg = t(msg_key, eff_lang, brew_id=blocking.id, bean_name=bean_label)
        block_snap: Recipe | None = None
        with contextlib.suppress(Exception):
            block_snap = Recipe.model_validate(blocking.recipe_snapshot)
        block_water = blocking.execution.planned_water_ml or (
            block_snap.total_pour_water_ml if block_snap else compiled.wire_total_ml
        )
        block_grind = (
            (block_snap.grinder.size if block_snap.grinder.enabled else 0)
            if block_snap is not None
            else (recipe.grinder.size if recipe.grinder.enabled else 0)
        )
        return (
            kind,
            simulated,
            {
                "brew_id": blocking.id,
                "bean_id": blocking.bean_id,
                "deduplicated": True,
                "dedup_reason": dedup_reason,
                "state": blocking.execution.status.upper(),
                "observed_brew_state": blocking.execution.status.upper(),
                "recipe_id": blocking.recipe_id,
                "recipe_hash": blocking.recipe_hash,
                "physical_hash": physical_recipe_hash(block_snap) if block_snap else phys_hash,
                "dose_g": block_snap.dose_g if block_snap else recipe.dose_g,
                "water_ml": block_water,
                "grind_size": block_grind,
                "estimated_duration_s": (
                    block_snap.estimated_pour_time_s if block_snap else recipe.estimated_pour_time_s
                ),
                "estimated_total_s": (
                    block_snap.estimated_brew_time_s if block_snap else recipe.estimated_brew_time_s
                ),
                "blocked_request": {
                    "recipe_id": recipe.id,
                    "bean_id": recipe.bean_id,
                    "physical_hash": phys_hash,
                    "executed": False,
                },
                "start_command_sent": False,
                "brew_started": False,
                "background_watching": blocking.execution.status in ("brewing", "paused"),
                "warnings": [{"code": "W_DUPLICATE_START_BLOCKED", "message": msg}],
                "next_step": msg,
            },
        )

    # Also check short-lived per-device ephemeral dedup ledger (covers `--no-log` runs!)
    if lock_path is not None:
        now_ts = time.time()
        for entry in reversed(_load_ephemeral_starts(lock_path, within_s=900.0)):
            if bool(entry.get("simulated")) != simulated:
                continue
            est = str(entry.get("status") or "unknown")
            e_age = max(0.0, now_ts - float(entry.get("ts", 0.0)))
            e_same = (
                entry.get("physical_hash") == phys_hash
                or entry.get("recipe_hash") == compiled.recipe_hash
            ) and (
                recipe.bean_id is None
                or entry.get("bean_id") is None
                or entry.get("bean_id") == recipe.bean_id
            )
            e_reason: str | None = None
            e_msg_key = "brew.start.next_step_dedup"
            if est in ("brewing", "paused"):
                e_reason = "active_brew"
                e_msg_key = "brew.start.next_step_dedup_active"
            elif est == "unknown":
                in_win = e_age <= float(entry.get("expected_window_s", 300.0))
                if in_win or e_same:
                    e_reason = "uncertain_brew"
                    e_msg_key = "brew.start.next_step_dedup_unknown"
            elif est == "completed" and e_same and not force_again:
                e_reason = "recent_same_brew"
                e_msg_key = "brew.start.next_step_dedup"
            if e_reason is not None:
                ebid = str(entry.get("brew_id") or "nolog")
                msg = t(e_msg_key, eff_lang, brew_id=ebid, bean_name=str(entry.get("recipe_id")))
                return (
                    kind,
                    simulated,
                    {
                        "brew_id": ebid,
                        "bean_id": entry.get("bean_id"),
                        "deduplicated": True,
                        "dedup_reason": e_reason,
                        "state": est.upper(),
                        "observed_brew_state": est.upper(),
                        "recipe_id": str(entry.get("recipe_id") or recipe.id),
                        "recipe_hash": str(entry.get("recipe_hash") or compiled.recipe_hash),
                        "physical_hash": str(entry.get("physical_hash") or phys_hash),
                        "dose_g": int(entry.get("dose_g") or recipe.dose_g),
                        "water_ml": int(entry.get("water_ml") or compiled.wire_total_ml),
                        "grind_size": int(entry.get("grind_size") or 0),
                        "blocked_request": {
                            "recipe_id": recipe.id,
                            "bean_id": recipe.bean_id,
                            "physical_hash": phys_hash,
                            "executed": False,
                        },
                        "start_command_sent": False,
                        "brew_started": False,
                        "background_watching": est in ("brewing", "paused"),
                        "warnings": [{"code": "W_DUPLICATE_START_BLOCKED", "message": msg}],
                        "next_step": msg,
                    },
                )
    return None


def _ensure_ice_confirmed_if_needed(recipe: Recipe, *, ice_ready: bool) -> None:
    if recipe.ice_g and recipe.ice_g > 0 and not ice_ready:
        raise XBarError(
            ErrorCode.E_SAFETY_POLICY,
            f"Flash-iced brew requires {recipe.ice_g}g ice in the server before starting.",
            exit_code=ExitCode.SAFETY_REJECTED,
            hint=(
                f"Confirm {recipe.ice_g}g ice is placed in the cup/server, "
                "then re-run with `--ice-ready` (or `ice_ready: true`)."
            ),
            details={
                "requires_ice_confirmation": True,
                "ice_g": recipe.ice_g,
            },
        )


def _ensure_remote_start_allowed(config: AppConfig) -> None:
    if not config.allow_remote_start:
        raise XBarError(
            ErrorCode.E_SAFETY_POLICY,
            "Remote brew start (8002) is disabled by safety policy (allow_remote_start = false).",
            exit_code=ExitCode.SAFETY_REJECTED,
            hint=(
                "Set `allow_remote_start = true` in `~/.xbloom-barista/config.toml` to enable "
                "opt-in remote start, or use arm-only `xbar brew load` and press ▶ on xBloom Studio."
            ),
            details={"allow_remote_start": False, "config_file": str(config.config_file)},
        )


async def _run_brew_start_in_process(
    config: AppConfig,
    raw_recipe: dict[str, Any],
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    auto_switch_pro: bool | None = None,
    post_brew_mode: str | None = None,
    watch_s: float = 0.0,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
    save_journal: bool = True,
    force_again: bool = False,
    ice_ready: bool = False,
    decision: BrewDecisionRecord | None = None,
    card_copy: str | None = None,
    export_png: bool = True,
    lang: Language | None = None,
    on_started: Callable[[dict[str, Any]], None] | None = None,
    initiated_at_wall: float | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Core opt-in brew start pipeline: validate -> ice gate -> lock + dedup -> arm -> 8002 -> watch -> card."""
    _ensure_remote_start_allowed(config)
    eff_lang = resolve_lang(lang, config.language)
    kind = resolve_transport_name(cli_transport, config)
    eff_auto_switch = config.auto_switch_pro if auto_switch_pro is None else auto_switch_pro
    eff_post_mode = _resolve_post_brew_mode(post_brew_mode, config)
    target_addr = address or config.device_address
    recipe, compiled, plan = compile_from_raw(raw_recipe, water_source=config.water_source)
    _ensure_ice_confirmed_if_needed(recipe, ice_ready=ice_ready)

    store = JournalStore(config)
    transport = make_transport(kind, config=config, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    stop_file = resolve_stop_file(lock_path)
    stop_result_file = resolve_stop_result_file(lock_path)
    init_ts = initiated_at_wall if initiated_at_wall is not None else time.time()

    post_warnings: list[dict[str, Any]] = []
    watch_summary = WatchSummary()
    brew_id = generate_ulid("brew")
    bean: Bean | None = None
    days_off_roast: int | None = None
    if recipe.bean_id:
        with contextlib.suppress(XBarError):
            bean = store.get_bean(recipe.bean_id)
            days_off_roast = bean.days_off_roast()

    record: BrewRecord | None = None
    journal_saved = False
    card_info: dict[str, Any] | None = None
    initial_mode: str | None = None
    final_mode: str | None = None
    post_brew_mode_switched = False
    post_brew_mode_note: str | None = None
    eff_watch_s = watch_s if watch_s > 0 else float(recipe.estimated_brew_time_s + 120)
    if transport.simulated and watch_s <= 0:
        eff_watch_s = 1.5

    with device_mutex(lock_path):
        # Authoritative dedup check INSIDE device_mutex prevents concurrent start races
        dup_resp = _check_duplicate_start(
            config,
            store,
            recipe,
            compiled,
            kind=kind,
            lock_path=lock_path,
            force_again=force_again,
            eff_lang=eff_lang,
        )
        if dup_resp is not None:
            if on_started is not None:
                on_started(dup_resp[2])
            return dup_resp
        # Clear only stale stop/result files older than this brew request; preserve active stops
        for stale in (stop_file, stop_result_file):
            with contextlib.suppress(OSError):
                if stale.exists() and stale.stat().st_mtime < init_ts:
                    stale.unlink()
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            await session.connect_and_handshake(address=target_addr)
            if session.state.last_machine_info is None or session.state.mode is None:
                with contextlib.suppress(XBarError):
                    await session.refresh_info(require_fresh=False)
            initial_mode = session.state.mode
            if eff_post_mode == "restore" and initial_mode is None:
                post_warnings.append(
                    {
                        "code": "W_POST_BREW_MODE_UNKNOWN_INITIAL",
                        "message": "Initial operating mode was unavailable at handshake; post_brew_mode='restore' cannot restore original mode.",
                    }
                )
            try:
                outcome = await session.load_recipe(
                    recipe,
                    compiled,
                    plan=plan,
                    config_water_source=config.water_source,
                    auto_switch_pro=eff_auto_switch,
                    verify_grind_readback=True,
                )
            except XBarError as load_exc:
                await _maybe_rollback_mode_after_error(
                    session,
                    initial_mode=initial_mode,
                    eff_post_mode=eff_post_mode,
                    exc=load_exc,
                )
                raise

            if save_journal:
                store.save_recipe(recipe, allow_overwrite=True)
                record = BrewRecord(
                    id=brew_id,
                    created_at=datetime.now(UTC),
                    bean_id=recipe.bean_id,
                    days_off_roast=days_off_roast,
                    recipe_id=recipe.id,
                    recipe_hash=compiled.recipe_hash,
                    recipe_snapshot=recipe.model_dump(mode="json"),
                    compiled_summary={
                        "ratio_byte": compiled.ratio_byte,
                        "wire_total_ml": compiled.wire_total_ml,
                        "grind_wire_byte": compiled.grind_wire_byte,
                        "rpm_wire_byte": compiled.rpm_wire_byte,
                        "recipe_cmd": compiled.recipe_cmd,
                        "commit_gate_passed": compiled.commit_gate_passed,
                    },
                    execution=BrewExecution(
                        transport=kind,
                        simulated=transport.simulated,
                        status="unknown",
                        firmware_version=session.state.firmware_version,
                        device_serial=session.state.serial,
                        acknowledged_opcodes=list(outcome.acknowledged_opcodes),
                        readback_grind=outcome.readback_grind,
                        readback_status=outcome.readback_status,
                        planned_water_ml=compiled.wire_total_ml,
                        reported_water_ml=session.state.reported_water_ml,
                        raw_scale_g=session.state.last_scale_g,
                        # Persist start_command_sent=True BEFORE 8002 so 15-min dedup blocks
                        # blind retries if 8002 times out while the machine actually started.
                        start_command_sent=True,
                        start_mode="remote",
                        worker_pid=os.getpid(),
                        initial_mode=initial_mode,
                    ),
                    decision=decision,
                    card_copy=card_copy,
                )
                store.save_brew(record)
                journal_saved = True
            else:
                from ..validation.validator import physical_recipe_hash

                _upsert_ephemeral_start(
                    lock_path,
                    brew_id=brew_id,
                    recipe_id=recipe.id,
                    recipe_hash=compiled.recipe_hash,
                    physical_hash=physical_recipe_hash(recipe),
                    bean_id=recipe.bean_id,
                    dose_g=recipe.dose_g,
                    water_ml=compiled.wire_total_ml,
                    grind_size=recipe.grinder.size if recipe.grinder.enabled else 0,
                    simulated=transport.simulated,
                    status="unknown",
                    expected_window_s=max(240.0, float(recipe.estimated_brew_time_s) + 90.0),
                )

            # Emit 8002 on the just-armed session (checks stop_file right before write)
            try:
                exec_outcome = await session.execute_armed_recipe(stop_file=stop_file)
            except XBarError as start_exc:
                await _maybe_rollback_mode_after_error(
                    session,
                    initial_mode=initial_mode,
                    eff_post_mode=eff_post_mode,
                    exc=start_exc,
                )
                definite_non_start = not start_exc.details.get(
                    "brew_may_be_running"
                ) and start_exc.code in (
                    ErrorCode.E_SAFETY_POLICY,
                    ErrorCode.E_DEVICE_REFUSED,
                    ErrorCode.E_DEVICE_LOW_WATER,
                    ErrorCode.E_DEVICE_FAULT,
                )
                if save_journal and record is not None:
                    if definite_non_start:
                        record.execution.start_command_sent = False
                        record.execution.status = (
                            "aborted" if start_exc.details.get("stop_requested") else "failed"
                        )
                    else:
                        record.execution.start_command_sent = True
                        record.execution.status = "unknown"
                    record.execution.final_mode = session.state.mode
                    record.execution.worker_pid = None
                    record.execution.error_message = start_exc.message
                    store.save_brew_preserving_tasting(record)
                elif definite_non_start:
                    _remove_ephemeral_start(lock_path, brew_id)
                raise

            if save_journal and record is not None:
                record.execution.status = _brew_state_to_record_status(exec_outcome.state)
                record.execution.start_command_sent = True
                record.execution.start_mode = "remote"
                record.execution.acknowledged_opcodes = list(session.state.acknowledged_opcodes)
                store.save_brew_preserving_tasting(record)
            else:
                from ..validation.validator import physical_recipe_hash

                _upsert_ephemeral_start(
                    lock_path,
                    brew_id=brew_id,
                    recipe_id=recipe.id,
                    recipe_hash=compiled.recipe_hash,
                    physical_hash=physical_recipe_hash(recipe),
                    bean_id=recipe.bean_id,
                    dose_g=recipe.dose_g,
                    water_ml=compiled.wire_total_ml,
                    grind_size=recipe.grinder.size if recipe.grinder.enabled else 0,
                    simulated=transport.simulated,
                    status=_brew_state_to_record_status(exec_outcome.state),
                    expected_window_s=max(240.0, float(recipe.estimated_brew_time_s) + 90.0),
                )

            started_payload = {
                "brew_id": brew_id,
                "deduplicated": False,
                "state": exec_outcome.state.value,
                "observed_brew_state": exec_outcome.state.value,
                "recipe_id": recipe.id,
                "recipe_hash": compiled.recipe_hash,
                "dose_g": recipe.dose_g,
                "water_ml": compiled.wire_total_ml,
                "grind_size": recipe.grinder.size if recipe.grinder.enabled else 0,
                "estimated_duration_s": recipe.estimated_pour_time_s,
                "estimated_total_s": recipe.estimated_brew_time_s,
                "acknowledged_opcodes": list(session.state.acknowledged_opcodes),
                "start_command_sent": True,
                "confirmed_running": exec_outcome.confirmed_running,
                "brew_started": True,
                "background_watching": on_started is not None,
                "initial_mode": initial_mode,
                "post_brew_mode": eff_post_mode,
                "warnings": list(post_warnings),
                "next_step": t(
                    "brew.start.next_step_sim"
                    if transport.simulated
                    else "brew.start.next_step_running",
                    eff_lang,
                    brew_id=brew_id,
                ),
            }
            if on_started is not None:
                on_started(started_payload)

            # Live progress flushing while watching until 40512 / abort / stop_file / silence timeout
            buffered_events: list[dict[str, Any]] = []
            flushed_count = 0
            last_flush = time.monotonic()

            def _on_live_event(ev: dict[str, Any]) -> None:
                nonlocal last_flush, flushed_count
                buffered_events.append(ev)
                now_ts = time.monotonic()
                if (
                    save_journal
                    and record is not None
                    and (
                        len(buffered_events) >= 25
                        or (now_ts - last_flush) >= 2.0
                        or ev.get("cmd")
                        in (spec.NOTIFY_BLOOM, spec.NOTIFY_ENJOY, spec.NOTIFY_BREW_ABANDONED)
                    )
                ):
                    store.append_telemetry(brew_id, buffered_events)
                    flushed_count += len(buffered_events)
                    buffered_events.clear()
                    last_flush = now_ts
                    record.execution.status = _brew_state_to_record_status(session.state.brew)
                    if session.state.reported_water_ml is not None:
                        record.execution.reported_water_ml = session.state.reported_water_ml
                    if session.state.last_scale_g is not None:
                        record.execution.raw_scale_g = session.state.last_scale_g
                    store.save_brew_preserving_tasting(record)

            watch_summary = await session.watch_events(
                duration_s=eff_watch_s,
                stop_on_terminal_brew=True,
                stop_file=stop_file,
                silence_timeout_s=None if transport.simulated else 15.0,
                on_event=_on_live_event,
            )

            if watch_summary.end_reason == "link_lost":
                post_warnings.append(
                    {
                        "code": "W_WATCH_LINK_LOST",
                        "message": (
                            f"BLE link dropped or went silent during brew after {watch_summary.actual_duration_s}s; "
                            "machine may still be brewing. Do NOT blindly restart."
                        ),
                    }
                )

            # Snapshot completed brew state BEFORE post-brew mode restore resets brew->IDLE
            observed_state = session.state.brew
            final_reported_water = session.state.reported_water_ml
            final_scale_g = session.state.last_scale_g
            # Firmware resets 20501 weight_g to 0.0 immediately after 40513 (abort); preserve pre-abort liquid weight
            if (
                observed_state == BrewState.ABORTED
                and (final_scale_g is None or final_scale_g < 5.0)
                and watch_summary.events
            ):
                pre_abort_weights: list[float] = []
                for ev in watch_summary.events:
                    if ev.get("cmd") == spec.NOTIFY_BREW_ABANDONED:
                        break
                    if ev.get("cmd") in (spec.NOTIFY_WEIGHT_2, spec.NOTIFY_WEIGHT_ALT):
                        wt = ev.get("weight_g")
                        if wt is not None and float(wt) >= 5.0:
                            pre_abort_weights.append(float(wt))
                if pre_abort_weights:
                    final_scale_g = pre_abort_weights[-1]
            final_acked = list(session.state.acknowledged_opcodes)
            final_mode = session.state.mode
            final_ui_state = session.state.ui_state
            water_enough_at_end = session.state.water_enough

            if water_enough_at_end is False and observed_state == BrewState.COMPLETED:
                post_warnings.append(
                    {
                        "code": "W_LOW_WATER_FOR_NEXT_BREW",
                        "message": (
                            "水箱水量偏低，冲下一杯前记得顺手加水。"
                            if eff_lang == "zh"
                            else "Water tank ran low near the end of this brew; refill before starting the next cup."
                        ),
                    }
                )

            # Persist telemetry, completion status, and Brew Result Card BEFORE attempting
            # post-brew mode restore so a slow/failed 11511 can never lose or delay the cup result.
            if save_journal and record is not None:
                try:
                    remaining_events = watch_summary.events[flushed_count:]
                    if remaining_events:
                        store.append_telemetry(brew_id, remaining_events)
                        flushed_count = len(watch_summary.events)
                    record.execution.status = _brew_state_to_record_status(observed_state)
                    record.execution.watch_end_reason = watch_summary.end_reason
                    record.execution.worker_pid = None
                    record.execution.acknowledged_opcodes = final_acked
                    record.execution.initial_mode = initial_mode
                    record.execution.final_mode = final_mode
                    record.execution.final_ui_state = final_ui_state
                    record.execution.water_enough_at_end = water_enough_at_end
                    if final_reported_water is not None:
                        record.execution.reported_water_ml = final_reported_water
                    if final_scale_g is not None:
                        record.execution.raw_scale_g = final_scale_g
                    if watch_summary.brew_duration_s is not None:
                        record.execution.total_time_s = round(watch_summary.brew_duration_s)
                    elif watch_summary.actual_duration_s > 0:
                        record.execution.total_time_s = round(watch_summary.actual_duration_s)

                    svg_path, png_path = store.card_paths(brew_id)
                    telem_all = store.read_telemetry(brew_id)
                    card_info = card_service.generate_brew_card(
                        record,
                        svg_path=svg_path,
                        png_path=png_path,
                        bean=bean,
                        telemetry_events=telem_all,
                        card_copy=card_copy,
                        export_png=export_png,
                        lang=eff_lang,
                    )
                    record.summary = card_info["summary"]
                    for cw in card_info.get("warnings") or []:
                        post_warnings.append({"code": "W_CARD_EXPORT", "message": cw})
                    store.save_brew_preserving_tasting(record)
                    with contextlib.suppress(Exception):
                        store.prune_card_cache(config.max_cached_cards)
                except Exception as exc:
                    journal_saved = False
                    post_warnings.append(
                        {
                            "code": "W_JOURNAL_UPDATE_FAILED",
                            "message": f"Post-brew summary/card update failed: {exc}",
                        }
                    )
            elif not save_journal:
                from ..validation.validator import physical_recipe_hash

                _upsert_ephemeral_start(
                    lock_path,
                    brew_id=brew_id,
                    recipe_id=recipe.id,
                    recipe_hash=compiled.recipe_hash,
                    physical_hash=physical_recipe_hash(recipe),
                    bean_id=recipe.bean_id,
                    dose_g=recipe.dose_g,
                    water_ml=compiled.wire_total_ml,
                    grind_size=recipe.grinder.size if recipe.grinder.enabled else 0,
                    simulated=transport.simulated,
                    status=_brew_state_to_record_status(observed_state),
                    expected_window_s=max(240.0, float(recipe.estimated_brew_time_s) + 90.0),
                )

            target_post_mode = _compute_target_post_mode(eff_post_mode, initial_mode)
            if (
                target_post_mode is not None
                and observed_state == BrewState.COMPLETED
                and watch_summary.end_reason == "brew_completed"
                and session.transport.is_connected
                and session.state.fault_code is None
                and session.state.mode != target_post_mode
            ):
                try:
                    async with asyncio.timeout(8.0):
                        mode_res = await session.restore_mode_after_brew(target_post_mode)
                    post_brew_mode_switched = bool(mode_res.get("switched"))
                    final_mode = session.state.mode
                    final_ui_state = session.state.ui_state
                except Exception as mode_exc:
                    post_brew_mode_note = _format_mode_switch_error(target_post_mode, mode_exc)
                    post_warnings.append(
                        {"code": "W_POST_BREW_MODE_SWITCH_FAILED", "message": post_brew_mode_note}
                    )
            elif (
                eff_post_mode != "keep"
                and initial_mode == "auto"
                and final_mode == "pro"
                and observed_state != BrewState.COMPLETED
            ):
                post_brew_mode_note = "Machine was switched from auto to pro before brew and remains in pro mode because brew did not finish normally."
                post_warnings.append({"code": "W_MODE_LEFT_IN_PRO", "message": post_brew_mode_note})

            if (
                save_journal
                and record is not None
                and journal_saved
                and (
                    record.execution.final_mode != final_mode
                    or record.execution.final_ui_state != final_ui_state
                    or record.execution.post_brew_mode_note != post_brew_mode_note
                )
            ):
                with contextlib.suppress(Exception):
                    record.execution.final_mode = final_mode
                    record.execution.final_ui_state = final_ui_state
                    record.execution.post_brew_mode_note = post_brew_mode_note
                    store.save_brew_preserving_tasting(record)
        finally:
            await session.close()
            for cw in session.close_warnings:
                post_warnings.append({"code": "W_BLE_DISCONNECT", "message": cw})

    next_step_key = (
        "brew.start.next_step_sim"
        if transport.simulated
        else (
            "brew.start.next_step_completed"
            if observed_state == BrewState.COMPLETED
            else "brew.load.next_step_aborted"
            if observed_state == BrewState.ABORTED
            else "brew.load.next_step_unknown"
        )
    )
    return (
        kind,
        transport.simulated,
        {
            "brew_id": brew_id,
            "deduplicated": False,
            "state": observed_state.value,
            "observed_brew_state": observed_state.value,
            "recipe_id": recipe.id,
            "recipe_hash": compiled.recipe_hash,
            "dose_g": recipe.dose_g,
            "water_ml": compiled.wire_total_ml,
            "grind_size": recipe.grinder.size if recipe.grinder.enabled else 0,
            "estimated_duration_s": recipe.estimated_pour_time_s,
            "estimated_total_s": recipe.estimated_brew_time_s,
            "acknowledged_opcodes": final_acked,
            "start_command_sent": True,
            "brew_started": True,
            "background_watching": False,
            "journal_saved": journal_saved,
            "reported_water_ml": final_reported_water,
            "raw_scale_g": final_scale_g,
            "telemetry_event_count": len(watch_summary.events),
            "watch_end_reason": watch_summary.end_reason,
            "initial_mode": initial_mode,
            "final_mode": final_mode,
            "final_ui_state": final_ui_state,
            "water_enough_at_end": water_enough_at_end,
            "post_brew_mode": eff_post_mode,
            "post_brew_mode_switched": post_brew_mode_switched,
            "summary": card_info["summary"].model_dump(mode="json") if card_info else None,
            "text_card": card_info["text_card"] if card_info else None,
            "card_generated": card_info["card_generated"] if card_info else False,
            "card_svg_path": card_info["svg_path"] if card_info else None,
            "card_png_path": card_info["png_path"] if card_info else None,
            "warnings": post_warnings,
            "next_step": t(next_step_key, eff_lang, brew_id=brew_id),
        },
    )


async def start_brew_on_device(
    config: AppConfig,
    raw_recipe: dict[str, Any],
    *,
    raw_bean: dict[str, Any] | None = None,
    cli_transport: str | None = None,
    address: str | None = None,
    auto_switch_pro: bool | None = None,
    post_brew_mode: str | None = None,
    watch_s: float = 0.0,
    background: bool = False,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
    save_journal: bool = True,
    force_again: bool = False,
    ice_ready: bool = False,
    decision: BrewDecisionRecord | None = None,
    card_copy: str | None = None,
    export_png: bool = True,
    lang: Language | None = None,
    start_timeout_s: float = 90.0,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Opt-in remote brew start (`8002`).

    Requires ``allow_remote_start = true`` in ``XBAR_HOME/config.toml``.
    Supports foreground (waits until completion + card) or detached per-brew background
    worker (returns immediately after `8002` is confirmed, then poll `get_brew_result`).
    """
    _ensure_remote_start_allowed(config)
    eff_lang = resolve_lang(lang, config.language)
    kind = resolve_transport_name(cli_transport, config)
    eff_auto_switch = config.auto_switch_pro if auto_switch_pro is None else auto_switch_pro
    eff_post_mode = _resolve_post_brew_mode(post_brew_mode, config)

    recipe_payload = dict(raw_recipe)
    if raw_bean is not None:
        bean = journal_service.add_bean(config, raw_bean)
        recipe_payload["bean_id"] = bean.id

    if not background:
        return await _run_brew_start_in_process(
            config,
            recipe_payload,
            cli_transport=kind,
            address=address,
            auto_switch_pro=eff_auto_switch,
            post_brew_mode=eff_post_mode,
            watch_s=watch_s,
            scenario=scenario,
            replay_trace=replay_trace,
            record_trace=record_trace,
            save_journal=save_journal,
            force_again=force_again,
            ice_ready=ice_ready,
            decision=decision,
            card_copy=card_copy,
            export_png=export_png,
            lang=eff_lang,
        )

    # Pre-validate, enforce ice gate & check 15-min dedup before spawning background worker
    target_addr = address or config.device_address
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    recipe, compiled, _plan = compile_from_raw(recipe_payload, water_source=config.water_source)
    _ensure_ice_confirmed_if_needed(recipe, ice_ready=ice_ready)
    store = JournalStore(config)
    dup_resp = _check_duplicate_start(
        config,
        store,
        recipe,
        compiled,
        kind=kind,
        lock_path=lock_path,
        force_again=force_again,
        eff_lang=eff_lang,
    )
    if dup_resp is not None:
        return dup_resp

    jobs_dir = config.home_dir / ".jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    job_token = uuid.uuid4().hex[:10]
    job_file = jobs_dir / f"job_{job_token}.json"
    ready_file = jobs_dir / f"ready_{job_token}.json"

    stop_file = resolve_stop_file(lock_path)
    initiated_wall = time.time()

    job_payload = {
        "raw_recipe": recipe_payload,
        "transport": kind,
        "address": target_addr,
        "auto_switch_pro": eff_auto_switch,
        "post_brew_mode": eff_post_mode,
        "watch_s": watch_s,
        "scenario": scenario,
        "replay_trace": str(replay_trace) if replay_trace else None,
        "record_trace": str(record_trace) if record_trace else None,
        "save_journal": save_journal,
        "force_again": force_again,
        "ice_ready": ice_ready,
        "decision": decision.model_dump(mode="json") if decision is not None else None,
        "card_copy": card_copy,
        "export_png": export_png,
        "lang": eff_lang,
        "ready_file": str(ready_file),
        "initiated_at_wall": initiated_wall,
    }
    job_file.write_text(json.dumps(job_payload, ensure_ascii=False), encoding="utf-8")

    env = os.environ.copy()
    env["XBAR_HOME"] = str(config.home_dir)
    proc = subprocess.Popen(
        [sys.executable, "-m", "xbloom_barista.services.brew_worker", str(job_file)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )

    deadline = time.monotonic() + max(1.0, start_timeout_s)
    try:
        while time.monotonic() < deadline:
            if ready_file.is_file():
                result = json.loads(ready_file.read_text(encoding="utf-8"))
                with contextlib.suppress(OSError):
                    ready_file.unlink()
                if result.get("ok"):
                    data = result["data"]
                    data["worker_pid"] = proc.pid
                    return kind, kind != "ble", data
                err = result.get("error") or {}
                code_str = err.get("code") or ErrorCode.E_INTERNAL.value
                try:
                    code_enum = ErrorCode(code_str)
                except ValueError:
                    code_enum = ErrorCode.E_INTERNAL
                raise XBarError(
                    code_enum,
                    err.get("message") or "Background brew worker failed before start.",
                    exit_code=ExitCode(result.get("exit_code", int(ExitCode.INTERNAL_ERROR))),
                    hint=err.get("hint"),
                    details=err.get("details") or {},
                    retryable=bool(err.get("retryable", False)),
                )
            if proc.poll() is not None:
                raise XBarError(
                    ErrorCode.E_INTERNAL,
                    f"Background brew worker exited unexpectedly (code={proc.returncode}) before confirming start.",
                    exit_code=ExitCode.INTERNAL_ERROR,
                )
            await asyncio.sleep(0.1)
    finally:
        with contextlib.suppress(OSError):
            if ready_file.is_file():
                ready_file.unlink()

    # Timed out waiting for worker: immediately write stop_file so worker aborts before 8002
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    stop_file.write_text(
        json.dumps(
            {
                "request_id": f"timeout_{job_token}",
                "reason": "parent_start_timeout",
                "requested_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    raise XBarError(
        ErrorCode.E_COMMAND_TIMEOUT,
        (
            f"Timed out after {start_timeout_s:.0f}s waiting for background brew worker to confirm 8002; "
            "wrote stop signal to prevent late auto-start."
        ),
        exit_code=ExitCode.STATE_UNKNOWN,
        hint="Check xBloom Studio display and run `xbar journal list --json` before retrying.",
        retryable=False,
        details={"stop_signal_sent": True, "brew_may_be_running": True},
    )


async def get_brew_result(
    config: AppConfig,
    brew_id: str,
    *,
    wait_s: float = 0.0,
    render_card: bool = True,
    export_png: bool = True,
    card_copy: str | None = None,
    confirm_finished: bool = False,
    lang: Language | None = None,
) -> dict[str, Any]:
    """Query brew progress or final BrewSummary + shareable SVG/PNG card."""
    eff_lang = resolve_lang(lang, config.language)
    store = JournalStore(config)
    deadline = time.monotonic() + max(0.0, wait_s)
    boot_time = _system_boot_time_utc()

    def _record_is_in_progress(rec: BrewRecord) -> bool:
        if rec.execution.watch_end_reason is not None:
            return False
        if rec.execution.worker_pid is not None and _is_pid_alive(rec.execution.worker_pid):
            return True
        if rec.execution.status in ("brewing", "paused"):
            if rec.execution.worker_pid is not None:
                return False
            lp = resolve_lock_path(config.home_dir, rec.execution.transport, config.device_address)
            return _is_lock_held(lp)
        return False

    while True:
        record = reconcile_stale_brew_record(
            config, store, store.get_brew(brew_id), boot_time=boot_time
        )
        in_progress = _record_is_in_progress(record)
        if not in_progress or time.monotonic() >= deadline:
            break
        await asyncio.sleep(0.4)

    result_warnings: list[dict[str, str]] = []
    if confirm_finished:
        if _record_is_in_progress(record):
            result_warnings.append(
                {
                    "code": "W_CONFIRM_FINISHED_IGNORED_ACTIVE",
                    "message": (
                        f"Ignored --confirm-finished for brew '{record.id}' because its watch worker "
                        "is still actively running."
                    ),
                }
            )
        elif record.execution.status in ("unknown", "brewing", "paused"):
            record.execution.status = "completed"
            record.execution.user_confirmed_finished = True
            if record.execution.watch_end_reason is None:
                record.execution.watch_end_reason = "user_confirmed_finished"
            record.execution.worker_pid = None
            store.save_brew_preserving_tasting(record)

    bean: Bean | None = None
    if record.bean_id:
        with contextlib.suppress(XBarError):
            bean = store.get_bean(record.bean_id)

    if card_copy is not None and card_copy != record.card_copy:
        record.card_copy = card_copy

    telemetry_events = store.read_telemetry(brew_id)
    in_progress = _record_is_in_progress(record)
    if in_progress:
        summary = card_service.build_brew_summary(
            record,
            bean=bean,
            telemetry_events=telemetry_events,
            card_copy=card_copy,
            lang=eff_lang,
        )
        created = record.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        elapsed_s = max(0.0, (datetime.now(UTC) - created).total_seconds())
        est_total = summary.estimated_total_s or summary.estimated_duration_s or 200
        est_rem = max(0, round(est_total - elapsed_s))
        return {
            "brew_id": record.id,
            "status": record.execution.status,
            "in_progress": True,
            "simulated": record.execution.simulated,
            "transport": record.execution.transport,
            "bean_name": summary.bean_name,
            "method_name": summary.method_name,
            "reported_water_ml": record.execution.reported_water_ml,
            "planned_water_ml": summary.planned_water_ml,
            "raw_scale_g": record.execution.raw_scale_g,
            "estimated_duration_s": summary.estimated_duration_s,
            "estimated_total_s": summary.estimated_total_s,
            "estimated_remaining_s": est_rem,
            "card_generated": False,
            "card_svg_path": None,
            "card_png_path": None,
            "warnings": result_warnings,
        }

    svg_path, png_path = store.card_paths(brew_id)
    next_cup_warnings: list[dict[str, str]] = []
    if record.execution.water_enough_at_end is False and record.execution.status == "completed":
        next_cup_warnings.append(
            {
                "code": "W_LOW_WATER_FOR_NEXT_BREW",
                "message": (
                    "水箱水量偏低，冲下一杯前记得顺手加水。"
                    if eff_lang == "zh"
                    else "Water tank ran low near the end of this brew; refill before starting the next cup."
                ),
            }
        )
    if render_card:
        card_info = card_service.generate_brew_card(
            record,
            svg_path=svg_path,
            png_path=png_path,
            bean=bean,
            telemetry_events=telemetry_events,
            card_copy=card_copy,
            export_png=export_png,
            lang=eff_lang,
        )
        record.summary = card_info["summary"]
        store.save_brew(record)
        with contextlib.suppress(Exception):
            store.prune_card_cache(config.max_cached_cards)
        return {
            "brew_id": record.id,
            "status": record.execution.status,
            "in_progress": False,
            "simulated": record.execution.simulated,
            "transport": record.execution.transport,
            "watch_end_reason": record.execution.watch_end_reason,
            "user_confirmed_finished": record.execution.user_confirmed_finished,
            "initial_mode": record.execution.initial_mode,
            "final_mode": record.execution.final_mode,
            "final_ui_state": record.execution.final_ui_state,
            "water_enough_at_end": record.execution.water_enough_at_end,
            "reported_water_ml": record.execution.reported_water_ml,
            "raw_scale_g": record.execution.raw_scale_g,
            "summary": card_info["summary"].model_dump(mode="json"),
            "text_card": card_info["text_card"],
            "card_generated": card_info["card_generated"],
            "share_recommended": card_info.get("share_recommended", False),
            "skipped_reason": card_info["skipped_reason"],
            "card_svg_path": card_info["svg_path"],
            "card_png_path": card_info["png_path"],
            "png_backend": card_info["png_backend"],
            "warnings": [
                *result_warnings,
                *next_cup_warnings,
                *(
                    [
                        {
                            "code": "W_POST_BREW_MODE_SWITCH_FAILED",
                            "message": record.execution.post_brew_mode_note,
                        }
                    ]
                    if record.execution.post_brew_mode_note
                    else []
                ),
                *[
                    {"code": "W_CARD_EXPORT", "message": w}
                    for w in (card_info.get("warnings") or [])
                ],
            ],
        }

    summary = card_service.build_brew_summary(
        record,
        bean=bean,
        telemetry_events=telemetry_events,
        card_copy=card_copy,
        lang=eff_lang,
    )
    record.summary = summary
    store.save_brew(record)
    return {
        "brew_id": record.id,
        "status": record.execution.status,
        "in_progress": False,
        "simulated": record.execution.simulated,
        "transport": record.execution.transport,
        "watch_end_reason": record.execution.watch_end_reason,
        "user_confirmed_finished": record.execution.user_confirmed_finished,
        "initial_mode": record.execution.initial_mode,
        "final_mode": record.execution.final_mode,
        "final_ui_state": record.execution.final_ui_state,
        "water_enough_at_end": record.execution.water_enough_at_end,
        "reported_water_ml": record.execution.reported_water_ml,
        "raw_scale_g": record.execution.raw_scale_g,
        "summary": summary.model_dump(mode="json"),
        "text_card": card_service.render_brew_card_text(
            summary, created_at=record.created_at, lang=eff_lang
        ),
        "card_generated": False,
        "share_recommended": False,
        "card_svg_path": summary.card_svg_path,
        "card_png_path": summary.card_png_path,
        "warnings": [
            *result_warnings,
            *next_cup_warnings,
            *(
                [
                    {
                        "code": "W_POST_BREW_MODE_SWITCH_FAILED",
                        "message": record.execution.post_brew_mode_note,
                    }
                ]
                if record.execution.post_brew_mode_note
                else []
            ),
        ],
    }


def render_journal_card(
    config: AppConfig,
    brew_id: str,
    *,
    output_svg: Path | None = None,
    export_png: bool = True,
    keep_svg: bool | None = None,
    embed_html: bool = False,
    card_copy: str | None = None,
    lang: Language | None = None,
) -> dict[str, Any]:
    """Synchronously generate/re-render the Brew Result Card (PNG, SVG fallback, or inline embed HTML)."""
    eff_lang = resolve_lang(lang, config.language)
    store = JournalStore(config)
    record = store.get_brew(brew_id)
    bean: Bean | None = None
    if record.bean_id:
        with contextlib.suppress(XBarError):
            bean = store.get_bean(record.bean_id)
    if card_copy is not None:
        record.card_copy = card_copy

    telemetry_events = store.read_telemetry(brew_id)
    if embed_html:
        summary = card_service.build_brew_summary(
            record,
            bean=bean,
            telemetry_events=telemetry_events,
            card_copy=card_copy,
            lang=eff_lang,
        )
        text_card = card_service.render_brew_card_text(
            summary, created_at=record.created_at, lang=eff_lang
        )
        if summary.status in ("aborted", "failed"):
            return {
                "brew_id": record.id,
                "status": record.execution.status,
                "simulated": record.execution.simulated,
                "summary": summary.model_dump(mode="json"),
                "text_card": text_card,
                "card_generated": False,
                "skipped_reason": f"brew_{summary.status}",
                "embed_html": None,
                "output_path": None,
                "card_png_path": None,
                "warnings": [],
            }
        html_doc = card_service.render_brew_card_embed_html(
            summary, created_at=record.created_at, lang=eff_lang
        )
        if output_svg is not None:
            output_svg.parent.mkdir(parents=True, exist_ok=True)
            output_svg.write_text(html_doc, encoding="utf-8")
        return {
            "brew_id": record.id,
            "status": record.execution.status,
            "simulated": record.execution.simulated,
            "summary": summary.model_dump(mode="json"),
            "text_card": text_card,
            "card_generated": True,
            "skipped_reason": None,
            "embed_html": html_doc,
            "output_path": str(output_svg) if output_svg is not None else None,
            "card_png_path": summary.card_png_path,
            "warnings": [],
        }

    default_svg, default_png = store.card_paths(brew_id)
    if output_svg is None:
        svg_path, png_path = default_svg, default_png
    elif output_svg.suffix.lower() == ".png":
        png_path = output_svg
        svg_path = output_svg.with_suffix(".svg")
    else:
        svg_path = output_svg
        png_path = output_svg.with_suffix(".png")
    eff_keep_svg = (
        keep_svg
        if keep_svg is not None
        else bool(output_svg is not None and output_svg.suffix.lower() == ".svg")
    )
    card_info = card_service.generate_brew_card(
        record,
        svg_path=svg_path,
        png_path=png_path,
        bean=bean,
        telemetry_events=telemetry_events,
        card_copy=card_copy,
        export_png=export_png,
        keep_svg=eff_keep_svg,
        lang=eff_lang,
    )
    record.summary = card_info["summary"]
    store.save_brew(record)
    if output_svg is None:
        with contextlib.suppress(Exception):
            store.prune_card_cache(config.max_cached_cards)
    return {
        "brew_id": record.id,
        "status": record.execution.status,
        "simulated": record.execution.simulated,
        "summary": card_info["summary"].model_dump(mode="json"),
        "text_card": card_info["text_card"],
        "card_generated": card_info["card_generated"],
        "skipped_reason": card_info["skipped_reason"],
        "card_svg_path": card_info["svg_path"],
        "card_png_path": card_info["png_path"],
        "png_backend": card_info["png_backend"],
        "warnings": [
            {"code": "W_CARD_EXPORT", "message": w} for w in (card_info.get("warnings") or [])
        ],
    }


async def stop_active_brew(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
    record_trace: Path | None = None,
    signal_timeout_s: float = 8.0,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Stop an active brew whether or not another watch/worker process holds the device lock.

    Never fakes success: waits for the active session to write a verified stop result
    with matching request_id; raises loudly if stop fails or times out.
    """
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    stop_file = resolve_stop_file(lock_path)
    stop_result_file = resolve_stop_result_file(lock_path)

    if _is_lock_held(lock_path):
        req_id = f"stop_{uuid.uuid4().hex[:10]}"
        with contextlib.suppress(OSError):
            stop_result_file.unlink()
        stop_file.parent.mkdir(parents=True, exist_ok=True)
        stop_file.write_text(
            json.dumps(
                {"request_id": req_id, "requested_at": datetime.now(UTC).isoformat()},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        deadline = time.monotonic() + max(0.5, signal_timeout_s)
        while time.monotonic() < deadline:
            if stop_result_file.is_file():
                try:
                    res = json.loads(stop_result_file.read_text(encoding="utf-8"))
                except Exception:
                    res = None
                if isinstance(res, dict) and res.get("request_id") == req_id:
                    with contextlib.suppress(OSError):
                        stop_result_file.unlink()
                    if res.get("ok"):
                        return (
                            kind,
                            kind != "ble",
                            {
                                "state": res.get("state") or "ABORTED",
                                "cancelled": True,
                                "mode": "active_watch_signal",
                                "stop_signal_sent": True,
                                "acknowledged": True,
                                "opcode_sent": res.get("opcode_sent") or spec.CMD_BREW_STOP,
                            },
                        )
                    raise XBarError(
                        ErrorCode.E_COMMAND_TIMEOUT,
                        (
                            f"Active brew stop FAILED on machine: {res.get('error') or 'unknown error'}. "
                            "STOP IMMEDIATELY ON xBloom Studio!"
                        ),
                        exit_code=ExitCode.STATE_UNKNOWN,
                        hint="If water is flowing: power off xBloom Studio immediately. If NOT pouring: do NOT press the dial or ▶ — inspect the display first, or retry `xbar brew stop`.",
                        retryable=True,
                        details={
                            "mode": "active_watch_signal",
                            "stop_signal_sent": True,
                            "acknowledged": False,
                            "cancelled": False,
                            "worker_error": res.get("error"),
                        },
                    )
            if not _is_lock_held(lock_path) and not stop_result_file.is_file():
                # Active worker released lock before writing result; fall through to direct BLE cancel
                with contextlib.suppress(OSError):
                    stop_file.unlink()
                break
            await asyncio.sleep(0.1)
        else:
            raise XBarError(
                ErrorCode.E_COMMAND_TIMEOUT,
                (
                    f"Timed out after {signal_timeout_s:.1f}s waiting for active brew session to confirm stop! "
                    "Machine may STILL BE POURING — STOP IMMEDIATELY ON xBloom Studio!"
                ),
                exit_code=ExitCode.STATE_UNKNOWN,
                hint="If water is flowing: power off xBloom Studio immediately. If NOT pouring: do NOT press the dial or ▶ — inspect the display first.",
                retryable=True,
                details={
                    "mode": "active_watch_signal",
                    "stop_signal_sent": True,
                    "acknowledged": False,
                    "cancelled": False,
                },
            )

    return await cancel_device_brew(
        config,
        cli_transport=kind,
        address=target_addr,
        scenario=scenario,
        record_trace=record_trace,
    )


async def cancel_device_brew(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
    record_trace: Path | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    with device_mutex(lock_path):
        session = DeviceSession(
            transport, command_timeout_s=config.command_timeout_s, trace_recorder=recorder
        )
        try:
            await session.connect_and_handshake(address=target_addr)
            opcode = await session.cancel_brew()
            return (
                kind,
                transport.simulated,
                {
                    "state": session.state.brew.value,
                    "ui_state": session.state.ui_state,
                    "cancelled": True,
                    "opcode_sent": opcode,
                },
            )
        finally:
            await session.close()


def _load_manifest_and_recipes(
    manifest_path: Path,
    *,
    water_source: str,
    lang: Language = "zh",
) -> tuple[SlotManifest, dict[SlotName, Recipe], CommandPlan]:
    if not manifest_path.is_file():
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Preset manifest not found: {manifest_path}",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )
    raw_manifest = parse_recipe_text(manifest_path.read_text(encoding="utf-8"))
    manifest = SlotManifest.model_validate(raw_manifest)

    slot_recipes: dict[SlotName, Recipe] = {}
    frames: list[bytes] = []
    frame_specs: list[FrameSpec] = []
    recipe_ids: list[str] = []

    for idx, slot_name in enumerate(spec.SLOT_NAMES):
        entry = manifest.slots[slot_name]
        rpath = Path(entry.recipe_path)
        if not rpath.is_absolute():
            rpath = (manifest_path.parent / rpath).resolve()
        if not rpath.is_file():
            raise XBarError(
                ErrorCode.E_NOT_FOUND,
                f"Slot {slot_name} recipe file not found: {rpath}",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        raw_recipe = parse_recipe_text(rpath.read_text(encoding="utf-8"))
        recipe = Recipe.model_validate(raw_recipe)
        compile_recipe(recipe, water_source=water_source)  # type: ignore[arg-type]
        slot_recipes[slot_name] = recipe
        recipe_ids.append(recipe.id)

        raw_frame = xbloom_adapter.build_slot_write_frame(slot_name, recipe, scale_on=entry.scale)
        # Independent L4 verification of slot index, scale flag, and embedded recipe blob
        verify_slot_frame_matches_recipe(raw_frame, slot_name, recipe, scale_on=entry.scale)
        pf = inspector.parse_frame(raw_frame)
        frames.append(raw_frame)
        frame_specs.append(
            FrameSpec(
                index=idx,
                opcode=pf.opcode,
                name=pf.opcode_name,
                frame_type=pf.frame_type,
                length=len(raw_frame),
                hex=raw_frame.hex(),
                summary=f"Slot {slot_name}: {recipe.id} ({recipe.dose_g}g / {recipe.total_pour_water_ml}mL, scale={entry.scale})",
            )
        )

    inspector.assert_safe_frames(
        frames,
        allowed_opcodes=spec.ALLOWED_PRESET_OPCODES,
        operation="preset_sync",
    )
    plan_hash = (
        "sha256:"
        + hashlib.sha256("|".join(f.hex for f in frame_specs).encode("ascii")).hexdigest()[:16]
    )
    plan = CommandPlan(
        operation="preset_sync",
        plan_hash=plan_hash,
        recipe_ids=recipe_ids,
        frames=frame_specs,
        contains_start_opcode=False,
        risk_level="medium",
        notes=[
            t("preset.note_three_slot", lang),
            t("preset.note_overwrite", lang),
        ],
    )
    return manifest, slot_recipes, plan


def plan_preset_sync(
    config: AppConfig, manifest_path: Path, *, lang: Language | None = None
) -> dict[str, Any]:
    eff_lang = resolve_lang(lang, config.language)
    manifest, slot_recipes, plan = _load_manifest_and_recipes(
        manifest_path, water_source=config.water_source, lang=eff_lang
    )
    return {
        "plan": plan.model_dump(mode="json"),
        "slots": {
            s: {
                "recipe_id": slot_recipes[s].id,
                "name": slot_recipes[s].localized_name(eff_lang),
                "dose_g": slot_recipes[s].dose_g,
                "water_ml": slot_recipes[s].total_pour_water_ml,
                "scale": manifest.slots[s].scale,
            }
            for s in spec.SLOT_NAMES
        },
    }


async def sync_presets_to_device(
    config: AppConfig,
    manifest_path: Path,
    *,
    confirm_plan_hash: str | None,
    cli_transport: str | None = None,
    address: str | None = None,
    auto_switch_pro: bool | None = None,
    scenario: str | None = None,
    record_trace: Path | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    eff_auto_switch = config.auto_switch_pro if auto_switch_pro is None else auto_switch_pro
    manifest, slot_recipes, plan = _load_manifest_and_recipes(
        manifest_path, water_source=config.water_source
    )
    if confirm_plan_hash != plan.plan_hash:
        raise XBarError(
            ErrorCode.E_SAFETY_POLICY,
            "Preset sync requires explicit confirmation of the computed 3-slot plan_hash.",
            exit_code=ExitCode.SAFETY_REJECTED,
            hint=f"Run `xbar preset plan {manifest_path}` first, then pass `--confirm {plan.plan_hash}`.",
            details={"expected_plan_hash": plan.plan_hash},
        )

    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario)
    recorder = TraceRecorder(record_trace) if record_trace else None
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    warnings: list[dict[str, Any]] = []

    with device_mutex(lock_path):
        session = DeviceSession(
            transport, command_timeout_s=config.command_timeout_s, trace_recorder=recorder
        )
        try:
            await session.connect_and_handshake(address=target_addr)
            acked = await session.sync_presets(
                manifest,
                slot_recipes,
                plan=plan,
                config_water_source=config.water_source,
                auto_switch_pro=eff_auto_switch,
            )
        finally:
            await session.close()
            for cw in session.close_warnings:
                warnings.append({"code": "W_BLE_DISCONNECT", "message": cw})

    snapshot = {
        "synced_at": datetime.now(UTC).isoformat(),
        "transport": kind,
        "simulated": transport.simulated,
        "plan_hash": plan.plan_hash,
        "slots": {
            s: {
                "recipe_id": slot_recipes[s].id,
                "name": slot_recipes[s].name,
                "scale": manifest.slots[s].scale,
            }
            for s in spec.SLOT_NAMES
        },
    }
    snapshot_saved = False
    if not transport.simulated:
        try:
            JournalStore(config).save_preset_snapshot(snapshot)
            snapshot_saved = True
        except Exception as exc:
            warnings.append(
                {
                    "code": "W_PRESET_SNAPSHOT_FAILED",
                    "message": f"All 3 preset slots synced to hardware, but saving local snapshot failed: {exc}",
                }
            )
    return (
        kind,
        transport.simulated,
        {
            "synced_slots": list(spec.SLOT_NAMES),
            "acknowledged_opcodes": acked,
            "snapshot": snapshot,
            "snapshot_saved": snapshot_saved,
            "warnings": warnings,
        },
    )
