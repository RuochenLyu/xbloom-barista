"""Tests for v3 LLM-first barista decision flow: unbiased menu, parameter-rich memory,
surgical float32 gate solver, soft guardrails (`E_NEEDS_REASON`), physical dedup, frozen plans,
unified ice-ready gate, and MCP parity.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from xbloom_barista.cli.main import app
from xbloom_barista.config import AppConfig, load_config
from xbloom_barista.domain.errors import ErrorCode, XBarError
from xbloom_barista.domain.models import (
    BrewDecisionRecord,
    BrewExecution,
    BrewRecord,
    Recipe,
)
from xbloom_barista.knowledge_base.loader import KnowledgeBase
from xbloom_barista.services import brew_service, decision_service, journal_service
from xbloom_barista.storage.journal import JournalStore
from xbloom_barista.validation.validator import physical_recipe_hash

runner = CliRunner()


def _make_brew_record(
    recipe: Recipe,
    *,
    brew_id: str,
    bean_id: str,
    created_at: datetime | None = None,
    status: str = "completed",
    simulated: bool = False,
    decision: BrewDecisionRecord | None = None,
) -> BrewRecord:
    return BrewRecord(
        id=brew_id,
        created_at=created_at or datetime.now(UTC),
        bean_id=bean_id,
        days_off_roast=20,
        recipe_id=recipe.id,
        recipe_hash=f"sha256:{brew_id}",
        recipe_snapshot=recipe.model_dump(mode="json"),
        compiled_summary={"wire_total_ml": recipe.total_pour_water_ml},
        execution=BrewExecution(
            transport="sim" if simulated else "ble",
            simulated=simulated,
            status=status,  # type: ignore[arg-type]
            planned_water_ml=recipe.total_pour_water_ml,
            reported_water_ml=float(recipe.total_pour_water_ml),
            start_command_sent=True,
            start_mode="remote",
            watch_end_reason="brew_completed" if status == "completed" else None,
        ),
        decision=decision,
    )


def test_menu_is_unbiased_complete_and_within_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "menu_home"
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    eth_yaml = "name: 花魁王 G1\norigin: 埃塞俄比亚\nprocess: 水洗\nroast_level: light\n"
    brz_yaml = "name: 巴西摩吉安娜\norigin: 巴西\nprocess: 日晒\nroast_level: dark\n"

    r_eth = runner.invoke(app, ["context", "--menu", "--bean-file", "-", "--json"], input=eth_yaml)
    r_brz = runner.invoke(app, ["context", "--menu", "--bean-file", "-", "--json"], input=brz_yaml)
    assert r_eth.exit_code == 0, r_eth.stdout
    assert r_brz.exit_code == 0, r_brz.stdout
    assert len(r_eth.stdout.encode("utf-8")) <= 10_240

    d_eth = json.loads(r_eth.stdout)["data"]
    d_brz = json.loads(r_brz.stdout)["data"]
    # Menu MUST be byte-identical regardless of bean (zero scoring / anchor bias)
    assert d_eth["menu"]["text"] == d_brz["menu"]["text"]
    assert d_eth["menu"]["count"] >= 40
    assert "recipe-four-six-sweet-5pour" in d_eth["menu"]["text"]
    assert "recipe-samo-bloom-low-temp-aroma" in d_eth["menu"]["text"]
    assert "recipe-anaerobic-washed-clean-four-pour" in d_eth["menu"]["text"]
    assert "plan" not in d_eth  # No pre-baked winner to anchor the LLM

    # Default `xbar context` (without `--menu`) returns the exact same unbiased menu
    r_default = runner.invoke(app, ["context", "--bean-file", "-", "--json"], input=eth_yaml)
    assert r_default.exit_code == 0, r_default.stdout
    assert json.loads(r_default.stdout)["data"]["menu"]["text"] == d_eth["menu"]["text"]

    # Invalid dripper fails loudly with E_SCHEMA
    r_bad = runner.invoke(
        app,
        ["context", "--dripper", "invalid", "--bean-file", "-", "--json"],
        input=eth_yaml,
    )
    assert r_bad.exit_code == 2
    assert json.loads(r_bad.stdout)["errors"][0]["code"] == "E_SCHEMA"


def test_memory_baseline_cross_batch_and_idempotent_notes_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "mem_home"
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    cfg = load_config(home_dir)
    store = JournalStore(cfg)
    kb = KnowledgeBase()
    base_rec = kb.get_recipe("recipe-ethiopia-yirgacheffe-floral").recipe
    alt_rec = kb.get_recipe("recipe-samo-bloom-low-temp-aroma").recipe

    # Bean A (other bean) with unrated negative feedback (overall=None!) must still surface in taste_notes
    bean_a = journal_service.add_bean(
        cfg,
        {
            "name": "柠檬树红蜜",
            "roaster": "Om",
            "origin": "尼加拉瓜",
            "process": "红蜜",
            "roast_level": "light",
            "roast_date": "2026-12-02",
        },
    )
    rec_a = _make_brew_record(
        base_rec,
        brew_id="brew_BEANA001",
        bean_id=bean_a.id,
        created_at=datetime.now(UTC) - timedelta(days=2),
    )
    store.save_brew(rec_a)
    journal_service.record_tasting_feedback(
        cfg,
        rec_a.id,
        {"overall": None, "defects": ["sour"], "raw_feedback": "放凉偏酸，想要甜感强一点"},
    )
    # Notes-only follow-up appends idempotently & preserves prior defects
    journal_service.record_tasting_feedback(
        cfg, rec_a.id, {"overall": None, "defects": [], "raw_feedback": "放凉偏酸，想要甜感强一点"}
    )
    journal_service.record_tasting_feedback(
        cfg, rec_a.id, {"overall": None, "defects": [], "raw_feedback": "尾韵还算干净"}
    )
    updated_a = store.get_brew(rec_a.id)
    assert updated_a.tasting is not None
    assert updated_a.tasting.defects == ["sour"]
    assert updated_a.tasting.raw_feedback == "放凉偏酸，想要甜感强一点\n尾韵还算干净"

    # Bean B (two batches): old batch + new batch with reliable baseline + unrated explore cup on top
    bean_b_old = journal_service.add_bean(
        cfg,
        {
            "name": "花魁王 G1",
            "roaster": "Om",
            "origin": "埃塞俄比亚",
            "process": "水洗",
            "roast_level": "light",
            "roast_date": "2026-11-20",
        },
    )
    store.save_brew(
        _make_brew_record(
            base_rec,
            brew_id="brew_BOLD001",
            bean_id=bean_b_old.id,
            created_at=datetime.now(UTC) - timedelta(days=10),
        )
    )
    bean_b_new = journal_service.add_bean(
        cfg,
        {
            "name": "花魁王 G1",
            "roaster": "Om",
            "origin": "埃塞俄比亚",
            "process": "水洗",
            "roast_level": "light",
            "roast_date": "2026-12-10",
        },
    )
    assert bean_b_new.id != bean_b_old.id

    cup_good = _make_brew_record(
        base_rec,
        brew_id="brew_BGOOD01",
        bean_id=bean_b_new.id,
        created_at=datetime.now(UTC) - timedelta(hours=24),
        decision=BrewDecisionRecord(
            base=base_rec.id,
            root=base_rec.id,
            root_grind_size=54,
            intent="new",
            why="四段花香基准",
            physical_hash=physical_recipe_hash(base_rec),
        ),
    )
    cup_explore = _make_brew_record(
        alt_rec,
        brew_id="brew_BEXP001",
        bean_id=bean_b_new.id,
        created_at=datetime.now(UTC) - timedelta(hours=2),
        decision=BrewDecisionRecord(
            base=alt_rec.id,
            root=alt_rec.id,
            root_grind_size=54,
            intent="explore",
            why="尝鲜低温闷蒸",
            physical_hash=physical_recipe_hash(alt_rec),
        ),
    )
    store.save_brew(cup_good)
    store.save_brew(cup_explore)

    ctx = journal_service.build_menu_context(cfg, bean_id=bean_b_new.id)
    # Baseline skips unrated explore cup and picks cup_good!
    assert ctx["baseline"]["brew"] == "brew_BGOOD01"
    assert any(s["reason"] == "explore_unrated" for s in ctx["baseline"]["skipped"])
    # Cross-batch history surfaces old batch cleanly
    assert len(ctx["other_batches"]) == 1 and ctx["other_batches"][0]["brew"] == "brew_BOLD001"
    # Unrated cross-bean negative quote appears in taste_notes!
    assert any("放凉偏酸" in n["said"] for n in ctx["taste_notes"])
    # History items carry actual compact parameters
    assert any("54@100" in c["p"] for c in ctx["cups"])


def test_decision_resolver_surgical_gate_soft_guardrails_and_explore_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "dec_home"
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    cfg = load_config(home_dir)
    store = JournalStore(cfg)
    bean = journal_service.add_bean(
        cfg,
        {"name": "玫瑰草莓", "origin": "埃塞俄比亚", "process": "酵素水洗", "roast_level": "light"},
    )

    # 1. Valid `base + set` with temp_shift + per-pour `at` (Samo 65°C bloom) compiles cleanly with 0 outliers
    res = decision_service.resolve_request(
        cfg,
        {
            "bean": bean.id,
            "base": "recipe-anaerobic-washed-clean-four-pour",
            "set": {
                "grind": 62,
                "at": {1: {"temperature": 65, "pause_s": 45}},
            },
            "why": "酵素水洗略调粗防过萃，首段 65°C 低温闷蒸锁花果香",
        },
    )
    assert res.recipe.grinder.size == 62
    assert res.recipe.pours[0].temperature == 65
    assert res.recipe.pours[0].pause_s == 45
    assert res.recipe.total_pour_water_ml == 240
    assert res.outliers == []

    # 2. Untouched curated library recipes NEVER trigger soft guardrails (including Samo 65°C bloom),
    # and non-15g curated bases require explicit `set.dose_g` to prevent accidental 20g floods onto 15g coffee.
    with pytest.raises(XBarError) as exc_non15:
        decision_service.resolve_request(
            cfg, {"bean": bean.id, "base": "recipe-kasuya-devil-temp-drop-20g"}
        )
    assert exc_non15.value.code == ErrorCode.E_SCHEMA
    assert exc_non15.value.path == "set.dose_g"

    for item in KnowledgeBase()._load_indexed_recipes():
        r = item.recipe
        if r.planned_water_ml > 500:
            continue
        req_cur: dict[str, Any] = {"base": r.id}
        if r.dose_g != 15:
            req_cur["set"] = {"dose_g": r.dose_g}
        ok_plan = decision_service.resolve_request(cfg, req_cur)
        assert ok_plan.outliers == [], f"Curated {r.id} unexpectedly flagged: {ok_plan.outliers}"

    # 3. Contradictory ratio + pour total fails fast with verified compilable fixes (NO silent distortion!)
    with pytest.raises(XBarError) as exc_inc:
        decision_service.resolve_request(
            cfg,
            {
                "bean": bean.id,
                "base": "recipe-anaerobic-washed-clean-four-pour",
                "set": {
                    "ratio": 16.0,
                    "pours": [
                        {"volume_ml": 45, "temperature": 90, "pattern": "spiral", "pause_s": 30},
                        {"volume_ml": 65, "temperature": 89, "pattern": "circular", "pause_s": 15},
                        {"volume_ml": 60, "temperature": 88, "pattern": "center", "pause_s": 0},
                    ],
                },
                "why": "故意写错总水量 170mL 配 1:16",
            },
        )
    assert exc_inc.value.code == ErrorCode.E_RECIPE_INCONSISTENT
    assert "keep_pours" in exc_inc.value.details["fixes"]
    assert "keep_ratio" in exc_inc.value.details["fixes"]

    # 4. All 6 soft guardrails fire on extreme custom recipe -> confirming them passes!
    extreme_req = {
        "bean": bean.id,
        "recipe": {
            "dripper": "omni",
            "dose_g": 8,
            "ratio": 20.0,
            "grinder": {"enabled": True, "size": 5, "rpm": 100},
            "pours": [
                {
                    "volume_ml": 160,
                    "temperature": 40,
                    "flow_ml_s": 3.0,
                    "pattern": "center",
                    "pause_s": 0,
                }
            ],
        },
        "why": "极端参数测试",
    }
    with pytest.raises(XBarError) as exc_out:
        decision_service.resolve_request(cfg, extreme_req)
    assert exc_out.value.code == ErrorCode.E_NEEDS_REASON
    flagged = {o["code"] for o in exc_out.value.details["outliers"]}
    assert flagged == {"dose", "grind", "ratio", "temp", "structure", "chunk"}

    confirmed = decision_service.resolve_request(
        cfg, {**extreme_req, "confirm_outliers": sorted(flagged)}
    )
    assert confirmed.recipe.grinder.size == 5

    # 5. Strict validation rejects boolean keys in `at`, `base: last`, and `recipe` + `base`
    for bad_req in (
        {"base": "last"},
        {"base": "recipe-anaerobic-washed-clean-four-pour", "recipe": {"dose_g": 15}},
        {
            "base": "recipe-anaerobic-washed-clean-four-pour",
            "set": {"at": {True: {"temperature": 88}}},
        },
        {"base": "recipe-anaerobic-washed-clean-four-pour", "unknown_xyz": 1},
    ):
        with pytest.raises(XBarError) as exc_bad:
            decision_service.resolve_request(cfg, bad_req)
        assert exc_bad.value.code == ErrorCode.E_SCHEMA

    # 6. `intent: explore` rejects pure grind-only tweak identical in structure to baseline
    kb_r = KnowledgeBase().get_recipe("recipe-ethiopia-yirgacheffe-floral").recipe
    store.save_brew(_make_brew_record(kb_r, brew_id="brew_EXPLBASE1", bean_id=bean.id))
    with pytest.raises(XBarError) as exc_exp:
        decision_service.resolve_request(
            cfg,
            {
                "bean": bean.id,
                "base": "brew_EXPLBASE1",
                "set": {"grind": 56},
                "intent": "explore",
                "why": "只调 2 格研磨假装换冲法",
            },
        )
    assert exc_exp.value.code == ErrorCode.E_RECIPE_INCONSISTENT

    # Genuine structure switch succeeds with `intent: explore`
    ok_exp = decision_service.resolve_request(
        cfg,
        {
            "bean": bean.id,
            "base": "recipe-four-six-sweet-5pour",
            "intent": "explore",
            "why": "从四段花香换成 4:6 五段甜感结构",
        },
    )
    assert ok_exp.intent == "explore"


def test_physical_dedup_frozen_plan_and_unified_ice_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "v3_e2e_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    cfg = AppConfig(home_dir=home_dir, allow_remote_start=True)

    bean = journal_service.add_bean(
        cfg,
        {
            "name": "翡翠庄园绿标钻石山",
            "origin": "巴拿马",
            "process": "水洗",
            "roast_level": "light",
        },
    )

    # 1. `brew plan --request -` freezes immutable plan_id (never touches BLE / never emits 8002)
    req_yaml = yaml.safe_dump(
        {
            "bean": bean.id,
            "base": "recipe-panama-geisha-tea-clarity",
            "set": {"grind": 56},
            "why": "微调粗一格提茶感清澈度",
            "card_copy": "预计入口清亮柑橘与茶感回甘。",
        },
        allow_unicode=True,
    )
    r_plan = runner.invoke(app, ["brew", "plan", "--request", "-", "--json"], input=req_yaml)
    assert r_plan.exit_code == 0, r_plan.stdout
    plan_env = json.loads(r_plan.stdout)
    assert plan_env["data"]["contains_start_opcode"] is False
    plan_id = plan_env["data"]["plan_id"]

    # 2. `brew load --plan` is strictly arm-only and stores decision provenance
    r_load = runner.invoke(app, ["brew", "load", "--plan", plan_id, "--transport", "sim", "--json"])
    assert r_load.exit_code == 0, r_load.stdout
    load_data = json.loads(r_load.stdout)["data"]
    assert load_data["start_command_sent"] is False
    assert load_data["resolved"]["plan_id"] == plan_id

    # 3. `brew start --plan` executes exact frozen recipe; rewording recipe name STILL triggers physical dedup!
    r_start = runner.invoke(
        app, ["brew", "start", "--plan", plan_id, "--transport", "sim", "--no-png", "--json"]
    )
    assert r_start.exit_code == 0, r_start.stdout
    start_data = json.loads(r_start.stdout)["data"]
    assert start_data["brew_started"] is True
    first_brew_id = start_data["brew_id"]

    # Re-submit physically identical recipe with DIFFERENT name/notes -> MUST deduplicate!
    reworded = dict(plan_env["data"]["recipe"])
    reworded["id"] = "totally-different-id"
    reworded["name"] = "换个名字绕过防重"
    reworded["notes"] = "改了备注"
    assert (
        physical_recipe_hash(Recipe.model_validate(reworded))
        == plan_env["data"]["resolved"]["physical_hash"]
    )
    import asyncio

    _, _, dup_res = asyncio.run(
        brew_service.start_brew_on_device(cfg, reworded, cli_transport="sim", export_png=False)
    )
    assert dup_res["deduplicated"] is True and dup_res["brew_id"] == first_brew_id

    # 4. Unified ice_ready gate enforced on BOTH `--request`, `--plan`, and explicit iced YAML
    iced_req = yaml.safe_dump(
        {"bean": bean.id, "base": "recipe-omni-iced-1-10-bright-three-pour", "why": "冰手冲"},
        allow_unicode=True,
    )
    r_ice_plan = runner.invoke(app, ["brew", "plan", "--request", "-", "--json"], input=iced_req)
    assert r_ice_plan.exit_code == 0, r_ice_plan.stdout
    ice_plan_id = json.loads(r_ice_plan.stdout)["data"]["plan_id"]

    r_ice_denied = runner.invoke(
        app, ["brew", "start", "--plan", ice_plan_id, "--transport", "sim", "--json"]
    )
    assert r_ice_denied.exit_code == 3
    assert (
        json.loads(r_ice_denied.stdout)["errors"][0]["details"]["requires_ice_confirmation"] is True
    )

    r_ice_ok = runner.invoke(
        app,
        [
            "brew",
            "start",
            "--plan",
            ice_plan_id,
            "--ice-ready",
            "--transport",
            "sim",
            "--no-png",
            "--json",
        ],
    )
    assert r_ice_ok.exit_code == 0, r_ice_ok.stdout
    assert json.loads(r_ice_ok.stdout)["data"]["brew_started"] is True

    # `brew load` on iced recipe does NOT block, only emits W_ICE_REQUIRED
    r_ice_load = runner.invoke(
        app, ["brew", "load", "--plan", ice_plan_id, "--transport", "sim", "--json"]
    )
    assert r_ice_load.exit_code == 0
    assert any(w["code"] == "W_ICE_REQUIRED" for w in json.loads(r_ice_load.stdout)["warnings"])


async def test_mcp_v3_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home_dir = tmp_path / "v3_mcp_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    cfg = AppConfig(home_dir=home_dir, allow_remote_start=True)
    bean = journal_service.add_bean(
        cfg,
        {
            "name": "翡翠庄园绿标钻石山",
            "origin": "巴拿马",
            "process": "水洗",
            "roast_level": "light",
        },
    )

    # MCP parity: get_brew_context(menu=True) + brew_plan + brew_start(plan_id=...)
    mcp_mod = pytest.importorskip("mcp")
    assert mcp_mod is not None
    from xbloom_barista.mcp.server import build_mcp_server

    server = build_mcp_server()
    tools = {t.name for t in await server.list_tools()}
    assert "brew_plan" in tools

    def _parse(res: Any) -> dict[str, Any]:
        c = getattr(res, "content", res)
        if isinstance(c, tuple):
            c = c[0]
        return json.loads(getattr(c[0], "text", str(c[0])))

    ctx_m = _parse(await server.call_tool("get_brew_context", {"bean_id": bean.id, "menu": True}))
    assert ctx_m["ok"] is True and ctx_m["menu"]["count"] >= 40

    bp_m = _parse(
        await server.call_tool(
            "brew_plan",
            {
                "request_yaml": yaml.safe_dump(
                    {
                        "bean": bean.id,
                        "base": "recipe-four-six-bright-5pour",
                        "why": "MCP 预览 4:6 明亮五段",
                    },
                    allow_unicode=True,
                )
            },
        )
    )
    assert bp_m["ok"] is True and bp_m["contains_start_opcode"] is False
    bs_m = _parse(
        await server.call_tool(
            "brew_start",
            {"plan_id": bp_m["plan_id"], "transport": "sim", "background": False},
        )
    )
    assert bs_m["ok"] is True and bs_m["data"]["brew_started"] is True


def test_review_regressions_safety_dedup_integrity_and_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression suite covering every P1/P2 finding from dual-model Codex Astra + Claude Fable review."""
    import asyncio

    from xbloom_barista.device.session import DeviceSession
    from xbloom_barista.device.state_machine import BrewState
    from xbloom_barista.domain import spec
    from xbloom_barista.transport.simulator import SimTransport

    home_dir = tmp_path / "rev_home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    cfg = AppConfig(home_dir=home_dir, allow_remote_start=True)
    store = JournalStore(cfg)

    # 1. Bean dedup: pure normalized (name, roaster[, roast_date]) match, W_BEAN_PROCESS_DIFFERS & fork: true
    b_old = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标", "roaster": "Om", "process": "水洗", "roast_date": "2026-12-02"},
    )
    b_new = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标", "roaster": "Om", "process": "washed", "roast_date": "2026-12-10"},
    )
    assert b_old.id != b_new.id
    warn_undated: list[dict[str, Any]] = []
    b_rescan = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标", "roaster": "Om", "process": "washed"},
        warnings_out=warn_undated,
    )
    assert b_rescan.id == b_new.id
    assert any(w["code"] == "W_BEAN_UNDATED_MATCHED_LATEST" for w in warn_undated)
    warn_diff_proc: list[dict[str, Any]] = []
    b_diff_proc = journal_service.add_bean(
        cfg,
        {"name": "波奎特绿标", "roaster": "Om", "process": "日晒", "roast_date": "2026-12-10"},
        warnings_out=warn_diff_proc,
    )
    assert b_diff_proc.id == b_new.id
    assert any(w["code"] == "W_BEAN_PROCESS_DIFFERS" for w in warn_diff_proc)
    b_fork = journal_service.add_bean(
        cfg,
        {
            "name": "波奎特绿标",
            "roaster": "Om",
            "process": "日晒",
            "roast_date": "2026-12-10",
            "fork": True,
        },
    )
    assert b_fork.id not in (b_old.id, b_new.id)
    assert len(store.list_beans()) == 3

    # 2. Request-body `ice_ready` rejected; scaling dose WITH `set.pours` STILL scales `ice_g`
    with pytest.raises(XBarError) as exc_ice_body:
        decision_service.resolve_request(
            cfg,
            {
                "bean": b_new.id,
                "base": "recipe-omni-iced-1-10-bright-three-pour",
                "ice_ready": True,
            },
        )
    assert exc_ice_body.value.code == ErrorCode.E_SCHEMA

    scaled_ice = decision_service.resolve_request(
        cfg,
        {
            "bean": b_new.id,
            "base": "recipe-omni-iced-1-10-bright-three-pour",
            "set": {
                "dose_g": 18,
                "pours": [
                    {"volume_ml": 54, "temperature": 93, "pattern": "spiral", "pause_s": 30},
                    {"volume_ml": 63, "temperature": 92, "pattern": "circular", "pause_s": 15},
                    {"volume_ml": 63, "temperature": 90, "pattern": "center", "pause_s": 0},
                ],
            },
            "why": "18g 冰手冲三段",
        },
    )
    assert scaled_ice.recipe.ice_g == 120

    # 3. Strict input validation & custom no-grinder recipe (zero E_INTERNAL or ValidationError leaks)
    no_grinder_custom = decision_service.resolve_request(
        cfg,
        {
            "bean": b_new.id,
            "recipe": {
                "dose_g": 15,
                "pours": [
                    {"volume_ml": 45, "temperature": 92, "pattern": "spiral", "pause_s": 35},
                    {"volume_ml": 100, "temperature": 91, "pattern": "circular", "pause_s": 15},
                    {"volume_ml": 95, "temperature": 90, "pattern": "center", "pause_s": 0},
                ],
            },
            "why": "手磨预磨粉自创三段",
        },
    )
    assert no_grinder_custom.recipe.grinder.enabled is False

    for bad_input in (
        {"base": "recipe-anaerobic-washed-clean-four-pour", "set": {"grind": 54.9}},
        {"base": "recipe-anaerobic-washed-clean-four-pour", "set": {"ratio": 16.04}},
        {"base": "recipe-anaerobic-washed-clean-four-pour", "set": {"dose_g": 0}},
        {
            "base": "recipe-anaerobic-washed-clean-four-pour",
            "set": {"at": {1: {"volume_ml": "abc"}}},
        },
        {"recipe": {"dose_g": 0, "pours": [{"volume_ml": 50, "temperature": 90}]}},
    ):
        with pytest.raises(XBarError) as exc_strict:
            decision_service.resolve_request(cfg, bad_input)
        assert exc_strict.value.code == ErrorCode.E_SCHEMA

    # 4. Dual explicit ratio + pours conflict (even 1 mL off) fails loudly; ratio==base + at lock redistributes!
    with pytest.raises(XBarError) as exc_dual:
        decision_service.resolve_request(
            cfg,
            {
                "base": "recipe-anaerobic-washed-clean-four-pour",
                "set": {
                    "ratio": 16.0,
                    "pours": [
                        {"volume_ml": 45, "temperature": 90, "pattern": "spiral", "pause_s": 35},
                        {"volume_ml": 65, "temperature": 89, "pattern": "circular", "pause_s": 15},
                        {"volume_ml": 70, "temperature": 88, "pattern": "circular", "pause_s": 15},
                        {"volume_ml": 59, "temperature": 86, "pattern": "center", "pause_s": 0},
                    ],
                },
            },
        )
    assert exc_dual.value.code == ErrorCode.E_RECIPE_INCONSISTENT

    same_ratio_locked = decision_service.resolve_request(
        cfg,
        {
            "base": "recipe-anaerobic-washed-clean-four-pour",
            "set": {"ratio": 16.0, "at": {1: {"volume_ml": 50}}},
        },
    )
    assert same_ratio_locked.recipe.pours[0].volume_ml == 50
    assert same_ratio_locked.recipe.total_pour_water_ml == 240

    # 5. Historical repeat of curated >127mL recipe passes with 0 outliers; chained custom grind tracks root
    db_rec = KnowledgeBase().get_recipe("recipe-1-17-double-bloom-single-main").recipe
    store.save_brew(_make_brew_record(db_rec, brew_id="brew_DBHIST01", bean_id=b_new.id))
    rep_db = decision_service.resolve_request(
        cfg, {"bean": b_new.id, "base": "brew_DBHIST01", "intent": "repeat"}
    )
    assert rep_db.outliers == []

    # Chained custom recipe 50 -> 56 -> 62 triggers >10 clicks from root!
    c1 = decision_service.resolve_request(
        cfg,
        {
            "bean": b_new.id,
            "recipe": {
                "dose_g": 15,
                "grinder": {"enabled": True, "size": 50, "rpm": 90},
                "pours": [
                    {"volume_ml": 45, "temperature": 92, "pattern": "spiral", "pause_s": 30},
                    {"volume_ml": 100, "temperature": 91, "pattern": "circular", "pause_s": 15},
                    {"volume_ml": 95, "temperature": 90, "pattern": "center", "pause_s": 0},
                ],
            },
            "why": "自创基准 50",
        },
    )
    rec_c1 = _make_brew_record(c1.recipe, brew_id="brew_CUST1", bean_id=b_new.id)
    rec_c1.decision = c1.to_decision_record()
    store.save_brew(rec_c1)
    c2 = decision_service.resolve_request(
        cfg, {"bean": b_new.id, "base": "brew_CUST1", "set": {"grind": 56}, "why": "调粗到 56"}
    )
    rec_c2 = _make_brew_record(c2.recipe, brew_id="brew_CUST2", bean_id=b_new.id)
    rec_c2.decision = c2.to_decision_record()
    store.save_brew(rec_c2)
    with pytest.raises(XBarError) as exc_drift:
        decision_service.resolve_request(
            cfg, {"bean": b_new.id, "base": "brew_CUST2", "set": {"grind": 62}, "why": "再粗到 62"}
        )
    assert exc_drift.value.code == ErrorCode.E_NEEDS_REASON
    assert any(o["code"] == "grind" for o in exc_drift.value.details["outliers"])

    # 6. `intent: explore` rejects RPM-only, proportional scaling, and +1°C/+1s micro-tweaks
    for fake_explore in (
        {"bean": b_new.id, "base": "brew_CUST1", "set": {"rpm": 120}, "intent": "explore"},
        {"bean": b_new.id, "base": "brew_CUST1", "set": {"dose_g": 16}, "intent": "explore"},
        {
            "bean": b_new.id,
            "base": "brew_CUST1",
            "set": {"at": {1: {"temperature": 93, "pause_s": 31}}},
            "intent": "explore",
        },
    ):
        with pytest.raises(XBarError) as exc_fe:
            decision_service.resolve_request(cfg, fake_explore)
        assert exc_fe.value.code == ErrorCode.E_RECIPE_INCONSISTENT

    # 7. Tampered frozen plan (deleted hashes / future created_at / mismatched plan_id) MUST fail
    good_plan = decision_service.resolve_request(
        cfg, {"bean": b_new.id, "base": "recipe-panama-geisha-tea-clarity"}
    )
    plan_file = decision_service.save_frozen_plan(
        cfg, good_plan, {"base": "recipe-panama-geisha-tea-clarity"}
    )
    orig_doc = yaml.safe_load(plan_file.read_text(encoding="utf-8"))
    for mutated in (
        {k: v for k, v in orig_doc.items() if k not in ("physical_hash", "wire_plan_hash")},
        {**orig_doc, "plan_id": "p_FAKE"},
        {**orig_doc, "created_at": (datetime.now(UTC) + timedelta(days=3)).isoformat()},
    ):
        plan_file.write_text(yaml.safe_dump(mutated, allow_unicode=True), encoding="utf-8")
        with pytest.raises(XBarError) as exc_tamp:
            decision_service.load_frozen_plan(cfg, good_plan.plan_id)
        assert exc_tamp.value.code == ErrorCode.E_STORAGE
    plan_file.write_text(yaml.safe_dump(orig_doc, allow_unicode=True), encoding="utf-8")

    # 8. Machine-action dedup ignores `ice_g` toggle; `--no-log` dedups; `unknown` NOT bypassed by `--again`
    iced_kb = KnowledgeBase().get_recipe("recipe-omni-iced-1-10-bright-three-pour").recipe
    hot_same_wire = iced_kb.model_copy(update={"ice_g": None})
    assert physical_recipe_hash(iced_kb) == physical_recipe_hash(hot_same_wire)

    _, _, ice_start = asyncio.run(
        brew_service.start_brew_on_device(
            cfg,
            iced_kb.model_dump(mode="json") | {"bean_id": b_new.id},
            cli_transport="sim",
            ice_ready=True,
            export_png=False,
        )
    )
    assert ice_start["brew_started"] is True
    _, _, ice_toggle_dup = asyncio.run(
        brew_service.start_brew_on_device(
            cfg,
            hot_same_wire.model_dump(mode="json") | {"bean_id": b_new.id},
            cli_transport="sim",
            export_png=False,
        )
    )
    assert ice_toggle_dup["deduplicated"] is True

    # Past-window (600s) same-recipe unknown cup is NOT bypassed by `--again`
    geisha_r = KnowledgeBase().get_recipe("recipe-panama-geisha-tea-clarity").recipe
    unk_rec = _make_brew_record(
        geisha_r,
        brew_id="brew_UNK600",
        bean_id=b_new.id,
        created_at=datetime.now(UTC) - timedelta(seconds=600),
        status="unknown",
        simulated=True,
    )
    unk_rec.execution.start_command_sent = True
    store.save_brew(unk_rec)
    _, _, unk_blocked = asyncio.run(
        brew_service.start_brew_on_device(
            cfg,
            geisha_r.model_dump(mode="json") | {"bean_id": b_new.id},
            cli_transport="sim",
            force_again=True,
            export_png=False,
        )
    )
    assert unk_blocked["deduplicated"] is True
    assert unk_blocked["dedup_reason"] == "uncertain_brew"
    store.save_brew(
        unk_rec.model_copy(
            update={"execution": unk_rec.execution.model_copy(update={"status": "completed"})}
        )
    )

    # Consecutive `--no-log` calls deduplicate cleanly
    samo_r = KnowledgeBase().get_recipe("recipe-samo-bloom-low-temp-aroma").recipe
    _, _, nolog1 = asyncio.run(
        brew_service.start_brew_on_device(
            cfg,
            samo_r.model_dump(mode="json"),
            cli_transport="sim",
            save_journal=False,
            export_png=False,
        )
    )
    assert nolog1["brew_started"] is True
    _, _, nolog2 = asyncio.run(
        brew_service.start_brew_on_device(
            cfg,
            samo_r.model_dump(mode="json"),
            cli_transport="sim",
            save_journal=False,
            export_png=False,
        )
    )
    assert nolog2["deduplicated"] is True

    # 9. Feedback preservation (`--overall` alone keeps defects, multiline retry idempotent, no serial leak)
    fb_rec = _make_brew_record(geisha_r, brew_id="brew_FBLOCK1", bean_id=b_new.id)
    fb_rec.execution.device_serial = "SYNTHETIC_SERIAL_999"
    store.save_brew(fb_rec)
    r_fb1 = runner.invoke(
        app,
        [
            "journal",
            "feedback",
            "brew_FBLOCK1",
            "--notes",
            "第一行\n第二行",
            "--defect",
            "sour",
            "--json",
        ],
    )
    assert r_fb1.exit_code == 0 and "SYNTHETIC_SERIAL_999" not in r_fb1.stdout
    # Retry exact multi-line text with --overall 2 ONLY -> must NOT duplicate lines and MUST keep defects!
    r_fb2 = runner.invoke(
        app,
        [
            "journal",
            "feedback",
            "brew_FBLOCK1",
            "--notes",
            "第一行\n第二行",
            "--overall",
            "2",
            "--json",
        ],
    )
    assert r_fb2.exit_code == 0
    saved_fb = store.get_brew("brew_FBLOCK1")
    assert saved_fb.tasting is not None
    assert saved_fb.tasting.raw_feedback == "第一行\n第二行"
    assert saved_fb.tasting.overall == 2
    assert saved_fb.tasting.defects == ["sour"]
    # Worker save_brew_preserving_tasting with stale record must NOT wipe tasting!
    fb_rec.execution.final_mode = "auto"
    store.save_brew_preserving_tasting(fb_rec)
    assert store.get_brew("brew_FBLOCK1").tasting is not None

    # 10. English menu has no Chinese 'g冰', and heavy-history CLI stdout envelope stays <= 10,240 bytes
    en_menu = KnowledgeBase().build_menu(dripper="omni", grinder_enabled=True, lang="en")
    assert "g冰" not in en_menu["text"] and "g ice" in en_menu["text"]

    long_bean = journal_service.add_bean(
        cfg,
        {
            "name": "巴拿马波奎特超长测试名称翡翠庄园红标水洗微批次" * 4,
            "origin": "巴拿马",
            "process": "水洗",
            "tasting_notes": [f"非常丰富的风味描述标签{i}" for i in range(12)],
        },
    )
    for i in range(6):
        rec_h = _make_brew_record(
            geisha_r,
            brew_id=f"brew_HEAVY{i:02d}",
            bean_id=long_bean.id,
            created_at=datetime.now(UTC) - timedelta(hours=i + 1),
        )
        store.save_brew(rec_h)
        journal_service.record_tasting_feedback(
            cfg,
            rec_h.id,
            {"raw_feedback": f"第 {i} 杯超级长喝感反馈测试字符串" * 45},
        )
    r_heavy = runner.invoke(app, ["context", "--menu", "--bean", long_bean.id, "--json"])
    assert r_heavy.exit_code == 0
    assert len(r_heavy.stdout.encode("utf-8")) <= 10240
    assert json.loads(r_heavy.stdout)["data"].get("truncated") is True

    # 11. Cross-cup water peak isolation: IDLE 240 -> BREWING 20, 60 -> ABORTED 0 settles at 60 mL!
    sess = DeviceSession(SimTransport())
    sess.state.brew = BrewState.IDLE
    sess._apply_decoded_event({"cmd": spec.NOTIFY_WATER_VOLUME, "water_ml": 240.0})
    assert sess.state.reported_water_ml == 240.0
    sess._apply_decoded_event({"cmd": 40502})
    sess._apply_decoded_event({"cmd": spec.NOTIFY_WATER_VOLUME, "water_ml": 20.0})
    sess._apply_decoded_event({"cmd": spec.NOTIFY_WATER_VOLUME, "water_ml": 60.0})
    sess._apply_decoded_event({"cmd": spec.NOTIFY_BREW_ABANDONED})
    sess._apply_decoded_event({"cmd": spec.NOTIFY_WATER_VOLUME, "water_ml": 0.0})
    assert sess.state.reported_water_ml == 60.0

    # 12. Flow-rate delta (>= 0.2 mL/s) counts as a meaningful structural exploration under `intent: explore`
    flow_explore = decision_service.resolve_request(
        cfg,
        {
            "bean": b_new.id,
            "base": "brew_FBLOCK1",
            "intent": "explore",
            "set": {"at": {2: {"flow_ml_s": 3.5}, 3: {"flow_ml_s": 3.5}}},
            "why": "探索高流速搅动口感差异",
        },
    )
    assert flow_explore.intent == "explore"
    assert flow_explore.recipe.pours[1].flow_ml_s == 3.5
