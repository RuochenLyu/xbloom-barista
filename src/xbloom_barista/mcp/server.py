"""Optional stdio MCP Server (`xbar-mcp`) wrapping ``xbloom_barista.services``.

Safety invariant:
  - NEVER registers ``brew_start`` or ``raw_ble_write``.
  - ``brew_load`` is strictly arm-only and returns explicit ``transport`` + ``simulated`` fields.
  - Every tool catches ``XBarError`` and Pydantic ``ValidationError`` into a structured JSON error
    envelope so agents never lose error codes or recovery hints.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError

from ..config import load_config
from ..domain.errors import ErrorCode, XBarError
from ..i18n import resolve_lang
from ..knowledge_base.loader import KnowledgeBase
from ..services import brew_service, community_service, journal_service, recipe_service


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _format_mcp_error(exc: Exception) -> str:
    if isinstance(exc, XBarError):
        return _dump({"ok": False, "error": exc.to_dict()})
    if isinstance(exc, ValidationError):
        return _dump(
            {
                "ok": False,
                "error": {
                    "code": ErrorCode.E_SCHEMA.value,
                    "message": str(exc),
                    "details": exc.errors(),
                    "retryable": False,
                },
            }
        )
    return _dump(
        {
            "ok": False,
            "error": {
                "code": ErrorCode.E_INTERNAL.value,
                "message": str(exc),
                "retryable": False,
            },
        }
    )


def _run_sync(fn: Callable[[], dict[str, Any]]) -> str:
    try:
        return _dump(fn())
    except Exception as exc:
        return _format_mcp_error(exc)


async def _run_async(fn: Callable[[], Awaitable[dict[str, Any]]]) -> str:
    try:
        return _dump(await fn())
    except Exception as exc:
        return _format_mcp_error(exc)


def build_mcp_server() -> Any:
    try:
        from mcp.server.mcpserver import MCPServer as _ServerCls  # type: ignore[import-not-found]
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as _ServerCls  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "The optional 'mcp' extra is required to run `xbar-mcp`. Install via `pip install -e '.[mcp]'`."
            ) from exc

    mcp = _ServerCls("xbloom-barista")

    @mcp.tool()
    def doctor(lang: str | None = None, redact: bool = False) -> str:
        """检查本地环境、BLE 可用性、传输模式与待验收硬件能力 / Check environment & BLE readiness."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            return {"ok": True, **brew_service.run_doctor(cfg, lang=eff_lang, redact=redact)}

        return _run_sync(_impl)

    @mcp.tool()
    async def device_status(transport: str | None = None) -> str:
        """读取 xBloom Studio 当前状态（模式、固件、水量、研磨度）/ Read machine status."""

        async def _impl() -> dict[str, Any]:
            cfg = load_config()
            kind, simulated, info = await brew_service.get_device_info(cfg, cli_transport=transport)
            return {"ok": True, "transport": kind, "simulated": simulated, "data": info}

        return await _run_async(_impl)

    @mcp.tool()
    def recipe_validate(recipe_yaml: str) -> str:
        """执行 4 层离线硬件校验与 float32 研磨提交门验证 / Run 4-layer offline validation."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            raw = recipe_service.parse_recipe_text(recipe_yaml)
            recipe, report = recipe_service.validate_from_raw(raw, water_source=cfg.water_source)
            return {
                "ok": report.ok,
                "recipe_id": recipe.id if recipe else None,
                "report": report.model_dump(mode="json"),
            }

        return _run_sync(_impl)

    @mcp.tool()
    def recipe_normalize(recipe_yaml: str) -> str:
        """显式对齐注水量与粉水比以满足固件 float32 提交门 / Align recipe onto float32 commit gate."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            raw = recipe_service.parse_recipe_text(recipe_yaml)
            normalized, adjustments, report = recipe_service.normalize_from_raw(
                raw, water_source=cfg.water_source
            )
            return {
                "ok": True,
                "recipe": normalized.model_dump(mode="json"),
                "adjustments": adjustments,
                "commit_gate_passed": report.commit_gate_passed,
            }

        return _run_sync(_impl)

    @mcp.tool()
    async def brew_load(
        recipe_yaml: str,
        transport: str | None = None,
        auto_switch_pro: bool = False,
        lang: str | None = None,
    ) -> str:
        """向 xBloom Studio 推送仅上膛配方（永不自动启动热水，需机身物理确认）/ Arm-only recipe load."""

        async def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            raw = recipe_service.parse_recipe_text(recipe_yaml)
            kind, simulated, result = await brew_service.load_recipe_to_device(
                cfg,
                raw,
                cli_transport=transport,
                auto_switch_pro=auto_switch_pro,
                lang=eff_lang,
            )
            return {
                "ok": True,
                "transport": kind,
                "simulated": simulated,
                "data": result,
                "warnings": result.get("warnings") or [],
            }

        return await _run_async(_impl)

    @mcp.tool()
    def bean_add(bean_yaml: str) -> str:
        """保存识别出的咖啡豆档案到 XBAR_HOME / Save an identified coffee bean profile."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            raw = recipe_service.parse_recipe_text(bean_yaml)
            bean = journal_service.add_bean(cfg, raw)
            return {"ok": True, "bean": bean.model_dump(mode="json")}

        return _run_sync(_impl)

    @mcp.tool()
    def get_brew_context(
        bean_id: str | None = None, iced: bool = False, lang: str | None = None
    ) -> str:
        """获取豆子信息、历史冲煮、高分相似杯、推荐原型/方案与硬件约束 / Assemble AI barista context."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            ctx = journal_service.build_agent_context(
                cfg, bean_id=bean_id, iced=iced, lang=eff_lang
            )
            return {"ok": True, **ctx}

        return _run_sync(_impl)

    @mcp.tool()
    def kb_search(query: str, lang: str | None = None) -> str:
        """检索中英文双语 xBloom Studio 咖啡知识库与冲煮方案 / Search bilingual coffee knowledge base."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            return {
                "ok": True,
                "lang": eff_lang,
                "hits": KnowledgeBase().search(query, lang=eff_lang),
            }

        return _run_sync(_impl)

    @mcp.tool()
    def kb_show(entry_id: str, lang: str | None = None) -> str:
        """读取知识库完整文档或完整精选配方 YAML（支持相对 ID、文件名或 YAML id）/ Read full KB guide or recipe."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            return {"ok": True, **KnowledgeBase().show(entry_id, lang=eff_lang)}

        return _run_sync(_impl)

    @mcp.tool()
    def kb_list_recipes(
        group: str | None = None,
        dripper: str | None = None,
        ratio: float | None = None,
        pours: int | None = None,
        tag: str | None = None,
        lang: str | None = None,
    ) -> str:
        """列出并筛选知识库中经过 CI 校验的精选冲煮方案与通用原型 / List & filter curated brew recipes."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            kb = KnowledgeBase()

            archetypes = [] if group else kb.list_archetypes()
            if dripper:
                d_low = dripper.strip().lower()
                archetypes = [r for r in archetypes if r.dripper == d_low]
            if ratio is not None:
                archetypes = [r for r in archetypes if abs(r.ratio - ratio) < 0.05]
            if pours is not None:
                archetypes = [r for r in archetypes if len(r.pours) == pours]
            if tag:
                t_low = tag.strip().lower()
                archetypes = [
                    r
                    for r in archetypes
                    if any(t_low in tk.lower() for tk in r.tags)
                    or t_low in r.id.lower()
                    or t_low in r.name.lower()
                ]

            return {
                "ok": True,
                "lang": eff_lang,
                "archetypes": [
                    {
                        "id": r.id,
                        "name": r.localized_name(eff_lang),
                        "dripper": r.dripper,
                        "dose_g": r.dose_g,
                        "ratio": r.ratio,
                        "pour_count": len(r.pours),
                        "tags": r.tags,
                    }
                    for r in archetypes
                ],
                "recipes": [
                    {
                        "id": r.id,
                        "name": r.localized_name(eff_lang),
                        "dripper": r.dripper,
                        "dose_g": r.dose_g,
                        "ratio": r.ratio,
                        "pour_count": len(r.pours),
                        "tags": r.tags,
                    }
                    for r in kb.list_recipes(
                        group=group, dripper=dripper, ratio=ratio, pours=pours, tag=tag
                    )
                ],
            }

        return _run_sync(_impl)

    @mcp.tool()
    async def community_search(
        query: str = "",
        source: str | None = None,
        limit: int = 8,
        lang: str | None = None,
    ) -> str:
        """免登录检索 xBloom 官方与公开社区配方库 / Search xBloom public official & community recipes."""

        async def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            items = await community_service.search_community_recipes(
                query, lang=eff_lang, source=source, limit=limit
            )
            return {"ok": True, "lang": eff_lang, "recipes": items}

        return await _run_async(_impl)

    @mcp.tool()
    async def community_get_recipe(recipe_id: str, lang: str | None = None) -> str:
        """获取 xBloom 公开配方库单条配方的完整分段参数并转为校验通过的 xbar 配方 / Fetch & convert hub recipe."""

        async def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            detail = await community_service.fetch_community_recipe_detail(recipe_id, lang=eff_lang)
            recipe, notes = community_service.convert_community_detail_to_recipe(
                detail, water_source=cfg.water_source, auto_normalize=True
            )
            return {
                "ok": True,
                "detail": detail,
                "converted_recipe": recipe.model_dump(mode="json"),
                "conversion_notes": notes,
            }

        return await _run_async(_impl)

    @mcp.tool()
    def journal_feedback(
        brew_id: str,
        notes: str,
        overall: int | None = None,
        acidity: int = 0,
        sweetness: int = 0,
        bitterness: int = 0,
        body: int = 0,
        defects: list[str] | None = None,
    ) -> str:
        """记录一杯手冲的品鉴反馈并更新日志 / Record structured tasting feedback for a brew."""

        def _impl() -> dict[str, Any]:
            updated = journal_service.record_tasting_feedback(
                load_config(),
                brew_id,
                {
                    "overall": overall,
                    "balance": {
                        "acidity": acidity,
                        "sweetness": sweetness,
                        "bitterness": bitterness,
                        "body": body,
                    },
                    "defects": defects or [],
                    "raw_feedback": notes,
                },
            )
            return {"ok": True, "brew": updated.model_dump(mode="json")}

        return _run_sync(_impl)

    @mcp.tool()
    def suggest_refinement(brew_id: str, lang: str | None = None) -> str:
        """基于品鉴记录运行确定性单变量微调引擎 / Run deterministic single-variable refinement."""

        def _impl() -> dict[str, Any]:
            cfg = load_config()
            eff_lang = resolve_lang(lang, cfg.language)
            suggestion = journal_service.suggest_refinement(cfg, brew_id, lang=eff_lang)
            return {"ok": True, **suggestion.model_dump(mode="json")}

        return _run_sync(_impl)

    return mcp


def main() -> None:
    try:
        server = build_mcp_server()
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from exc
    server.run()
