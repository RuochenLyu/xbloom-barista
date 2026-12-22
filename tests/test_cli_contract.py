"""CLI JSON contract, stdin handoff, and exit code tests."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from xbloom_barista.cli.main import app

runner = CliRunner()
REPO_ROOT = Path(__file__).resolve().parents[1]


def test_cli_doctor_and_validate_and_load_sim_json_contract(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XBAR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    # 1. doctor --json
    r_doc = runner.invoke(app, ["doctor", "--json"])
    assert r_doc.exit_code == 0
    doc_env = json.loads(r_doc.stdout)
    assert doc_env["schema_version"] == "1.0"
    assert doc_env["ok"] is True
    assert doc_env["data"]["allow_remote_start"] is False

    # 2. recipe validate --json via stdin '-'
    sample_recipe = (REPO_ROOT / "examples/recipes/ethiopia-washed-v1.yaml").read_text(
        encoding="utf-8"
    )
    r_val = runner.invoke(app, ["recipe", "validate", "-", "--json"], input=sample_recipe)
    assert r_val.exit_code == 0
    val_env = json.loads(r_val.stdout)
    assert val_env["ok"] is True
    assert val_env["data"]["commit_gate_passed"] is True

    # 3. brew load --transport sim --json via stdin '-'
    r_load = runner.invoke(
        app, ["brew", "load", "-", "--transport", "sim", "--json"], input=sample_recipe
    )
    assert r_load.exit_code == 0
    load_env = json.loads(r_load.stdout)
    assert load_env["ok"] is True
    assert load_env["transport"] == "sim"
    assert load_env["simulated"] is True
    assert load_env["data"]["state"] == "ARMED"
    assert load_env["data"]["start_command_sent"] is False
    assert load_env["data"]["brew_started"] is False
    assert load_env["data"]["readback_grind"] == 55

    # 4. Invalid recipe exits with code 2 (VALIDATION_ERROR)
    bad_yaml = sample_recipe.replace("temperature: 93", "temperature: 96", 1)
    r_bad = runner.invoke(app, ["recipe", "validate", "-", "--json"], input=bad_yaml)
    assert r_bad.exit_code == 2
    bad_env = json.loads(r_bad.stdout)
    assert bad_env["ok"] is False
    assert len(bad_env["errors"]) >= 1

    # 5. Preset plan + sync via CLI
    manifest_path = str(REPO_ROOT / "examples/presets/three-slots.yaml")
    r_plan = runner.invoke(app, ["preset", "plan", manifest_path, "--json"])
    assert r_plan.exit_code == 0
    plan_hash = json.loads(r_plan.stdout)["data"]["plan"]["plan_hash"]

    r_sync_denied = runner.invoke(app, ["preset", "sync", manifest_path, "--json"])
    assert r_sync_denied.exit_code == 3  # SAFETY_REJECTED

    r_sync_ok = runner.invoke(
        app,
        ["preset", "sync", manifest_path, "--confirm", plan_hash, "--transport", "sim", "--json"],
    )
    assert r_sync_ok.exit_code == 0
    assert json.loads(r_sync_ok.stdout)["simulated"] is True


def test_cli_never_exposes_brew_start() -> None:
    from xbloom_barista.cli.main import brew_app

    registered = {cmd.name for cmd in brew_app.registered_commands}
    assert registered == {"plan", "load", "cancel"}
    assert "start" not in registered

    res = runner.invoke(app, ["brew", "start"])
    assert res.exit_code != 0


def test_cli_bilingual_default_zh_english_switch_and_device_watch(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XBAR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XB_TRANSPORT", "sim")
    monkeypatch.delenv("XBAR_LANG", raising=False)

    # --version
    r_ver = runner.invoke(app, ["--version"])
    assert r_ver.exit_code == 0
    assert "xbar " in r_ver.stdout

    # Default language is Chinese ('zh')
    r_doc_zh = runner.invoke(app, ["doctor", "--json"])
    assert r_doc_zh.exit_code == 0
    doc_zh = json.loads(r_doc_zh.stdout)
    assert doc_zh["data"]["language"] == "zh"
    assert "仅上膛" in doc_zh["data"]["notes"][1]

    # Switch to English via --lang en
    r_doc_en = runner.invoke(app, ["doctor", "--lang", "en", "--json"])
    assert r_doc_en.exit_code == 0
    doc_en = json.loads(r_doc_en.stdout)
    assert doc_en["data"]["language"] == "en"
    assert "arm-only" in doc_en["data"]["notes"][1]

    # Curated recipes & archetypes CLI commands + ratio/pours/group filters
    r_recipes = runner.invoke(app, ["kb", "recipes", "--json"])
    assert r_recipes.exit_code == 0
    recipes_env = json.loads(r_recipes.stdout)
    assert recipes_env["data"]["lang"] == "zh"
    assert len(recipes_env["data"]["recipes"]) >= 31

    r_17 = runner.invoke(app, ["kb", "recipes", "--ratio", "17", "--pours", "5", "--json"])
    assert r_17.exit_code == 0
    r_17_items = json.loads(r_17.stdout)["data"]["recipes"]
    assert len(r_17_items) >= 5
    assert all(item["ratio"] == 17.0 and item["pour_count"] == 5 for item in r_17_items)

    r_recipes_en = runner.invoke(app, ["kb", "recipes", "--lang", "en", "--json"])
    assert r_recipes_en.exit_code == 0
    recipes_en = json.loads(r_recipes_en.stdout)["data"]["recipes"]
    assert any("4:6" in r["display_name"] and "Sweet" in r["display_name"] for r in recipes_en)

    # device watch on simulator + trace recording (H2 verification command)
    trace_file = tmp_path / "h2-watch.jsonl"
    r_watch = runner.invoke(
        app,
        [
            "device",
            "watch",
            "--duration",
            "0.05",
            "--transport",
            "sim",
            "--record-trace",
            str(trace_file),
            "--json",
        ],
    )
    assert r_watch.exit_code == 0
    watch_env = json.loads(r_watch.stdout)
    assert watch_env["ok"] is True
    assert watch_env["transport"] == "sim"
    assert watch_env["simulated"] is True
    assert watch_env["data"]["event_count"] >= 1
    assert trace_file.is_file()
