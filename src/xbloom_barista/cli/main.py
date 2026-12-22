"""`xbar` CLI — safety-first, agent-friendly command interface for xBloom Studio.

Design rules:
  - With `--json`, stdout ALWAYS emits exactly one valid JSON envelope (`schema_version: "1.0"`).
  - Every device/brew response explicitly includes `transport` and `simulated` so an AI
    agent can never confuse a simulated run with a real hardware push.
  - `brew load` is strictly arm-only. There is NO `--start` flag and NO `brew start` in v0.1.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

import typer
import yaml
from rich.console import Console
from rich.table import Table

from ..config import load_config
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe, TastingBalance
from ..knowledge_base.loader import KnowledgeBase
from ..services import brew_service, community_service, journal_service, recipe_service
from ..storage.journal import JournalStore

app = typer.Typer(
    name="xbar",
    help="xBloom AI Barista CLI: recipe validator, BLE arm-only controller, knowledge base, and brew journal.",
    no_args_is_help=True,
)
device_app = typer.Typer(help="Discover and inspect xBloom Studio over BLE or simulator.")
recipe_app = typer.Typer(help="Validate, normalize, compile, scale, and diff recipes.")
brew_app = typer.Typer(
    help="Plan, arm/load, and cancel brews (physical start confirmation required)."
)
preset_app = typer.Typer(help="Plan and sync full 3-slot (A/B/C) dial preset manifests.")
bean_app = typer.Typer(help="Manage personal coffee bean catalog in XBAR_HOME.")
journal_app = typer.Typer(help="Inspect brews and record tasting feedback.")
kb_app = typer.Typer(help="Query Git-tracked xBloom Studio coffee knowledge base.")
community_app = typer.Typer(help="Search xBloom's public community recipe hub (optional network).")
data_app = typer.Typer(help="Initialize or reindex personal data under XBAR_HOME.")

app.add_typer(device_app, name="device")
app.add_typer(recipe_app, name="recipe")
app.add_typer(brew_app, name="brew")
app.add_typer(preset_app, name="preset")
app.add_typer(bean_app, name="bean")
app.add_typer(journal_app, name="journal")
app.add_typer(kb_app, name="kb")
app.add_typer(community_app, name="community")
app.add_typer(data_app, name="data")

console = Console(stderr=False)
err_console = Console(stderr=True)


def _emit(
    *,
    command: str,
    ok: bool,
    as_json: bool,
    data: Any = None,
    transport: str | None = None,
    simulated: bool | None = None,
    warnings: list[Any] | None = None,
    errors: list[Any] | None = None,
    human_summary: str | None = None,
    exit_code: int = ExitCode.OK,
) -> None:
    envelope: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": ok,
        "command": command,
        "request_id": f"req_{uuid.uuid4().hex[:8]}",
        "data": data,
        "warnings": warnings or [],
        "errors": errors or [],
    }
    if transport is not None:
        envelope["transport"] = transport
    if simulated is not None:
        envelope["simulated"] = simulated

    if as_json:
        sys.stdout.write(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n")
    else:
        if human_summary:
            console.print(human_summary)
        elif ok:
            console.print_json(json.dumps(data, ensure_ascii=False))
        else:
            for e in errors or []:
                err_console.print(f"[red][{e.get('code', 'ERROR')}][/red] {e.get('message')}")
                if e.get("hint"):
                    err_console.print(f"  [yellow]Hint:[/yellow] {e['hint']}")
    if exit_code != ExitCode.OK:
        raise typer.Exit(code=int(exit_code))


def _handle_error(
    command: str, exc: Exception, *, as_json: bool, transport: str | None = None
) -> None:
    if isinstance(exc, typer.Exit):
        raise exc
    if isinstance(exc, XBarError):
        _emit(
            command=command,
            ok=False,
            as_json=as_json,
            transport=transport,
            errors=[exc.to_dict()],
            exit_code=exc.exit_code,
        )
    _emit(
        command=command,
        ok=False,
        as_json=as_json,
        transport=transport,
        errors=[{"code": ErrorCode.E_INTERNAL.value, "message": str(exc), "retryable": False}],
        exit_code=ExitCode.INTERNAL_ERROR,
    )


# ---------------------------------------------------------------------------
# doctor & context & refine
# ---------------------------------------------------------------------------
@app.command("doctor")
def cmd_doctor(
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON envelope."),
) -> None:
    cfg = load_config()
    info = brew_service.run_doctor(cfg)
    summary = (
        f"[bold]xbar doctor[/bold]\n"
        f"  Python: {info['python_version']}\n"
        f"  Home:   {info['home_dir']} (writable={info['home_writable']})\n"
        f"  Default transport: [cyan]{info['default_transport']}[/cyan] | Water source: {info['water_source']}\n"
        f"  Extras: bleak={info['extras']['bleak']}, aiohttp={info['extras']['aiohttp']}, mcp={info['extras']['mcp']}\n"
        f"  Unverified hardware capabilities: {info['unverified_hardware_count']}"
    )
    _emit(command="doctor", ok=True, as_json=as_json, data=info, human_summary=summary)


@app.command("context")
def cmd_context(
    bean: str | None = typer.Option(
        None, "--bean", help="Bean ID to assemble history & recommendations for."
    ),
    iced: bool = typer.Option(False, "--iced", help="Prefer iced pour-over archetypes."),
    include_simulated: bool = typer.Option(
        False, "--include-simulated", help="Include simulated brews."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON envelope."),
) -> None:
    cfg = load_config()
    try:
        ctx = journal_service.build_agent_context(
            cfg, bean_id=bean, iced=iced, include_simulated=include_simulated
        )
        _emit(command="context", ok=True, as_json=as_json, data=ctx)
    except Exception as exc:
        _handle_error("context", exc, as_json=as_json)


@app.command("refine")
def cmd_refine(
    brew_id: str = typer.Argument(..., help="Brew ID with recorded tasting feedback."),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON envelope."),
) -> None:
    cfg = load_config()
    try:
        suggestion = journal_service.suggest_refinement(cfg, brew_id)
        data = suggestion.model_dump(mode="json")
        summary = (
            f"[bold]Refinement for {brew_id}[/bold]\n"
            f"  Diagnosis: {suggestion.diagnosis}\n"
            f"  Primary:   [green]{suggestion.primary_change.parameter}[/green] "
            f"({suggestion.primary_change.current} -> {suggestion.primary_change.proposed}, {suggestion.primary_change.delta_desc})\n"
            f"  Reason:    {suggestion.primary_change.reason}"
        )
        _emit(command="refine", ok=True, as_json=as_json, data=data, human_summary=summary)
    except Exception as exc:
        _handle_error("refine", exc, as_json=as_json)


# ---------------------------------------------------------------------------
# device
# ---------------------------------------------------------------------------
@device_app.command("scan")
def cmd_device_scan(
    transport: str | None = typer.Option(None, "--transport", help="sim | ble | replay"),
    timeout: float = typer.Option(5.0, "--timeout", help="BLE scan duration in seconds."),
    scenario: str | None = typer.Option(None, "--scenario", help="Simulator scenario."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        kind, simulated, devices = asyncio.run(
            brew_service.scan_devices(
                cfg, cli_transport=transport, timeout_s=timeout, scenario=scenario
            )
        )
        _emit(
            command="device.scan",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data={"devices": devices},
        )
    except Exception as exc:
        _handle_error("device.scan", exc, as_json=as_json, transport=transport)


@device_app.command("info")
def cmd_device_info(
    transport: str | None = typer.Option(None, "--transport", help="sim | ble | replay"),
    address: str | None = typer.Option(None, "--address", help="BLE address/UUID."),
    scenario: str | None = typer.Option(None, "--scenario", help="Simulator scenario."),
    replay_trace: Path | None = typer.Option(
        None, "--replay-trace", help="JSONL trace for replay transport."
    ),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="Record BLE tx/rx to JSONL."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        kind, simulated, info = asyncio.run(
            brew_service.get_device_info(
                cfg,
                cli_transport=transport,
                address=address,
                scenario=scenario,
                replay_trace=replay_trace,
                record_trace=record_trace,
            )
        )
        _emit(
            command="device.info",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=info,
        )
    except Exception as exc:
        _handle_error("device.info", exc, as_json=as_json, transport=transport)


@device_app.command("status")
def cmd_device_status(
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    scenario: str | None = typer.Option(None, "--scenario"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cmd_device_info(
        transport=transport,
        address=address,
        scenario=scenario,
        replay_trace=None,
        record_trace=None,
        as_json=as_json,
    )


# ---------------------------------------------------------------------------
# recipe
# ---------------------------------------------------------------------------
@recipe_app.command("validate")
def cmd_recipe_validate(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    water_source: str | None = typer.Option(None, "--water-source", help="tank | plumbed"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    ws = (water_source or cfg.water_source).lower()
    try:
        raw = recipe_service.read_recipe_raw(source)
        recipe, report = recipe_service.validate_from_raw(raw, water_source=ws)  # type: ignore[arg-type]
        if report.ok and recipe is not None:
            _emit(
                command="recipe.validate",
                ok=True,
                as_json=as_json,
                data={
                    "recipe_id": recipe.id,
                    "name": recipe.name,
                    "dose_g": recipe.dose_g,
                    "ratio": recipe.ratio,
                    "total_water_ml": recipe.total_pour_water_ml,
                    "estimated_brew_time_s": recipe.estimated_brew_time_s,
                    "commit_gate_passed": report.commit_gate_passed,
                    "ratio_byte": report.ratio_byte,
                    "wire_total_ml": report.wire_total_ml,
                    "expected_gate_ml": report.expected_gate_ml,
                },
                warnings=[w.model_dump(mode="json") for w in report.warnings],
                human_summary=(
                    f"[green]VALID[/green] {recipe.id} ({recipe.name}) | "
                    f"{recipe.dose_g}g 1:{recipe.ratio} ({recipe.total_pour_water_ml}mL) | "
                    f"commit_gate=PASSED (ratio_byte={report.ratio_byte})"
                ),
            )
        else:
            _emit(
                command="recipe.validate",
                ok=False,
                as_json=as_json,
                warnings=[w.model_dump(mode="json") for w in report.warnings],
                errors=[e.model_dump(mode="json") for e in report.errors],
                exit_code=ExitCode.VALIDATION_ERROR,
            )
    except Exception as exc:
        _handle_error("recipe.validate", exc, as_json=as_json)


@recipe_app.command("normalize")
def cmd_recipe_normalize(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    output: Path | None = typer.Option(
        None, "-o", "--output", help="Write normalized YAML to file."
    ),
    water_source: str | None = typer.Option(None, "--water-source"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    ws = (water_source or cfg.water_source).lower()
    try:
        raw = recipe_service.read_recipe_raw(source)
        normalized, adjustments, report = recipe_service.normalize_from_raw(raw, water_source=ws)  # type: ignore[arg-type]
        yaml_text = yaml.safe_dump(
            normalized.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(yaml_text, encoding="utf-8")
        _emit(
            command="recipe.normalize",
            ok=True,
            as_json=as_json,
            data={
                "recipe": normalized.model_dump(mode="json"),
                "adjustments": adjustments,
                "commit_gate_passed": report.commit_gate_passed,
                "output_path": str(output) if output else None,
            },
            human_summary=f"[green]NORMALIZED[/green] adjustments={adjustments or ['none']}\n\n{yaml_text}",
        )
    except Exception as exc:
        _handle_error("recipe.normalize", exc, as_json=as_json)


@recipe_app.command("compile")
def cmd_recipe_compile(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    show_packets: bool = typer.Option(True, "--show-packets/--no-packets"),
    water_source: str | None = typer.Option(None, "--water-source"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    ws = (water_source or cfg.water_source).lower()
    try:
        raw = recipe_service.read_recipe_raw(source)
        _recipe, compiled, plan = recipe_service.compile_from_raw(raw, water_source=ws)  # type: ignore[arg-type]
        payload: dict[str, Any] = {
            "compiled": compiled.model_dump(mode="json"),
            "plan": plan.model_dump(mode="json")
            if show_packets
            else {
                "operation": plan.operation,
                "plan_hash": plan.plan_hash,
                "frame_count": len(plan.frames),
                "contains_start_opcode": plan.contains_start_opcode,
            },
        }
        _emit(
            command="recipe.compile",
            ok=True,
            as_json=as_json,
            data=payload,
            warnings=[w.model_dump(mode="json") for w in compiled.validation.warnings],
        )
    except Exception as exc:
        _handle_error("recipe.compile", exc, as_json=as_json)


@recipe_app.command("scale")
def cmd_recipe_scale(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    dose: int | None = typer.Option(None, "--dose", help="New integer dose in grams."),
    ratio: float | None = typer.Option(None, "--ratio", help="New brew ratio denominator."),
    output: Path | None = typer.Option(None, "-o", "--output"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        raw = recipe_service.read_recipe_raw(source)
        recipe = Recipe.model_validate(raw)
        scaled, adjustments = recipe_service.scale_recipe(
            recipe, dose_g=dose, ratio=ratio, water_source=cfg.water_source
        )
        yaml_text = yaml.safe_dump(
            scaled.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )
        if output is not None:
            output.write_text(yaml_text, encoding="utf-8")
        _emit(
            command="recipe.scale",
            ok=True,
            as_json=as_json,
            data={"recipe": scaled.model_dump(mode="json"), "adjustments": adjustments},
        )
    except Exception as exc:
        _handle_error("recipe.scale", exc, as_json=as_json)


@recipe_app.command("diff")
def cmd_recipe_diff(
    old_source: str = typer.Argument(...),
    new_source: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        a = Recipe.model_validate(recipe_service.read_recipe_raw(old_source))
        b = Recipe.model_validate(recipe_service.read_recipe_raw(new_source))
        changes = recipe_service.diff_recipes(a, b)
        _emit(command="recipe.diff", ok=True, as_json=as_json, data={"changes": changes})
    except Exception as exc:
        _handle_error("recipe.diff", exc, as_json=as_json)


@recipe_app.command("schema")
def cmd_recipe_schema() -> None:
    sys.stdout.write(json.dumps(Recipe.model_json_schema(), indent=2) + "\n")


# ---------------------------------------------------------------------------
# brew (arm-only! NO start command in v0.1)
# ---------------------------------------------------------------------------
@brew_app.command("plan")
def cmd_brew_plan(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cmd_recipe_compile(source=source, show_packets=True, water_source=None, as_json=as_json)


@brew_app.command("load")
def cmd_brew_load(
    source: str = typer.Argument(..., help="Recipe YAML/JSON file path or '-' for stdin."),
    transport: str | None = typer.Option(None, "--transport", help="sim | ble | replay"),
    address: str | None = typer.Option(None, "--address"),
    auto_switch_pro: bool = typer.Option(
        False, "--auto-switch-pro", help="Switch from Auto to Pro mode if needed."
    ),
    watch: float = typer.Option(
        0.0, "--watch", help="Keep connection open for N seconds to record live telemetry."
    ),
    scenario: str | None = typer.Option(None, "--scenario", help="Simulator fault/state scenario."),
    replay_trace: Path | None = typer.Option(None, "--replay-trace"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="Save tx/rx BLE frames to JSONL."
    ),
    no_journal: bool = typer.Option(
        False, "--no-journal", help="Do not write a brew record to XBAR_HOME."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        raw = recipe_service.read_recipe_raw(source)
        kind, simulated, result = asyncio.run(
            brew_service.load_recipe_to_device(
                cfg,
                raw,
                cli_transport=transport,
                address=address,
                auto_switch_pro=auto_switch_pro,
                watch_s=watch,
                scenario=scenario,
                replay_trace=replay_trace,
                record_trace=record_trace,
                save_journal=not no_journal,
            )
        )
        tag = "[yellow]SIMULATED[/yellow]" if simulated else "[green]LIVE BLE[/green]"
        summary = (
            f"{tag} ARMED `{result['recipe_id']}` | "
            f"{result['dose_g']}g / {result['water_ml']}mL | "
            f"grind={result['grind_size']} (readback={result['readback_grind']}) | "
            f"start_sent=False -> Confirm physically on xBloom Studio."
        )
        _emit(
            command="brew.load",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
            human_summary=summary,
        )
    except Exception as exc:
        _handle_error("brew.load", exc, as_json=as_json, transport=transport)


@brew_app.command("cancel")
def cmd_brew_cancel(
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    scenario: str | None = typer.Option(None, "--scenario"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        kind, simulated, result = asyncio.run(
            brew_service.cancel_device_brew(
                cfg, cli_transport=transport, address=address, scenario=scenario
            )
        )
        _emit(
            command="brew.cancel",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
        )
    except Exception as exc:
        _handle_error("brew.cancel", exc, as_json=as_json, transport=transport)


# ---------------------------------------------------------------------------
# preset (full 3-slot A/B/C manifest)
# ---------------------------------------------------------------------------
@preset_app.command("plan")
def cmd_preset_plan(
    manifest: Path = typer.Argument(..., help="Path to 3-slot (A/B/C) YAML manifest."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        data = brew_service.plan_preset_sync(cfg, manifest)
        _emit(command="preset.plan", ok=True, as_json=as_json, data=data)
    except Exception as exc:
        _handle_error("preset.plan", exc, as_json=as_json)


@preset_app.command("sync")
def cmd_preset_sync(
    manifest: Path = typer.Argument(..., help="Path to 3-slot (A/B/C) YAML manifest."),
    confirm: str | None = typer.Option(
        None, "--confirm", help="Required plan_hash from `xbar preset plan`."
    ),
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    auto_switch_pro: bool = typer.Option(False, "--auto-switch-pro"),
    scenario: str | None = typer.Option(None, "--scenario"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        kind, simulated, data = asyncio.run(
            brew_service.sync_presets_to_device(
                cfg,
                manifest,
                confirm_plan_hash=confirm,
                cli_transport=transport,
                address=address,
                auto_switch_pro=auto_switch_pro,
                scenario=scenario,
            )
        )
        _emit(
            command="preset.sync",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=data,
        )
    except Exception as exc:
        _handle_error("preset.sync", exc, as_json=as_json, transport=transport)


@preset_app.command("list")
def cmd_preset_list(as_json: bool = typer.Option(False, "--json")) -> None:
    cfg = load_config()
    snap = JournalStore(cfg).load_preset_snapshot()
    _emit(
        command="preset.list",
        ok=True,
        as_json=as_json,
        data={
            "last_synced_snapshot": snap,
            "note": "Reflects last confirmed local sync; xBloom Studio does not provide reliable slot readback.",
        },
    )


# ---------------------------------------------------------------------------
# bean & journal
# ---------------------------------------------------------------------------
@bean_app.command("add")
def cmd_bean_add(
    source: str = typer.Argument(..., help="Bean YAML/JSON file path or '-' for stdin."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        raw = recipe_service.read_recipe_raw(source)
        bean = journal_service.add_bean(cfg, raw)
        _emit(command="bean.add", ok=True, as_json=as_json, data=bean.model_dump(mode="json"))
    except Exception as exc:
        _handle_error("bean.add", exc, as_json=as_json)


@bean_app.command("list")
def cmd_bean_list(as_json: bool = typer.Option(False, "--json")) -> None:
    cfg = load_config()
    beans = JournalStore(cfg).list_beans()
    if not as_json:
        table = Table(title="Coffee Beans")
        table.add_column("ID")
        table.add_column("Name")
        table.add_column("Roaster")
        table.add_column("Process")
        table.add_column("Roast")
        table.add_column("Days Off Roast")
        for b in beans:
            d = b.days_off_roast()
            table.add_row(
                b.id,
                b.name,
                b.roaster or "-",
                b.process or "-",
                b.roast_level,
                str(d) if d is not None else "-",
            )
        console.print(table)
        return
    _emit(
        command="bean.list",
        ok=True,
        as_json=True,
        data={"beans": [b.model_dump(mode="json") for b in beans]},
    )


@bean_app.command("show")
def cmd_bean_show(
    bean_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    cfg = load_config()
    try:
        bean = JournalStore(cfg).get_bean(bean_id)
        data = {**bean.model_dump(mode="json"), "days_off_roast": bean.days_off_roast()}
        _emit(command="bean.show", ok=True, as_json=as_json, data=data)
    except Exception as exc:
        _handle_error("bean.show", exc, as_json=as_json)


@journal_app.command("list")
def cmd_journal_list(
    bean: str | None = typer.Option(None, "--bean"),
    include_simulated: bool = typer.Option(False, "--include-simulated"),
    limit: int = typer.Option(20, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    brews = JournalStore(cfg).list_brews(
        bean_id=bean, include_simulated=include_simulated, limit=limit
    )
    _emit(
        command="journal.list",
        ok=True,
        as_json=as_json,
        data={"brews": [b.model_dump(mode="json") for b in brews]},
    )


@journal_app.command("show")
def cmd_journal_show(
    brew_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    cfg = load_config()
    try:
        brew = JournalStore(cfg).get_brew(brew_id)
        _emit(command="journal.show", ok=True, as_json=as_json, data=brew.model_dump(mode="json"))
    except Exception as exc:
        _handle_error("journal.show", exc, as_json=as_json)


@journal_app.command("feedback")
def cmd_journal_feedback(
    brew_id: str = typer.Argument(...),
    notes: str = typer.Option(..., "--notes", help="Free-text tasting feedback."),
    overall: int | None = typer.Option(None, "--overall", min=1, max=5),
    acidity: int = typer.Option(0, "--acidity", min=-2, max=2),
    sweetness: int = typer.Option(0, "--sweetness", min=-2, max=2),
    bitterness: int = typer.Option(0, "--bitterness", min=-2, max=2),
    body: int = typer.Option(0, "--body", min=-2, max=2),
    defect: list[str] = typer.Option(
        [], "--defect", help="Repeatable defect tag (e.g. sour, bitter, astringent)."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    cfg = load_config()
    try:
        payload = {
            "overall": overall,
            "balance": TastingBalance(
                acidity=acidity, sweetness=sweetness, bitterness=bitterness, body=body
            ).model_dump(),
            "defects": defect,
            "raw_feedback": notes,
        }
        updated = journal_service.record_tasting_feedback(cfg, brew_id, payload)
        _emit(
            command="journal.feedback",
            ok=True,
            as_json=as_json,
            data=updated.model_dump(mode="json"),
        )
    except Exception as exc:
        _handle_error("journal.feedback", exc, as_json=as_json)


# ---------------------------------------------------------------------------
# kb & community & data
# ---------------------------------------------------------------------------
@kb_app.command("search")
def cmd_kb_search(
    query: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    hits = KnowledgeBase().search(query)
    _emit(command="kb.search", ok=True, as_json=as_json, data={"hits": hits})


@kb_app.command("archetypes")
def cmd_kb_archetypes(as_json: bool = typer.Option(False, "--json")) -> None:
    archetypes = KnowledgeBase().list_archetypes()
    _emit(
        command="kb.archetypes",
        ok=True,
        as_json=as_json,
        data={"archetypes": [r.model_dump(mode="json") for r in archetypes]},
    )


@kb_app.command("show")
def cmd_kb_show(
    entry_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    try:
        entry = KnowledgeBase().show(entry_id)
        _emit(
            command="kb.show", ok=True, as_json=as_json, data=entry, human_summary=entry["content"]
        )
    except Exception as exc:
        _handle_error("kb.show", exc, as_json=as_json)


@community_app.command("search")
def cmd_community_search(
    query: str = typer.Argument(...),
    lang: str = typer.Option("zh", "--lang"),
    source: str | None = typer.Option(None, "--source", help="official | community"),
    limit: int = typer.Option(8, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        items = asyncio.run(
            community_service.search_community_recipes(query, lang=lang, source=source, limit=limit)
        )
        _emit(command="community.search", ok=True, as_json=as_json, data={"recipes": items})
    except Exception as exc:
        _handle_error("community.search", exc, as_json=as_json)


@data_app.command("init")
def cmd_data_init(as_json: bool = typer.Option(False, "--json")) -> None:
    cfg = load_config()
    JournalStore(cfg).ensure_dirs()
    _emit(
        command="data.init",
        ok=True,
        as_json=as_json,
        data={"home_dir": str(cfg.home_dir), "initialized": True},
    )


@data_app.command("reindex")
def cmd_data_reindex(as_json: bool = typer.Option(False, "--json")) -> None:
    cfg = load_config()
    counts = JournalStore(cfg).reindex()
    _emit(command="data.reindex", ok=True, as_json=as_json, data={"counts": counts})
