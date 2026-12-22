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
from ..device.session import DeviceSession, device_mutex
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
from ..validation.validator import compile_recipe, parse_recipe_text
from .recipe_service import compile_from_raw


def run_doctor(config: AppConfig, *, lang: Language | None = None) -> dict[str, Any]:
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
    return {
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "home_dir": str(config.home_dir),
        "home_writable": home_writable,
        "config_file_exists": config.config_file.is_file(),
        "default_transport": config.default_transport,
        "water_source": config.water_source,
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
        return BleakTransport()
    raise XBarError(
        ErrorCode.E_STORAGE,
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
    transport = make_transport(kind, scenario=scenario, replay_trace=replay_trace)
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
    transport = make_transport(kind, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    with device_mutex(config.lock_file):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            dev = await session.connect_and_handshake(address=address or config.device_address)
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
                    "firmware_version": st.fw_version,
                    "mode": st.mode,
                    "water_enough": st.water_enough,
                    "water_source": st.water_source,
                    "grind_size_current": st.grind_size_current,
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
    transport = make_transport(kind, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    events: list[dict[str, Any]] = []
    with device_mutex(config.lock_file):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            dev = await session.connect_and_handshake(address=address or config.device_address)
            async for ev in session.watch_events(duration_s=duration_s):
                events.append(ev)
            st = session.state
            return (
                kind,
                transport.simulated,
                {
                    "device": {"name": dev.name, "address": dev.address, "rssi": dev.rssi},
                    "duration_s": duration_s,
                    "mode": st.mode,
                    "firmware_version": st.fw_version,
                    "water_enough": st.water_enough,
                    "grind_size_current": st.grind_size_current,
                    "event_count": len(events),
                    "events": events,
                    "trace_path": str(record_trace) if record_trace else None,
                },
            )
        finally:
            await session.close()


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

    Guarantees CMD_EXECUTE (8002) is NEVER sent.
    """
    eff_lang = resolve_lang(lang, config.language)
    kind = resolve_transport_name(cli_transport, config)
    recipe, compiled, plan = compile_from_raw(raw_recipe, water_source=config.water_source)
    assert not plan.contains_start_opcode

    transport = make_transport(kind, scenario=scenario, replay_trace=replay_trace)
    recorder = TraceRecorder(record_trace) if record_trace else None
    telemetry_events: list[dict[str, Any]] = []

    with device_mutex(config.lock_file):
        session = DeviceSession(
            transport,
            command_timeout_s=config.command_timeout_s,
            trace_recorder=recorder,
        )
        try:
            await session.connect_and_handshake(address=address or config.device_address)
            outcome = await session.load_recipe(
                recipe,
                compiled,
                auto_switch_pro=auto_switch_pro,
                verify_grind_readback=True,
            )
            if watch_s > 0:
                async for ev in session.watch_events(duration_s=watch_s):
                    telemetry_events.append(ev)
        finally:
            await session.close()

    brew_id: str | None = None
    if save_journal:
        store = JournalStore(config)
        brew_id = generate_ulid("brew")
        days_off_roast: int | None = None
        if recipe.bean_id:
            try:
                bean = store.get_bean(recipe.bean_id)
                days_off_roast = bean.days_off_roast()
            except XBarError:
                pass
        store.save_recipe(recipe)
        status_map = {
            "ARMED": "armed",
            "COMPLETED": "completed",
            "ABORTED": "aborted",
        }
        exec_status = status_map.get(outcome.brew_state.value, "armed")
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
                status=exec_status,  # type: ignore[arg-type]
                firmware_version=outcome.state.fw_version,
                device_serial=outcome.state.serial,
                acknowledged_opcodes=outcome.acknowledged_opcodes,
                readback_grind=outcome.readback_grind,
                planned_water_ml=compiled.wire_total_ml,
                start_command_sent=False,
            ),
        )
        store.save_brew(record)
        if telemetry_events:
            store.append_telemetry(brew_id, telemetry_events)

    return (
        kind,
        transport.simulated,
        {
            "brew_id": brew_id,
            "state": outcome.brew_state.value,
            "recipe_id": recipe.id,
            "recipe_hash": compiled.recipe_hash,
            "plan_hash": plan.plan_hash,
            "dose_g": recipe.dose_g,
            "water_ml": compiled.wire_total_ml,
            "ratio_byte": compiled.ratio_byte,
            "grind_size": recipe.grinder.size if recipe.grinder.enabled else 0,
            "readback_grind": outcome.readback_grind,
            "commit_gate": "passed" if compiled.commit_gate_passed else "failed",
            "acknowledged_opcodes": outcome.acknowledged_opcodes,
            "start_command_sent": False,
            "brew_started": False,
            "telemetry_event_count": len(telemetry_events),
            "next_step": t("brew.load.next_step", eff_lang),
        },
    )


async def cancel_device_brew(
    config: AppConfig,
    *,
    cli_transport: str | None = None,
    address: str | None = None,
    scenario: str | None = None,
) -> tuple[TransportKind, bool, dict[str, Any]]:
    kind = resolve_transport_name(cli_transport, config)
    transport = make_transport(kind, scenario=scenario)
    with device_mutex(config.lock_file):
        session = DeviceSession(transport, command_timeout_s=config.command_timeout_s)
        try:
            await session.connect_and_handshake(address=address or config.device_address)
            await session.cancel_brew()
            return kind, transport.simulated, {"state": session.state.brew.value, "cancelled": True}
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
    transport = make_transport(kind, scenario=scenario)
    with device_mutex(config.lock_file):
        session = DeviceSession(transport, command_timeout_s=config.command_timeout_s)
        try:
            await session.connect_and_handshake(address=address or config.device_address)
            acked = await session.sync_presets(
                manifest, slot_recipes, auto_switch_pro=auto_switch_pro
            )
        finally:
            await session.close()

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
    if not transport.simulated:
        JournalStore(config).save_preset_snapshot(snapshot)
    return kind, transport.simulated, {"acknowledged_opcodes": acked, "snapshot": snapshot}
