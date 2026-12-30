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


async def test_mcp_safety_boundary_opt_in_brew_start_and_tools_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "mcp_home"
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    server = build_mcp_server()
    tools = await server.list_tools()
    tool_names = {tool.name for tool in tools}

    # Safety boundary: never expose raw BLE write or retired refine heuristics; expose v3 tools
    assert "raw_ble_write" not in tool_names
    assert "suggest_refinement" not in tool_names
    assert {
        "doctor",
        "device_set_mode",
        "get_brew_context",
        "brew_plan",
        "brew_load",
        "brew_start",
        "brew_result",
        "brew_stop",
        "kb_show",
        "bean_add",
        "kb_list_recipes",
    } <= tool_names

    # 1. kb_show resolves YAML recipe id cleanly
    shown = _extract_tool_json(
        await server.call_tool("kb_show", {"entry_id": "recipe-1-17-five-pour-balanced"})
    )
    assert shown["ok"] is True
    assert shown["yaml_id"] == "recipe-1-17-five-pour-balanced"

    # 2. Missing KB entry returns unified structured JSON error (both error & errors[])
    missing = _extract_tool_json(
        await server.call_tool("kb_show", {"entry_id": "non-existent-entry-xyz"})
    )
    assert missing["ok"] is False
    assert missing["error"]["code"] == "E_NOT_FOUND"
    assert missing["errors"][0]["code"] == "E_NOT_FOUND"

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

    # 4. brew_load on simulator is strictly arm-only and returns transport/simulated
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

    # 5. brew_start MUST fail with E_SAFETY_POLICY when allow_remote_start is false (default)
    denied = _extract_tool_json(
        await server.call_tool("brew_start", {"recipe_yaml": sample_yaml, "transport": "sim"})
    )
    assert denied["ok"] is False
    assert denied["error"]["code"] == "E_SAFETY_POLICY"

    # 6. With opt-in allow_remote_start = true, brew_start + brew_result + brew_stop work end-to-end
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")

    started = _extract_tool_json(
        await server.call_tool(
            "brew_start",
            {
                "recipe_yaml": sample_yaml,
                "bean_yaml": "name: 波奎特绿标水洗\norigin: 巴拿马\nprocess: 水洗\n",
                "card_copy": "预计入口是清亮的柑橘和红茶香，放温后枫糖甜更明显。",
                "transport": "sim",
            },
        )
    )
    assert started["ok"] is True
    assert started["simulated"] is True
    assert started["data"]["start_command_sent"] is True
    brew_id = started["data"]["brew_id"]

    res = _extract_tool_json(await server.call_tool("brew_result", {"brew_id": brew_id}))
    assert res["ok"] is True
    assert res["data"]["card_generated"] is True
    if res["data"]["card_png_path"]:
        assert Path(res["data"]["card_png_path"]).is_file()
        assert res["data"]["card_svg_path"] is None
    else:
        assert Path(res["data"]["card_svg_path"]).is_file()

    stopped = _extract_tool_json(await server.call_tool("brew_stop", {"transport": "sim"}))
    assert stopped["ok"] is True
    assert stopped["data"]["cancelled"] is True

    # 7. device_set_mode + unbiased get_brew_context warnings + request_yaml iced gate
    mode_res = _extract_tool_json(
        await server.call_tool("device_set_mode", {"mode": "auto", "transport": "sim"})
    )
    assert mode_res["ok"] is True
    assert mode_res["data"]["mode"] == "auto"
    assert mode_res["data"]["switched"] is True

    bean_with_warns = (
        "name: MCP 测试豆\norigin: 巴拿马\nvarietal: 瑰夏\nvariety: 波旁\n"
        "process: 水洗\nroast_level: light\nunknown_col: ignored\n"
    )
    ctx_res = _extract_tool_json(
        await server.call_tool("get_brew_context", {"bean_yaml": bean_with_warns})
    )
    assert ctx_res["ok"] is True
    assert ctx_res["menu"]["count"] >= 40
    assert {"W_BEAN_ALIAS_CONFLICT", "W_BEAN_UNKNOWN_FIELDS_IGNORED"} <= {
        w["code"] for w in ctx_res["warnings"]
    }
    ctx_bean_id = ctx_res["bean"]["id"]

    iced_req = (
        f"bean: {ctx_bean_id}\nbase: recipe-omni-iced-1-10-bright-three-pour\nwhy: 冰手冲验证\n"
    )
    iced_denied = _extract_tool_json(
        await server.call_tool(
            "brew_start",
            {"request_yaml": iced_req, "transport": "sim"},
        )
    )
    assert iced_denied["ok"] is False
    assert iced_denied["error"]["code"] == "E_SAFETY_POLICY"
    assert iced_denied["error"]["details"]["requires_ice_confirmation"] is True

    bad_combo = _extract_tool_json(
        await server.call_tool(
            "brew_start",
            {"request_yaml": iced_req, "bean_yaml": bean_with_warns, "transport": "sim"},
        )
    )
    assert bad_combo["ok"] is False
    assert bad_combo["error"]["code"] == "E_SCHEMA"

    iced_started = _extract_tool_json(
        await server.call_tool(
            "brew_start",
            {"request_yaml": iced_req, "ice_ready": True, "transport": "sim"},
        )
    )
    assert iced_started["ok"] is True
    assert iced_started["data"]["brew_started"] is True
