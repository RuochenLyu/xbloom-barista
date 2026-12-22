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
