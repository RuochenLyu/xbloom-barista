"""Device diagnostics, BLE session orchestration, arm-only brew loading, and 3-slot presets."""

from __future__ import annotations

import hashlib
import importlib.util
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import AppConfig, TransportKind, resolve_transport_name
from ..device.session import DeviceSession, WatchSummary, device_mutex, resolve_lock_path
from ..device.state_machine import BrewState
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import (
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
        "extras": {
            "bleak": bleak_installed,
            "aiohttp": aiohttp_installed,
            "mcp": mcp_installed,
        },
        "hardware_capabilities": spec.HARDWARE_CAPABILITIES,
        "unverified_hardware_count": len(unverified),
        "notes": [
            t("doctor.note_default_sim", eff_lang),
            t("doctor.note_no_remote_start", eff_lang),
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
                    "activity": st.activity,
                    "fault_code": st.fault_code,
                    "capabilities": transport.capabilities().__dict__,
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


def _next_step_message(*, simulated: bool, observed_state: BrewState, lang: Language) -> str:
    if simulated:
        return t("brew.load.next_step_sim", lang)
    if observed_state == BrewState.COMPLETED:
        return t("brew.load.next_step_completed", lang)
    if observed_state == BrewState.ABORTED:
        return t("brew.load.next_step_aborted", lang)
    if observed_state in (BrewState.BREWING, BrewState.PAUSED):
        return t("brew.load.next_step_brewing", lang)
    if observed_state == BrewState.ARMED:
        return t("brew.load.next_step", lang)
    return t("brew.load.next_step_unknown", lang)


async def load_recipe_to_device(
    config: AppConfig,
    raw_recipe: dict[str, Any],
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    auto_switch_pro: bool = False,
    watch_s: float = 0.0,
    scenario: str | None = None,
    replay_trace: Path | None = None,
    record_trace: Path | None = None,
    save_journal: bool = True,
    lang: Language | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    """Validate, compile, and load an arm-only recipe onto xBloom Studio.

    Guarantees CMD_EXECUTE (8002) is NEVER sent. Separates hardware outcome from
    post-load journal persistence so a storage error never falsely reports ok=False
    when the machine is already armed.
    """
    eff_lang = resolve_lang(lang, config.language)
    kind = resolve_transport_name(cli_transport, config)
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
    watch_summary = WatchSummary()
    brew_id: str | None = None
    journal_saved = False
    store: JournalStore | None = None
    record: BrewRecord | None = None

    with device_mutex(lock_path):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            await session.connect_and_handshake(address=target_addr)
            outcome = await session.load_recipe(
                recipe,
                compiled,
                plan=plan,
                config_water_source=config.water_source,
                auto_switch_pro=auto_switch_pro,
                verify_grind_readback=True,
            )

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
                        ),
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

            # Optional live telemetry watch
            if watch_s > 0:
                watch_summary = await session.watch_events(duration_s=watch_s)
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

            # Snapshot final observed state BEFORE close() resets link/brew state
            observed_state = session.state.brew
            final_reported_water = session.state.reported_water_ml
            final_scale_g = session.state.last_scale_g
        finally:
            await session.close()
            for cw in session.close_warnings:
                post_warnings.append({"code": "W_BLE_DISCONNECT", "message": cw})

    # Update brew record with final watch telemetry snapshot
    if save_journal and store is not None and record is not None and brew_id is not None:
        try:
            record.execution.status = _brew_state_to_record_status(observed_state)
            if final_reported_water is not None:
                record.execution.reported_water_ml = final_reported_water
            if final_scale_g is not None:
                record.execution.raw_scale_g = final_scale_g
            if watch_s > 0 and watch_summary.actual_duration_s > 0:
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

    brew_started = observed_state in (
        BrewState.BREWING,
        BrewState.PAUSED,
        BrewState.COMPLETED,
        BrewState.ABORTED,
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
            "commit_gate": "passed" if compiled.commit_gate_passed else "failed",
            "acknowledged_opcodes": outcome.acknowledged_opcodes,
            "start_command_sent": False,
            "brew_started": brew_started,
            "journal_saved": journal_saved,
            "reported_water_ml": final_reported_water,
            "raw_scale_g": final_scale_g,
            "telemetry_event_count": len(watch_summary.events),
            "watch_end_reason": watch_summary.end_reason if watch_s > 0 else None,
            "warnings": post_warnings,
            "next_step": _next_step_message(
                simulated=transport.simulated,
                observed_state=observed_state,
                lang=eff_lang,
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


async def cancel_device_brew(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    kind = resolve_transport_name(cli_transport, config)
    target_addr = address or config.device_address
    transport = make_transport(kind, config=config, scenario=scenario)
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    with device_mutex(lock_path):
        session = DeviceSession(transport, command_timeout_s=config.command_timeout_s)
        try:
            await session.connect_and_handshake(address=target_addr)
            opcode = await session.cancel_brew()
            return (
                kind,
                transport.simulated,
                {
                    "state": session.state.brew.value,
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
    auto_switch_pro: bool = False,
    scenario: str | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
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
    lock_path = resolve_lock_path(config.home_dir, kind, target_addr)
    warnings: list[dict[str, Any]] = []

    with device_mutex(lock_path):
        session = DeviceSession(transport, command_timeout_s=config.command_timeout_s)
        try:
            await session.connect_and_handshake(address=target_addr)
            acked = await session.sync_presets(
                manifest,
                slot_recipes,
                plan=plan,
                config_water_source=config.water_source,
                auto_switch_pro=auto_switch_pro,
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
