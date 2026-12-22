"""Contract & safety tests for the optional stdio MCP server (`xbar-mcp`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from xbloom_barista.mcp.server import build_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[1]


def _extract_tool_json(result: object) -> dict:
    # mcp 2.x CallToolResult exposes `.content`; mcp 1.x returns list[ContentBlock] or (list, raw)
    content = getattr(result, "content", None)
    if content is not None:
        result = content
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, list) and result:
        first = result[0]
        text = getattr(first, "text", None) or str(first)
        return json.loads(text)
    if isinstance(result, str):
        return json.loads(result)
    raise AssertionError(f"Unexpected MCP tool result shape: {type(result)!r}")


async def test_mcp_never_registers_brew_start_and_handles_tools_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XBAR_HOME", str(tmp_path / "mcp_home"))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    server = build_mcp_server()
    tools = await server.list_tools()
    tool_names = {tool.name for tool in tools}

    # Safety boundary: never expose start or raw BLE write
    assert "brew_start" not in tool_names
    assert "raw_ble_write" not in tool_names
    assert {"doctor", "brew_load", "kb_show", "bean_add", "kb_list_recipes"} <= tool_names

    # 1. kb_show resolves YAML recipe id cleanly
    shown = _extract_tool_json(
        await server.call_tool("kb_show", {"entry_id": "recipe-1-17-five-pour-balanced"})
    )
    assert shown["ok"] is True
    assert shown["yaml_id"] == "recipe-1-17-five-pour-balanced"

    # 2. Missing KB entry returns structured JSON error instead of crashing
    missing = _extract_tool_json(
        await server.call_tool("kb_show", {"entry_id": "non-existent-entry-xyz"})
    )
    assert missing["ok"] is False
    assert missing["error"]["code"] == "E_NOT_FOUND"

    # 3. bean_add persists a coffee bean
    bean_res = _extract_tool_json(
        await server.call_tool(
            "bean_add",
            {
                "bean_yaml": "name: MCP Ethiopia\norigin: Ethiopia\nprocess: Washed\nroast_level: light\n"
            },
        )
    )
    assert bean_res["ok"] is True
    assert bean_res["bean"]["name"] == "MCP Ethiopia"

    # 4. brew_load on simulator is arm-only and returns transport/simulated
    sample_yaml = (REPO_ROOT / "examples/recipes/ethiopia-washed-v1.yaml").read_text(
        encoding="utf-8"
    )
    load_res = _extract_tool_json(
        await server.call_tool("brew_load", {"recipe_yaml": sample_yaml, "transport": "sim"})
    )
    assert load_res["ok"] is True
    assert load_res["transport"] == "sim"
    assert load_res["simulated"] is True
    assert load_res["data"]["state"] == "ARMED"
    assert load_res["data"]["start_command_sent"] is False
