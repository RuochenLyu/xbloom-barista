"""`xbar` CLI — safety-first, bilingual (Chinese default / English), agent-friendly command interface for xBloom Studio.

Design rules:
  - With `--json`, stdout ALWAYS emits exactly one valid JSON envelope (`schema_version: "1.0"`).
  - Every device/brew response explicitly includes `transport` and `simulated` so an AI
    agent can never confuse a simulated run with a real hardware push.
  - `brew load` is strictly arm-only (never emits 8002). Dedicated `brew start` is opt-in and
    requires `allow_remote_start = true` in out-of-repo `XBAR_HOME/config.toml`.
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
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from .. import __version__
from ..config import AppConfig, WaterSource, load_config, resolve_transport_name
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe, TastingBalance
from ..i18n import Language, resolve_lang, t
from ..knowledge_base.loader import KnowledgeBase
from ..services import (
    brew_service,
    community_service,
    decision_service,
    journal_service,
    recipe_service,
)
from ..storage.journal import JournalStore
from ..transport.replay import sanitize_trace_file

app = typer.Typer(
    name="xbar",
    help="xBloom Studio AI 咖啡师 CLI：手冲配方校验、蓝牙仅上膛控制、双语知识库与冲煮日志。",
    no_args_is_help=True,
)
device_app = typer.Typer(help="发现、检查与监听 xBloom Studio 设备状态（支持 BLE / 模拟器）。")
recipe_app = typer.Typer(help="校验、规范化对齐、编译、缩放与对比手冲配方。")
brew_app = typer.Typer(
    help="规划、仅上膛推送（load）、可选自动开冲（start）、查询结果卡（result）与急停取消（stop/cancel）。"
)
preset_app = typer.Typer(help="规划与同步 A/B/C 三槽全量机身预设清单。")
bean_app = typer.Typer(help="管理位于 XBAR_HOME 的个人咖啡豆档案。")
journal_app = typer.Typer(help="查看冲煮历史与记录品鉴反馈。")
kb_app = typer.Typer(help="查询项目内置的双语 xBloom Studio 咖啡知识库与精选冲煮方案。")
community_app = typer.Typer(help="检索 xBloom 公开社区配方库（可选联网，需安装 [community]）。")
trace_app = typer.Typer(help="处理与脱敏 BLE 抓包轨迹文件（重算有效 CRC16）。")
data_app = typer.Typer(help="初始化或重建 XBAR_HOME 本地数据索引。")

app.add_typer(device_app, name="device")
app.add_typer(recipe_app, name="recipe")
app.add_typer(brew_app, name="brew")
app.add_typer(preset_app, name="preset")
app.add_typer(bean_app, name="bean")
app.add_typer(journal_app, name="journal")
app.add_typer(kb_app, name="kb")
app.add_typer(community_app, name="community")
app.add_typer(trace_app, name="trace")
app.add_typer(data_app, name="data")

console = Console(stderr=False)
err_console = Console(stderr=True)
_GLOBAL_LANG: str | None = None


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"xbar {__version__}")
        raise typer.Exit()


@app.callback()
def main_callback(
    lang: str | None = typer.Option(
        None,
        "--lang",
        help="界面输出语言 / Output language: zh (默认) | en",
    ),
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="显示版本号并退出 / Show version and exit.",
    ),
) -> None:
    global _GLOBAL_LANG
    _GLOBAL_LANG = lang


def _eff_lang(cfg: AppConfig, cmd_lang: str | None = None) -> Language:
    return resolve_lang(cmd_lang or _GLOBAL_LANG, cfg.language)


def _resolve_water_source(cfg: AppConfig, override: str | None) -> WaterSource:
    if override is None:
        return cfg.water_source
    cleaned = override.strip().lower()
    if cleaned not in ("tank", "plumbed"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid --water-source value {override!r}; expected 'tank' or 'plumbed'.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return cleaned  # type: ignore[return-value]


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
    raw_human: bool = False,
    exit_code: int = ExitCode.OK,
) -> None:
    warning_list = warnings or []
    error_list = errors or []
    envelope: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": ok,
        "command": command,
        "request_id": f"req_{uuid.uuid4().hex[:8]}",
        "data": data,
        "warnings": warning_list,
        "errors": error_list,
    }
    if transport is not None:
        envelope["transport"] = transport
    if simulated is not None:
        envelope["simulated"] = simulated

    if as_json:
        sys.stdout.write(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n")
    else:
        if human_summary is not None:
            if raw_human:
                console.print(human_summary, markup=False, highlight=False)
            else:
                console.print(human_summary)
        elif ok:
            console.print_json(json.dumps(data, ensure_ascii=False))
        else:
            for e in error_list:
                err_console.print(
                    f"[red][{e.get('code', 'ERROR')}][/red] {e.get('message')}",
                    highlight=False,
                )
                if e.get("hint"):
                    err_console.print(f"  [yellow]Hint:[/yellow] {e['hint']}", highlight=False)
        for w in warning_list:
            if isinstance(w, dict):
                w_code = w.get("code", "WARN")
                w_msg = w.get("message") or json.dumps(w, ensure_ascii=False)
                err_console.print(f"[yellow][{w_code}][/yellow] {w_msg}", highlight=False)
            else:
                err_console.print(f"[yellow][WARN][/yellow] {w}", highlight=False)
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
    if isinstance(exc, ValidationError):
        errs = [
            {
                "code": ErrorCode.E_SCHEMA.value,
                "field": ".".join(str(p) for p in err.get("loc", ())),
                "message": err.get("msg", str(exc)),
                "retryable": False,
            }
            for err in exc.errors()
        ]
        _emit(
            command=command,
            ok=False,
            as_json=as_json,
            transport=transport,
            errors=errs,
            exit_code=ExitCode.VALIDATION_ERROR,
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
    redact: bool = typer.Option(
        False,
        "--redact",
        help="脱敏本机路径与设备信息，便于分享排障 / Redact local paths & device info.",
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 信封。"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        info = brew_service.run_doctor(cfg, lang=eff_lang, redact=redact)
        summary = t(
            "doctor.summary",
            eff_lang,
            python_version=info["python_version"],
            home_dir=info["home_dir"],
            home_writable=info["home_writable"],
            default_transport=info["default_transport"],
            water_source=info["water_source"],
            language=info["language"],
            bleak=info["extras"]["bleak"],
            aiohttp=info["extras"]["aiohttp"],
            mcp=info["extras"]["mcp"],
            unverified_hardware_count=info["unverified_hardware_count"],
        )
        _emit(command="doctor", ok=True, as_json=as_json, data=info, human_summary=summary)
    except Exception as exc:
        _handle_error("doctor", exc, as_json=as_json)


@app.command("context")
def cmd_context(
    bean: str | None = typer.Option(None, "--bean", help="指定豆子 ID 以聚合历史与菜单/配方。"),
    bean_file: str | None = typer.Option(
        None, "--bean-file", help="一步去重建档的豆子 YAML/JSON 文件路径或 '-'（stdin）。"
    ),
    menu: bool = typer.Option(
        False,
        "--menu",
        help="大模型咖啡师模式：返回无打分偏置的全量兼容冲煮菜单、参数级历史、基线与跨豆喝感原话。",
    ),
    dripper: str | None = typer.Option(
        None, "--dripper", help="配合 --menu 筛选滤杯: omni | other | xpod | all。"
    ),
    no_grinder: bool = typer.Option(
        False, "--no-grinder", help="配合 --menu 使用：仅列出免研磨（外置磨豆机）方案。"
    ),
    goal: str | None = typer.Option(
        None, "--goal", help="旧模式风味偏好目标: balanced | sweet | bright | body"
    ),
    dose: int | None = typer.Option(None, "--dose", help="旧模式目标粉量（克，默认 15g）。"),
    iced: bool = typer.Option(False, "--iced", help="旧模式优先推荐并生成冰手冲方案。"),
    include_simulated: bool = typer.Option(False, "--include-simulated", help="包含模拟冲煮记录。"),
    verbose: bool = typer.Option(
        False, "--verbose", help="返回完整历史/备选信息（默认精简输出）。"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 信封。"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        raw_bean = recipe_service.read_recipe_raw(bean_file) if bean_file is not None else None
        if menu:
            if goal is not None or dose is not None or iced:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "--goal, --dose, and --iced cannot be used with --menu; the LLM picks method, hot/iced, and dose directly from the menu.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            if dripper is not None and dripper.strip().lower() not in (
                "omni",
                "other",
                "xpod",
                "all",
            ):
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    f"Invalid --dripper '{dripper}'. Allowed: omni | other | xpod | all.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            ctx = journal_service.build_menu_context(
                cfg,
                bean_id=bean,
                raw_bean=raw_bean,
                dripper=dripper,
                grinder_enabled=not no_grinder,
                include_simulated=include_simulated,
                verbose=verbose,
                lang=eff_lang,
            )
            warnings = ctx.pop("input_warnings", [])
            _emit(command="context", ok=True, as_json=as_json, data=ctx, warnings=warnings)
            return

        if dripper is not None or no_grinder:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "--dripper and --no-grinder require --menu.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        norm_goal = goal.strip().lower() if goal else None
        if norm_goal is not None and norm_goal not in ("balanced", "sweet", "bright", "body"):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Invalid --goal '{goal}'. Allowed: balanced | sweet | bright | body.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        ctx = journal_service.build_agent_context(
            cfg,
            bean_id=bean,
            raw_bean=raw_bean,
            goal=norm_goal,  # type: ignore[arg-type]
            dose_g=dose,
            iced=iced,
            include_simulated=include_simulated,
            verbose=verbose,
            lang=eff_lang,
        )
        warnings = ctx.pop("input_warnings", [])
        _emit(command="context", ok=True, as_json=as_json, data=ctx, warnings=warnings)
    except Exception as exc:
        _handle_error("context", exc, as_json=as_json)


@app.command("refine")
def cmd_refine(
    brew_id: str = typer.Argument(..., help="已记录品鉴反馈的冲煮 ID。"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json", help="输出结构化 JSON 信封。"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        suggestion = journal_service.suggest_refinement(cfg, brew_id, lang=eff_lang)
        data = suggestion.model_dump(mode="json")
        summary = t(
            "refine.summary",
            eff_lang,
            brew_id=brew_id,
            diagnosis=suggestion.diagnosis,
            parameter=suggestion.primary_change.parameter,
            current=suggestion.primary_change.current,
            proposed=suggestion.primary_change.proposed,
            delta_desc=suggestion.primary_change.delta_desc,
            reason=suggestion.primary_change.reason,
        )
        if suggestion.caution:
            summary += t("refine.caution_line", eff_lang, caution=suggestion.caution)
        _emit(command="refine", ok=True, as_json=as_json, data=data, human_summary=summary)
    except Exception as exc:
        _handle_error("refine", exc, as_json=as_json)


# ---------------------------------------------------------------------------
# device
# ---------------------------------------------------------------------------
@device_app.command("scan")
def cmd_device_scan(
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble | replay"),
    timeout: float = typer.Option(5.0, "--timeout", help="BLE 扫描超时（秒）。"),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器故障/状态场景。"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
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


def _run_device_info(
    *,
    command: str,
    transport: str | None,
    address: str | None,
    scenario: str | None,
    replay_trace: Path | None,
    record_trace: Path | None,
    as_json: bool,
) -> None:
    try:
        cfg = load_config()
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
            command=command,
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=info,
        )
    except Exception as exc:
        _handle_error(command, exc, as_json=as_json, transport=transport)


@device_app.command("info")
def cmd_device_info(
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble | replay"),
    address: str | None = typer.Option(None, "--address", help="BLE 设备地址/UUID。"),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器场景。"),
    replay_trace: Path | None = typer.Option(
        None, "--replay-trace", help="用于 replay 传输层的 JSONL 轨迹文件。"
    ),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧记录到 JSONL 文件。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run_device_info(
        command="device.info",
        transport=transport,
        address=address,
        scenario=scenario,
        replay_trace=replay_trace,
        record_trace=record_trace,
        as_json=as_json,
    )


@device_app.command("status")
def cmd_device_status(
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    scenario: str | None = typer.Option(None, "--scenario"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run_device_info(
        command="device.status",
        transport=transport,
        address=address,
        scenario=scenario,
        replay_trace=None,
        record_trace=None,
        as_json=as_json,
    )


@device_app.command("mode")
def cmd_device_mode(
    target: str = typer.Argument(..., help="目标模式: pro | auto（auto 即机身预制模式）"),
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble"),
    address: str | None = typer.Option(None, "--address", help="BLE 设备地址/UUID。"),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器场景。"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        kind, simulated, result = asyncio.run(
            brew_service.set_device_mode(
                cfg,
                target,
                cli_transport=transport,
                address=address,
                scenario=scenario,
                record_trace=record_trace,
            )
        )
        msg_key = "device.mode.switched" if result.get("switched") else "device.mode.unchanged"
        summary = t(
            msg_key,
            eff_lang,
            previous_mode=result.get("previous_mode") or "unknown",
            mode=result.get("mode") or target,
            ui_state=result.get("ui_state"),
        )
        _emit(
            command="device.mode",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
            human_summary=summary,
        )
    except Exception as exc:
        _handle_error("device.mode", exc, as_json=as_json, transport=transport)


@device_app.command("watch")
def cmd_device_watch(
    duration: float = typer.Option(15.0, "--duration", help="只读监听实时遥测的时长（秒）。"),
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble | replay"),
    address: str | None = typer.Option(None, "--address", help="BLE 设备地址/UUID。"),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器场景。"),
    replay_trace: Path | None = typer.Option(
        None, "--replay-trace", help="用于 replay 传输层的 JSONL 轨迹文件。"
    ),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 实时收发帧保存到 JSONL 文件（供 H2 验收与离线回归）。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        kind, simulated, result = asyncio.run(
            brew_service.watch_device_events(
                cfg,
                duration_s=duration,
                cli_transport=transport,
                address=address,
                scenario=scenario,
                replay_trace=replay_trace,
                record_trace=record_trace,
            )
        )
        _emit(
            command="device.watch",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
        )
    except Exception as exc:
        _handle_error("device.watch", exc, as_json=as_json, transport=transport)


# ---------------------------------------------------------------------------
# recipe
# ---------------------------------------------------------------------------
@recipe_app.command("validate")
def cmd_recipe_validate(
    source: str = typer.Argument(..., help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取。"),
    water_source: str | None = typer.Option(
        None, "--water-source", help="水源模式: tank | plumbed"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        ws = _resolve_water_source(cfg, water_source)
        raw = recipe_service.read_recipe_raw(source)
        recipe, report = recipe_service.validate_from_raw(raw, water_source=ws)
        if report.ok and recipe is not None:
            _emit(
                command="recipe.validate",
                ok=True,
                as_json=as_json,
                data={
                    "recipe_id": recipe.id,
                    "name": recipe.localized_name(eff_lang),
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
                human_summary=t(
                    "recipe.validate.summary",
                    eff_lang,
                    recipe_id=recipe.id,
                    name=recipe.localized_name(eff_lang),
                    dose_g=recipe.dose_g,
                    ratio=recipe.ratio,
                    total_water_ml=recipe.total_pour_water_ml,
                    ratio_byte=report.ratio_byte,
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
    source: str = typer.Argument(..., help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取。"),
    output: Path | None = typer.Option(None, "-o", "--output", help="将对齐后的 YAML 写入文件。"),
    water_source: str | None = typer.Option(None, "--water-source"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        ws = _resolve_water_source(cfg, water_source)
        raw = recipe_service.read_recipe_raw(source)
        normalized, adjustments, report = recipe_service.normalize_from_raw(raw, water_source=ws)
        yaml_text = yaml.safe_dump(
            normalized.model_dump(mode="json", exclude_defaults=False),
            sort_keys=False,
            allow_unicode=True,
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
            human_summary=t(
                "recipe.normalize.summary",
                eff_lang,
                adjustments=adjustments or ["none"],
                yaml_text=yaml_text,
            ),
        )
    except Exception as exc:
        _handle_error("recipe.normalize", exc, as_json=as_json)


def _run_recipe_compile(
    *,
    command: str,
    source: str,
    show_packets: bool,
    water_source: str | None,
    as_json: bool,
) -> None:
    try:
        cfg = load_config()
        ws = _resolve_water_source(cfg, water_source)
        raw = recipe_service.read_recipe_raw(source)
        _recipe, compiled, plan = recipe_service.compile_from_raw(raw, water_source=ws)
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
            command=command,
            ok=True,
            as_json=as_json,
            data=payload,
            warnings=[w.model_dump(mode="json") for w in compiled.validation.warnings],
        )
    except Exception as exc:
        _handle_error(command, exc, as_json=as_json)


@recipe_app.command("compile")
def cmd_recipe_compile(
    source: str = typer.Argument(..., help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取。"),
    show_packets: bool = typer.Option(True, "--show-packets/--no-packets"),
    water_source: str | None = typer.Option(None, "--water-source"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run_recipe_compile(
        command="recipe.compile",
        source=source,
        show_packets=show_packets,
        water_source=water_source,
        as_json=as_json,
    )


@recipe_app.command("scale")
def cmd_recipe_scale(
    source: str = typer.Argument(..., help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取。"),
    dose: int | None = typer.Option(None, "--dose", help="新的整数粉量（克）。"),
    ratio: float | None = typer.Option(None, "--ratio", help="新的粉水比分母（如 15.0）。"),
    output: Path | None = typer.Option(None, "-o", "--output"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        raw = recipe_service.read_recipe_raw(source)
        recipe = Recipe.model_validate(raw)
        scaled, adjustments = recipe_service.scale_recipe(
            recipe, dose_g=dose, ratio=ratio, water_source=cfg.water_source
        )
        yaml_text = yaml.safe_dump(
            scaled.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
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
    sys.stdout.write(json.dumps(Recipe.model_json_schema(), ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------------------
# brew (arm-only! NO start command)
# ---------------------------------------------------------------------------
@brew_app.command("plan")
def cmd_brew_plan(
    source: str | None = typer.Argument(
        None, help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取；使用 --request 时省略。"
    ),
    request: str | None = typer.Option(
        None,
        "--request",
        help="大模型咖啡师决策 YAML/JSON 路径或 '-'（预演校验并冻结 plan_id，不连机、不写日志）。",
    ),
    water_source: str | None = typer.Option(None, "--water-source"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        if (source is None) == (request is None):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "Provide exactly one of `<recipe>` or `--request <file|->`.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        if request is not None:
            cfg = load_config()
            eff_lang = _eff_lang(cfg, lang)
            eff_ws = water_source if water_source in ("tank", "plumbed", "unknown") else None
            if water_source is not None and eff_ws is None:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    f"Invalid --water-source '{water_source}'. Allowed: tank | plumbed | unknown.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            raw_req = recipe_service.read_recipe_raw(request)
            resolved = decision_service.resolve_request(
                cfg,
                raw_req,
                water_source=eff_ws,  # type: ignore[arg-type]
                lang=eff_lang,
            )
            plan_path = decision_service.save_frozen_plan(
                cfg,
                resolved,
                raw_req,
                water_source=eff_ws,  # type: ignore[arg-type]
            )
            pub = resolved.to_public_dict(lang=eff_lang)
            data = {
                "plan_id": resolved.plan_id,
                "plan_path": str(plan_path),
                "resolved": pub,
                "recipe": resolved.recipe.model_dump(mode="json"),
                "contains_start_opcode": False,
            }
            summary = (
                f"已冻结预览方案 {resolved.plan_id}：{pub['method_name']} ({resolved.compact_params})"
                if eff_lang == "zh"
                else f"Frozen preview plan {resolved.plan_id}: {pub['method_name']} ({resolved.compact_params})"
            )
            _emit(
                command="brew.plan",
                ok=True,
                as_json=as_json,
                data=data,
                warnings=resolved.warnings,
                human_summary=summary,
            )
            return
    except Exception as exc:
        _handle_error("brew.plan", exc, as_json=as_json)
        return

    assert source is not None
    _run_recipe_compile(
        command="brew.plan",
        source=source,
        show_packets=True,
        water_source=water_source,
        as_json=as_json,
    )


@brew_app.command("load")
def cmd_brew_load(
    source: str | None = typer.Argument(
        None, help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取；使用 --request / --plan 时省略。"
    ),
    request: str | None = typer.Option(
        None, "--request", help="大模型咖啡师决策 YAML/JSON 路径或 '-'（严格仅上膛，永不发 8002）。"
    ),
    plan: str | None = typer.Option(
        None, "--plan", help="使用 `xbar brew plan --request` 冻结的 plan_id 仅上膛。"
    ),
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble | replay"),
    address: str | None = typer.Option(None, "--address"),
    auto_switch_pro: bool | None = typer.Option(
        None,
        "--auto-switch-pro/--no-auto-switch-pro",
        help="如处于 Auto 预制模式则自动切换为 Pro 模式（默认继承 config.toml 中的 auto_switch_pro）。",
    ),
    post_brew_mode: str | None = typer.Option(
        None,
        "--post-brew-mode",
        help="监听至冲煮完成后自动切换模式: keep | restore | auto | pro（默认继承 config.toml）。",
    ),
    watch: float = typer.Option(0.0, "--watch", help="上膛后继续保持连接监听 N 秒并记录实时遥测。"),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器故障/状态场景。"),
    replay_trace: Path | None = typer.Option(None, "--replay-trace"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    no_journal: bool = typer.Option(
        False, "--no-journal", help="不向 XBAR_HOME 写入本次冲煮日志。"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        chosen = sum(x is not None for x in (source, request, plan))
        if chosen != 1:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "Provide exactly one of `<recipe>`, `--request <file|->`, or `--plan <plan_id>`.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        resolved_plan: decision_service.ResolvedPlan | None = None
        if request is not None:
            raw_req = recipe_service.read_recipe_raw(request)
            resolved_plan = decision_service.resolve_request(cfg, raw_req, lang=eff_lang)
            raw = resolved_plan.recipe.model_dump(mode="json")
        elif plan is not None:
            resolved_plan = decision_service.load_frozen_plan(cfg, plan)
            raw = resolved_plan.recipe.model_dump(mode="json")
        else:
            assert source is not None
            raw = recipe_service.read_recipe_raw(source)

        kind, simulated, result = asyncio.run(
            brew_service.load_recipe_to_device(
                cfg,
                raw,
                cli_transport=transport,
                address=address,
                auto_switch_pro=auto_switch_pro,
                post_brew_mode=post_brew_mode,
                watch_s=watch,
                scenario=scenario,
                replay_trace=replay_trace,
                record_trace=record_trace,
                save_journal=not no_journal,
                decision=resolved_plan.to_decision_record() if resolved_plan else None,
                lang=eff_lang,
            )
        )
        if resolved_plan is not None:
            result["resolved"] = resolved_plan.to_public_dict(lang=eff_lang)
        tag = t("brew.load.tag_sim" if simulated else "brew.load.tag_ble", eff_lang)
        summary = t(
            "brew.load.summary",
            eff_lang,
            tag=tag,
            state=result["state"],
            recipe_id=result["recipe_id"],
            dose_g=result["dose_g"],
            water_ml=result["water_ml"],
            grind_size=result["grind_size"],
            readback_grind=result["readback_grind"],
            next_step=result["next_step"],
        )
        out_warns = [
            *(resolved_plan.warnings if resolved_plan else []),
            *list(result.get("warnings") or []),
        ]
        _emit(
            command="brew.load",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
            warnings=out_warns,
            human_summary=summary,
        )
    except Exception as exc:
        _handle_error("brew.load", exc, as_json=as_json, transport=transport)


@brew_app.command("start")
def cmd_brew_start(
    source: str | None = typer.Argument(
        None,
        help="配方 YAML/JSON 文件路径，或 '-' 从 stdin 读取；使用 --request / --plan / --bean-file 时省略。",
    ),
    request: str | None = typer.Option(
        None,
        "--request",
        help="大模型咖啡师决策 YAML/JSON 路径或 '-'（选基底+局部覆盖或自定义配方，合成校验后直接开冲）。",
    ),
    plan: str | None = typer.Option(
        None, "--plan", help="执行 `xbar brew plan --request` 冻结的 plan_id（不重新选方）。"
    ),
    bean: Path | None = typer.Option(
        None, "--bean", help="可选：顺带建档并关联的豆子 YAML/JSON 文件（配合配方路径使用）。"
    ),
    bean_file: str | None = typer.Option(
        None,
        "--bean-file",
        help="旧模式一步直冲：传入豆子 YAML/JSON 路径或 '-'，按内置打分器匹配并开冲。",
    ),
    goal: str | None = typer.Option(
        None, "--goal", help="配合 --bean-file 使用的口味偏好: balanced | sweet | bright | body"
    ),
    dose: int | None = typer.Option(
        None, "--dose", help="配合 --bean-file 使用的粉量（克），不填默认 15g。"
    ),
    iced: bool = typer.Option(False, "--iced", help="配合 --bean-file 使用：优先匹配冰手冲方案。"),
    ice_ready: bool = typer.Option(
        False, "--ice-ready", help="冰手冲确认：确认壶底已按方案放好冰块。"
    ),
    card_copy: str | None = typer.Option(
        None, "--card-copy", help="可选：面向普通用户的预计风味一句话（写入结果卡，用“预计…”）。"
    ),
    again: bool = typer.Option(
        False, "--again", help="忽略 15 分钟同配方防重复保护，显式确认再来一杯。"
    ),
    background: bool | None = typer.Option(
        None,
        "--background/--foreground",
        help="后台模式（真机 BLE 默认开启，确认 8002 后立即返回 brew_id；模拟器默认前台快速跑完）。",
    ),
    watch: float = typer.Option(
        0.0, "--watch", help="监听上限秒数（0 表示自动按 预计时长+120s 监听至 40512 结束）。"
    ),
    export_png: bool = typer.Option(
        True, "--png/--no-png", help="冲煮完成后同步导出 1080x1080 PNG 分享卡（若本机支持）。"
    ),
    transport: str | None = typer.Option(None, "--transport", help="传输层: sim | ble | replay"),
    address: str | None = typer.Option(None, "--address"),
    auto_switch_pro: bool | None = typer.Option(
        None,
        "--auto-switch-pro/--no-auto-switch-pro",
        help="如处于 Auto 预制模式则自动切换为 Pro 模式（默认继承 config.toml 中的 auto_switch_pro）。",
    ),
    post_brew_mode: str | None = typer.Option(
        None,
        "--post-brew-mode",
        help="冲煮完成后自动切换模式: keep | restore | auto | pro（默认继承 config.toml）。",
    ),
    scenario: str | None = typer.Option(None, "--scenario", help="模拟器故障/状态场景。"),
    replay_trace: Path | None = typer.Option(None, "--replay-trace"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    no_journal: bool = typer.Option(
        False, "--no-journal", help="不向 XBAR_HOME 写入本次冲煮日志。"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        matched_bean: dict[str, Any] | None = None
        matched_plan: dict[str, Any] | None = None
        resolved_plan: decision_service.ResolvedPlan | None = None
        ctx_warnings: list[dict[str, Any]] = []
        raw_bean: dict[str, Any] | None = None
        eff_ice_ready = ice_ready
        eff_card_copy = card_copy

        chosen = sum(x is not None for x in (source, request, plan, bean_file))
        if chosen != 1:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                "Provide exactly one of `<recipe>`, `--request <file|->`, `--plan <plan_id>`, or `--bean-file <file|->`.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )

        if request is not None or plan is not None:
            if bean is not None or goal is not None or dose is not None or iced:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "--bean, --goal, --dose, and --iced cannot be combined with --request or --plan.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            brew_service._ensure_remote_start_allowed(cfg)
            brew_service._resolve_post_brew_mode(post_brew_mode, cfg)
            if request is not None:
                raw_req = recipe_service.read_recipe_raw(request)
                resolved_plan = decision_service.resolve_request(
                    cfg,
                    raw_req,
                    ice_ready_override=ice_ready if ice_ready else None,
                    card_copy_override=card_copy,
                    lang=eff_lang,
                )
            else:
                assert plan is not None
                resolved_plan = decision_service.load_frozen_plan(
                    cfg,
                    plan,
                    ice_ready_override=ice_ready if ice_ready else None,
                    card_copy_override=card_copy,
                )
            ctx_warnings.extend(resolved_plan.warnings)
            raw = resolved_plan.recipe.model_dump(mode="json")
            eff_ice_ready = resolved_plan.ice_ready
            eff_card_copy = resolved_plan.card_copy
        elif bean_file is not None:
            if bean is not None:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "Do not pass both --bean and --bean-file; use --bean-file alone for single-shot brew.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            if ice_ready and not iced:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "--ice-ready requires --iced when using --bean-file.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            brew_service._ensure_remote_start_allowed(cfg)
            brew_service._resolve_post_brew_mode(post_brew_mode, cfg)
            norm_goal = goal.strip().lower() if goal else None
            if norm_goal is not None and norm_goal not in ("balanced", "sweet", "bright", "body"):
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    f"Invalid --goal '{goal}'. Allowed: balanced | sweet | bright | body.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            bean_payload = recipe_service.read_recipe_raw(bean_file)
            ctx = journal_service.build_agent_context(
                cfg,
                raw_bean=bean_payload,
                goal=norm_goal,  # type: ignore[arg-type]
                dose_g=dose,
                iced=iced,
                verbose=False,
                lang=eff_lang,
            )
            ctx_warnings = list(ctx.get("input_warnings") or [])
            matched_bean = ctx.get("bean")
            matched_plan = ctx.get("plan")
            if not matched_plan or not matched_plan.get("recipe_path"):
                raise XBarError(
                    ErrorCode.E_NOT_FOUND,
                    "Could not generate a validated brew plan for the supplied bean.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            if iced and not ice_ready:
                ice_g = matched_plan.get("ice_g") or 100
                raise XBarError(
                    ErrorCode.E_SAFETY_POLICY,
                    f"Flash-iced brew requires {ice_g}g ice in the server before starting.",
                    exit_code=ExitCode.SAFETY_REJECTED,
                    hint=f"Confirm {ice_g}g ice is placed in the cup/server, then re-run with `--ice-ready` (or run `xbar brew start {matched_plan['recipe_path']} --ice-ready`).",
                    details={
                        "requires_ice_confirmation": True,
                        "ice_g": ice_g,
                        "plan": matched_plan,
                    },
                )
            raw = recipe_service.read_recipe_raw(str(matched_plan["recipe_path"]))
        else:
            assert source is not None
            if goal is not None or dose is not None or iced:
                raise XBarError(
                    ErrorCode.E_SCHEMA,
                    "--goal, --dose, and --iced only apply when using --bean-file (use `--request` or `xbar recipe scale` for custom recipes).",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            raw = recipe_service.read_recipe_raw(source)
            raw_bean = recipe_service.read_recipe_raw(str(bean)) if bean is not None else None

        eff_kind = resolve_transport_name(transport, cfg)
        eff_background = (eff_kind == "ble") if background is None else background
        kind, simulated, result = asyncio.run(
            brew_service.start_brew_on_device(
                cfg,
                raw,
                raw_bean=raw_bean,
                cli_transport=eff_kind,
                address=address,
                auto_switch_pro=auto_switch_pro,
                post_brew_mode=post_brew_mode,
                watch_s=watch,
                background=eff_background,
                scenario=scenario,
                replay_trace=replay_trace,
                record_trace=record_trace,
                save_journal=not no_journal,
                force_again=again,
                ice_ready=eff_ice_ready,
                decision=resolved_plan.to_decision_record() if resolved_plan else None,
                card_copy=eff_card_copy,
                export_png=export_png,
                lang=eff_lang,
            )
        )
        if resolved_plan is not None:
            result["resolved"] = resolved_plan.to_public_dict(lang=eff_lang)
        if matched_bean is not None:
            result["bean"] = matched_bean
        if matched_plan is not None:
            result["plan"] = matched_plan
            if result.get("deduplicated"):
                result["plan_executed"] = False
        tag = t("brew.load.tag_sim" if simulated else "brew.load.tag_ble", eff_lang)
        summary = t(
            "brew.start.summary",
            eff_lang,
            tag=tag,
            state=result["state"],
            recipe_id=result["recipe_id"],
            brew_id=result["brew_id"],
            dose_g=result["dose_g"],
            water_ml=result["water_ml"],
            grind_size=result["grind_size"],
            estimated_s=result.get("estimated_total_s") or result.get("estimated_duration_s", 0),
            next_step=result["next_step"],
        )
        if result.get("text_card"):
            summary = f"{summary}\n\n{result['text_card']}"
        out_warnings = [*ctx_warnings, *list(result.get("warnings") or [])]
        if eff_card_copy:
            is_ascii_copy = eff_card_copy.isascii()
            if (not is_ascii_copy and len(eff_card_copy.strip()) > 34) or (
                is_ascii_copy and len(eff_card_copy.strip()) > 60
            ):
                out_warnings.append(
                    {
                        "code": "W_CARD_COPY_LONG",
                        "message": (
                            "card_copy 超过建议长度（中文建议 ≤ 30 字，英文 ≤ 55 字符），卡片会自动折行或按标点收句。"
                            if eff_lang == "zh"
                            else "card_copy exceeds recommended length (<=55 chars); card may wrap to 3 lines or trim at punctuation."
                        ),
                    }
                )
        _emit(
            command="brew.start",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
            warnings=out_warnings,
            human_summary=summary,
        )
    except Exception as exc:
        _handle_error("brew.start", exc, as_json=as_json, transport=transport)


@brew_app.command("result")
def cmd_brew_result(
    brew_id: str = typer.Argument(..., help="冲煮 ID（由 brew start / brew load 返回）。"),
    wait: float = typer.Option(0.0, "--wait", help="若仍在冲煮中，最多等待 N 秒后再返回。"),
    render_card: bool = typer.Option(
        True, "--card/--no-card", help="是否生成 SVG/PNG 冲煮结果卡。"
    ),
    export_png: bool = typer.Option(True, "--png/--no-png", help="是否同时导出高清 PNG。"),
    card_copy: str | None = typer.Option(
        None, "--card-copy", help="可选：覆盖结果卡上的预计风味一句话。"
    ),
    confirm_finished: bool = typer.Option(
        False,
        "--confirm-finished",
        help="用户口头确认中断的冲煮已在机身上完成，结单为 completed（不伪造曲线与时长）。",
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        result = asyncio.run(
            brew_service.get_brew_result(
                cfg,
                brew_id,
                wait_s=wait,
                render_card=render_card,
                export_png=export_png,
                card_copy=card_copy,
                confirm_finished=confirm_finished,
                lang=eff_lang,
            )
        )
        human = result.get("text_card") or ""
        if result.get("card_png_path"):
            human += f"\nPNG: {result['card_png_path']}"
        elif result.get("card_svg_path"):
            human += f"\nSVG: {result['card_svg_path']}"
        _emit(
            command="brew.result",
            ok=True,
            as_json=as_json,
            transport=result.get("transport"),
            simulated=result.get("simulated"),
            data=result,
            warnings=result.get("warnings") or [],
            human_summary=human or None,
            raw_human=True,
        )
    except Exception as exc:
        _handle_error("brew.result", exc, as_json=as_json)


@brew_app.command("stop")
def cmd_brew_stop(
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    scenario: str | None = typer.Option(None, "--scenario"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        kind, simulated, result = asyncio.run(
            brew_service.stop_active_brew(
                cfg,
                cli_transport=transport,
                address=address,
                scenario=scenario,
                record_trace=record_trace,
            )
        )
        _emit(
            command="brew.stop",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=result,
        )
    except Exception as exc:
        _handle_error("brew.stop", exc, as_json=as_json, transport=transport)


@brew_app.command("cancel")
def cmd_brew_cancel(
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    scenario: str | None = typer.Option(None, "--scenario"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        kind, simulated, result = asyncio.run(
            brew_service.stop_active_brew(
                cfg,
                cli_transport=transport,
                address=address,
                scenario=scenario,
                record_trace=record_trace,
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
    manifest: Path = typer.Argument(..., help="A/B/C 三槽预设清单 YAML 路径。"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        data = brew_service.plan_preset_sync(cfg, manifest, lang=eff_lang)
        _emit(command="preset.plan", ok=True, as_json=as_json, data=data)
    except Exception as exc:
        _handle_error("preset.plan", exc, as_json=as_json)


@preset_app.command("sync")
def cmd_preset_sync(
    manifest: Path = typer.Argument(..., help="A/B/C 三槽预设清单 YAML 路径。"),
    confirm: str | None = typer.Option(
        None, "--confirm", help="必须提供 `xbar preset plan` 计算出的 plan_hash。"
    ),
    transport: str | None = typer.Option(None, "--transport"),
    address: str | None = typer.Option(None, "--address"),
    auto_switch_pro: bool | None = typer.Option(None, "--auto-switch-pro/--no-auto-switch-pro"),
    scenario: str | None = typer.Option(None, "--scenario"),
    record_trace: Path | None = typer.Option(
        None, "--record-trace", help="将 BLE 收发帧保存到 JSONL 文件。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        kind, simulated, data = asyncio.run(
            brew_service.sync_presets_to_device(
                cfg,
                manifest,
                confirm_plan_hash=confirm,
                cli_transport=transport,
                address=address,
                auto_switch_pro=auto_switch_pro,
                scenario=scenario,
                record_trace=record_trace,
            )
        )
        _emit(
            command="preset.sync",
            ok=True,
            as_json=as_json,
            transport=kind,
            simulated=simulated,
            data=data,
            warnings=data.get("warnings") or [],
        )
    except Exception as exc:
        _handle_error("preset.sync", exc, as_json=as_json, transport=transport)


@preset_app.command("list")
def cmd_preset_list(
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        snap = JournalStore(cfg).load_preset_snapshot()
        _emit(
            command="preset.list",
            ok=True,
            as_json=as_json,
            data={
                "last_synced_snapshot": snap,
                "note": t("preset.list.note", eff_lang),
            },
        )
    except Exception as exc:
        _handle_error("preset.list", exc, as_json=as_json)


# ---------------------------------------------------------------------------
# bean & journal
# ---------------------------------------------------------------------------
@bean_app.command("add")
def cmd_bean_add(
    source: str = typer.Argument(..., help="豆子 YAML/JSON 文件路径，或 '-' 从 stdin 读取。"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        raw = recipe_service.read_recipe_raw(source)
        bean = journal_service.add_bean(cfg, raw)
        _emit(command="bean.add", ok=True, as_json=as_json, data=bean.model_dump(mode="json"))
    except Exception as exc:
        _handle_error("bean.add", exc, as_json=as_json)


@bean_app.command("list")
def cmd_bean_list(
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        beans = JournalStore(cfg).list_beans()
        if not as_json:
            title = "咖啡豆档案" if eff_lang == "zh" else "Coffee Beans"
            cols = (
                ("ID", "名称", "烘焙商", "处理法", "烘焙度", "养豆天数")
                if eff_lang == "zh"
                else ("ID", "Name", "Roaster", "Process", "Roast", "Days Off Roast")
            )
            table = Table(title=title)
            for col in cols:
                table.add_column(col)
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
    except Exception as exc:
        _handle_error("bean.list", exc, as_json=as_json)


@bean_app.command("show")
def cmd_bean_show(
    bean_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    try:
        cfg = load_config()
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
    try:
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
    except Exception as exc:
        _handle_error("journal.list", exc, as_json=as_json)


@journal_app.command("show")
def cmd_journal_show(
    brew_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
) -> None:
    try:
        cfg = load_config()
        brew = JournalStore(cfg).get_brew(brew_id)
        _emit(command="journal.show", ok=True, as_json=as_json, data=brew.model_dump(mode="json"))
    except Exception as exc:
        _handle_error("journal.show", exc, as_json=as_json)


@journal_app.command("card")
def cmd_journal_card(
    brew_id: str = typer.Argument(..., help="历史冲煮 ID。"),
    output: Path | None = typer.Option(
        None,
        "-o",
        "--output",
        help="自定义输出路径（.svg / .png / 搭配 --embed-html 输出 .html）。",
    ),
    export_png: bool = typer.Option(
        True, "--png/--no-png", help="导出 1080x1080 高清 PNG（默认不保留重复 SVG）。"
    ),
    keep_svg: bool = typer.Option(False, "--keep-svg", help="导出 PNG 后仍保留中间 SVG 源文件。"),
    embed_html: bool = typer.Option(
        False, "--embed-html", help="输出可直接内联展示的轻量 HTML 卡片（不写入 cards/ 冗余文件）。"
    ),
    card_copy: str | None = typer.Option(
        None, "--card-copy", help="可选：设置结果卡预计风味一句话。"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        eff_keep_svg: bool | None = True if keep_svg else None
        result = brew_service.render_journal_card(
            cfg,
            brew_id,
            output_svg=output,
            export_png=export_png,
            keep_svg=eff_keep_svg,
            embed_html=embed_html,
            card_copy=card_copy,
            lang=eff_lang,
        )
        if embed_html and not as_json:
            if not result.get("embed_html"):
                console.print(result.get("text_card") or "")
            elif output is None:
                sys.stdout.write(result["embed_html"])
            else:
                console.print(f"HTML: {output}")
            return
        human = result.get("text_card") or ""
        if result.get("card_png_path"):
            human += f"\nPNG: {result['card_png_path']}"
        elif result.get("card_svg_path"):
            human += f"\nSVG: {result['card_svg_path']}"
        _emit(
            command="journal.card",
            ok=True,
            as_json=as_json,
            data=result,
            warnings=result.get("warnings") or [],
            human_summary=human or None,
            raw_human=True,
        )
    except Exception as exc:
        _handle_error("journal.card", exc, as_json=as_json)


@journal_app.command("feedback")
def cmd_journal_feedback(
    brew_id: str = typer.Argument(...),
    notes: str = typer.Option(..., "--notes", help="自然语言品鉴原话。"),
    overall: int | None = typer.Option(None, "--overall", min=1, max=5),
    acidity: int | None = typer.Option(None, "--acidity", min=-2, max=2),
    sweetness: int | None = typer.Option(None, "--sweetness", min=-2, max=2),
    bitterness: int | None = typer.Option(None, "--bitterness", min=-2, max=2),
    body: int | None = typer.Option(None, "--body", min=-2, max=2),
    defect: list[str] | None = typer.Option(
        None, "--defect", help="可重复的缺陷标签（如 sour, bitter, astringent, channeling）。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        explicit_bal = {
            k: v
            for k, v in {
                "acidity": acidity,
                "sweetness": sweetness,
                "bitterness": bitterness,
                "body": body,
            }.items()
            if v is not None
        }
        payload = {
            "overall": overall,
            "balance": TastingBalance(**explicit_bal).model_dump(),
            "defects": defect or [],
            "raw_feedback": notes,
        }
        updated = journal_service.record_tasting_feedback(
            cfg,
            brew_id,
            payload,
            explicit_balance_keys=set(explicit_bal.keys()),
            explicit_defects=(defect is not None),
        )
        # Do not echo raw hardware identifiers (device_serial) in routine feedback output
        data_out = {
            "brew_id": updated.id,
            "bean_id": updated.bean_id,
            "recipe_id": updated.recipe_id,
            "status": updated.execution.status,
            "tasting": updated.tasting.model_dump(mode="json") if updated.tasting else None,
        }
        _emit(
            command="journal.feedback",
            ok=True,
            as_json=as_json,
            data=data_out,
        )
    except Exception as exc:
        _handle_error("journal.feedback", exc, as_json=as_json)


# ---------------------------------------------------------------------------
# kb & community & trace & data
# ---------------------------------------------------------------------------
def _print_recipe_table(recipes: list[Recipe], *, title: str, lang: Language) -> None:
    cols = (
        ("ID", "方案名称", "滤杯", "粉/水/段数", "研磨/转速", "标签")
        if lang == "zh"
        else ("ID", "Name", "Dripper", "Dose/Water/Pours", "Grind/RPM", "Tags")
    )
    table = Table(title=title)
    for col in cols:
        table.add_column(col)
    for r in recipes:
        grind_str = (
            f"{r.grinder.size} / {r.grinder.rpm}RPM"
            if r.grinder.enabled
            else ("免研磨" if lang == "zh" else "no-grind")
        )
        pours_label = f"{len(r.pours)}段" if lang == "zh" else f"{len(r.pours)}p"
        table.add_row(
            r.id,
            r.localized_name(lang),
            r.dripper,
            f"{r.dose_g}g / {r.total_pour_water_ml}mL (1:{r.ratio}, {pours_label})",
            grind_str,
            ", ".join(r.tags[:4]) if r.tags else "-",
        )
    console.print(table)


@kb_app.command("list")
def cmd_kb_list(
    category: str | None = typer.Option(
        None,
        "--category",
        help="按分类筛选: devices | drippers | extraction | archetypes | recipes",
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        entries = KnowledgeBase().list_entries(lang=eff_lang, category=category)
        payload = [
            {
                "id": e.id,
                "yaml_id": e.yaml_id,
                "category": e.category,
                "title": e.title,
                "summary": e.summary,
                "lang": e.lang,
            }
            for e in entries
        ]
        if not as_json:
            title = "xBloom 咖啡知识库目录" if eff_lang == "zh" else "xBloom Knowledge Base"
            cols = ("ID", "分类", "标题") if eff_lang == "zh" else ("ID", "Category", "Title")
            table = Table(title=title)
            for col in cols:
                table.add_column(col)
            for e in entries:
                table.add_row(e.yaml_id or e.id, e.category, e.title)
            console.print(table)
            return
        _emit(command="kb.list", ok=True, as_json=True, data={"lang": eff_lang, "entries": payload})
    except Exception as exc:
        _handle_error("kb.list", exc, as_json=as_json)


@kb_app.command("search")
def cmd_kb_search(
    query: str = typer.Argument(...),
    category: str | None = typer.Option(None, "--category"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        hits = KnowledgeBase().search(query, lang=eff_lang, category=category)
        _emit(command="kb.search", ok=True, as_json=as_json, data={"lang": eff_lang, "hits": hits})
    except Exception as exc:
        _handle_error("kb.search", exc, as_json=as_json)


@kb_app.command("archetypes")
def cmd_kb_archetypes(
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        archetypes = KnowledgeBase().list_archetypes()
        if not as_json:
            _print_recipe_table(
                archetypes,
                title="通用手冲原型配方 (Archetypes)" if eff_lang == "zh" else "Starter Archetypes",
                lang=eff_lang,
            )
            return
        _emit(
            command="kb.archetypes",
            ok=True,
            as_json=True,
            data={
                "lang": eff_lang,
                "archetypes": [
                    {**r.model_dump(mode="json"), "display_name": r.localized_name(eff_lang)}
                    for r in archetypes
                ],
            },
        )
    except Exception as exc:
        _handle_error("kb.archetypes", exc, as_json=as_json)


@kb_app.command("recipes")
def cmd_kb_recipes(
    group: str | None = typer.Option(
        None, "--group", help="按子分组筛选: methods | origins | iced | drippers"
    ),
    dripper: str | None = typer.Option(None, "--dripper", help="按滤杯筛选: omni | other | xpod"),
    ratio: float | None = typer.Option(None, "--ratio", help="按粉水比筛选（如 17.0、16.0、15.0）"),
    pours: int | None = typer.Option(None, "--pours", help="按注水段数筛选（如 5、4、3）"),
    tag: str | None = typer.Option(
        None, "--tag", help="按关键词/标签筛选（如 1-17、washed、geisha）"
    ),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        recipes = KnowledgeBase().list_recipes(
            group=group, dripper=dripper, ratio=ratio, pours=pours, tag=tag
        )
        if not as_json:
            _print_recipe_table(
                recipes,
                title="精选冲煮方案库 (Curated Recipes)"
                if eff_lang == "zh"
                else "Curated Brew Recipes",
                lang=eff_lang,
            )
            return
        _emit(
            command="kb.recipes",
            ok=True,
            as_json=True,
            data={
                "lang": eff_lang,
                "count": len(recipes),
                "recipes": [
                    {
                        **r.model_dump(mode="json"),
                        "display_name": r.localized_name(eff_lang),
                        "pour_count": len(r.pours),
                    }
                    for r in recipes
                ],
            },
        )
    except Exception as exc:
        _handle_error("kb.recipes", exc, as_json=as_json)


@kb_app.command("show")
def cmd_kb_show(
    entry_id: str = typer.Argument(..., help="条目相对路径 ID、文件名或 YAML 配方 id。"),
    lang: str | None = typer.Option(None, "--lang", help="输出语言: zh | en"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        entry = KnowledgeBase().show(entry_id, lang=eff_lang)
        _emit(
            command="kb.show",
            ok=True,
            as_json=as_json,
            data=entry,
            human_summary=entry["content"],
            raw_human=True,
        )
    except Exception as exc:
        _handle_error("kb.show", exc, as_json=as_json)


@kb_app.command("export")
def cmd_kb_export(
    recipe_id: str = typer.Argument(..., help="精选方案或原型的 YAML id / 文件名 / 条目 ID。"),
    output: Path | None = typer.Option(None, "-o", "--output", help="导出为本地 YAML 配方文件。"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        _ = load_config()
        indexed = KnowledgeBase().get_recipe(recipe_id)
        yaml_text = indexed.path.read_text(encoding="utf-8")
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(yaml_text, encoding="utf-8")
        _emit(
            command="kb.export",
            ok=True,
            as_json=as_json,
            data={
                "id": indexed.recipe.id,
                "entry_id": indexed.entry_id,
                "source_kind": indexed.source_kind,
                "output_path": str(output) if output else None,
                "recipe": indexed.recipe.model_dump(mode="json"),
            },
            human_summary=yaml_text,
            raw_human=True,
        )
    except Exception as exc:
        _handle_error("kb.export", exc, as_json=as_json)


@community_app.command("search")
def cmd_community_search(
    query: str = typer.Argument("", help="搜索关键词（可留空按热度浏览）。"),
    lang: str | None = typer.Option(None, "--lang", help="查询语言: zh | en"),
    source: str | None = typer.Option(None, "--source", help="来源筛选: official | community"),
    sort: str = typer.Option("likes", "--sort", help="排序: likes | downloads | date"),
    cup: str | None = typer.Option(None, "--cup", help="滤杯筛选: Omni | xPod | Other"),
    limit: int = typer.Option(10, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        items = asyncio.run(
            community_service.search_community_recipes(
                query,
                lang=eff_lang,
                source=source,
                sort=sort,
                cup_types=[cup] if cup else None,
                limit=limit,
            )
        )
        _emit(command="community.search", ok=True, as_json=as_json, data={"recipes": items})
    except Exception as exc:
        _handle_error("community.search", exc, as_json=as_json)


@community_app.command("show")
def cmd_community_show(
    recipe_id: str = typer.Argument(..., help="xBloom 公开配方库 ID（来自 community search）。"),
    lang: str | None = typer.Option(None, "--lang"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        detail = asyncio.run(
            community_service.fetch_community_recipe_detail(recipe_id, lang=eff_lang)
        )
        _emit(command="community.show", ok=True, as_json=as_json, data=detail)
    except Exception as exc:
        _handle_error("community.show", exc, as_json=as_json)


@community_app.command("import")
def cmd_community_import(
    recipe_id: str = typer.Argument(..., help="xBloom 公开配方库 ID。"),
    output: Path | None = typer.Option(None, "-o", "--output", help="保存为本地 YAML 配方文件。"),
    normalize: bool = typer.Option(
        True, "--normalize/--no-normalize", help="自动对齐 float32 研磨提交门。"
    ),
    lang: str | None = typer.Option(None, "--lang"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_lang = _eff_lang(cfg, lang)
        detail = asyncio.run(
            community_service.fetch_community_recipe_detail(recipe_id, lang=eff_lang)
        )
        recipe, notes = community_service.convert_community_detail_to_recipe(
            detail, water_source=cfg.water_source, auto_normalize=normalize
        )
        yaml_text = yaml.safe_dump(
            recipe.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(yaml_text, encoding="utf-8")
        _emit(
            command="community.import",
            ok=True,
            as_json=as_json,
            data={
                "recipe": recipe.model_dump(mode="json"),
                "conversion_notes": notes,
                "output_path": str(output) if output else None,
            },
            human_summary=yaml_text,
            raw_human=True,
        )
    except Exception as exc:
        _handle_error("community.import", exc, as_json=as_json)


@trace_app.command("sanitize")
def cmd_trace_sanitize(
    source: Path = typer.Argument(..., help="原始 BLE JSONL 抓包轨迹路径。"),
    output: Path = typer.Option(
        ..., "-o", "--output", help="脱敏后输出 JSONL 路径（重算有效 CRC16）。"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        summary = sanitize_trace_file(source, output)
        _emit(command="trace.sanitize", ok=True, as_json=as_json, data=summary)
    except Exception as exc:
        _handle_error("trace.sanitize", exc, as_json=as_json)


@data_app.command("init")
def cmd_data_init(as_json: bool = typer.Option(False, "--json")) -> None:
    try:
        cfg = load_config()
        JournalStore(cfg).ensure_dirs()
        _emit(
            command="data.init",
            ok=True,
            as_json=as_json,
            data={"home_dir": str(cfg.home_dir), "initialized": True},
        )
    except Exception as exc:
        _handle_error("data.init", exc, as_json=as_json)


@data_app.command("reindex")
def cmd_data_reindex(as_json: bool = typer.Option(False, "--json")) -> None:
    try:
        cfg = load_config()
        counts = JournalStore(cfg).reindex()
        _emit(command="data.reindex", ok=True, as_json=as_json, data={"counts": counts})
    except Exception as exc:
        _handle_error("data.reindex", exc, as_json=as_json)


@data_app.command("clean")
def cmd_data_clean(
    keep_cards: int | None = typer.Option(
        None,
        "--keep-cards",
        help="保留最新 N 张结果卡缓存（0 表示不裁剪，默认继承 max_cached_cards=30）。",
    ),
    prune_telemetry_days: int | None = typer.Option(
        None,
        "--prune-telemetry-days",
        help="可选：清理超过 N 天且已保存摘要曲线的原始 JSONL 遥测以节省空间（历史卡片仍可随时重绘）。",
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        cfg = load_config()
        eff_keep = cfg.max_cached_cards if keep_cards is None else max(0, keep_cards)
        stats = JournalStore(cfg).clean_storage(
            keep_cards=eff_keep,
            prune_telemetry_days=prune_telemetry_days,
        )
        kb = stats["freed_bytes"] / 1024.0
        summary = (
            f"已清理 {stats['removed_files']} 个冗余/缓存文件，释放 {kb:.1f} KB "
            f"（重复 SVG: {stats['duplicate_svgs_removed']}，旧卡片: {stats['old_cards_removed']}，"
            f"临时方案: {stats['old_plans_removed']}，旧遥测: {stats['old_telemetry_removed']}）"
        )
        _emit(
            command="data.clean",
            ok=True,
            as_json=as_json,
            data=stats,
            human_summary=summary,
        )
    except Exception as exc:
        _handle_error("data.clean", exc, as_json=as_json)
