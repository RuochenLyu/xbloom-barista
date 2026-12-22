"""Optional stdio MCP Server (`xbar-mcp`) wrapping ``xbloom_barista.services``.

Safety invariant:
  - NEVER registers ``brew_start`` or ``raw_ble_write``.
  - ``brew_load`` is strictly arm-only and returns explicit ``transport`` + ``simulated`` fields.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from ..config import load_config
from ..knowledge_base.loader import KnowledgeBase
from ..services import brew_service, journal_service, recipe_service


def build_mcp_server() -> Any:
    try:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "The optional 'mcp' extra is required to run `xbar-mcp`. Install via `pip install -e '.[mcp]'`."
        ) from exc

    mcp = FastMCP("xbloom-barista")

    @mcp.tool()
    def doctor() -> str:
        """Check local environment, BLE readiness, transport mode, and unverified hardware flags."""
        return json.dumps(brew_service.run_doctor(load_config()), ensure_ascii=False, indent=2)

    @mcp.tool()
    async def device_status(transport: str | None = None) -> str:
        """Read xBloom Studio status (mode, firmware, water status, current grind size)."""
        cfg = load_config()
        kind, simulated, info = await brew_service.get_device_info(cfg, cli_transport=transport)
        return json.dumps(
            {"transport": kind, "simulated": simulated, "data": info},
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def recipe_validate(recipe_yaml: str) -> str:
        """Run 4-layer offline hardware validation and float32 grind commit gate check."""
        cfg = load_config()
        raw = recipe_service.parse_recipe_text(recipe_yaml)
        recipe, report = recipe_service.validate_from_raw(raw, water_source=cfg.water_source)
        return json.dumps(
            {
                "ok": report.ok,
                "recipe_id": recipe.id if recipe else None,
                "report": report.model_dump(mode="json"),
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def recipe_normalize(recipe_yaml: str) -> str:
        """Explicitly align pour volumes and ratio onto the firmware float32 commit gate."""
        cfg = load_config()
        raw = recipe_service.parse_recipe_text(recipe_yaml)
        normalized, adjustments, report = recipe_service.normalize_from_raw(
            raw, water_source=cfg.water_source
        )
        return json.dumps(
            {
                "recipe": normalized.model_dump(mode="json"),
                "adjustments": adjustments,
                "commit_gate_passed": report.commit_gate_passed,
            },
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    async def brew_load(
        recipe_yaml: str,
        transport: str | None = None,
        auto_switch_pro: bool = False,
    ) -> str:
        """Arm/load a validated recipe onto xBloom Studio (NEVER starts hot water; user confirms on machine)."""
        cfg = load_config()
        raw = recipe_service.parse_recipe_text(recipe_yaml)
        kind, simulated, result = await brew_service.load_recipe_to_device(
            cfg, raw, cli_transport=transport, auto_switch_pro=auto_switch_pro
        )
        return json.dumps(
            {"transport": kind, "simulated": simulated, "data": result},
            ensure_ascii=False,
            indent=2,
        )

    @mcp.tool()
    def get_brew_context(bean_id: str | None = None, iced: bool = False) -> str:
        """Fetch bean details, past brew history, similar high-rated cups, archetypes, and device bounds."""
        ctx = journal_service.build_agent_context(load_config(), bean_id=bean_id, iced=iced)
        return json.dumps(ctx, ensure_ascii=False, indent=2)

    @mcp.tool()
    def kb_search(query: str) -> str:
        """Search the shared xBloom Studio coffee extraction knowledge base."""
        return json.dumps({"hits": KnowledgeBase().search(query)}, ensure_ascii=False, indent=2)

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
        """Record tasting feedback for a brew and return the updated brew record."""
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
        return json.dumps(updated.model_dump(mode="json"), ensure_ascii=False, indent=2)

    @mcp.tool()
    def suggest_refinement(brew_id: str) -> str:
        """Run the deterministic single-variable refinement engine on a tasted brew."""
        suggestion = journal_service.suggest_refinement(load_config(), brew_id)
        return json.dumps(suggestion.model_dump(mode="json"), ensure_ascii=False, indent=2)

    return mcp


def main() -> None:
    try:
        server = build_mcp_server()
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from exc
    server.run()
