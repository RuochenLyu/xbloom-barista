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


def test_cli_brew_commands_and_opt_in_remote_start_gate(tmp_path: Path, monkeypatch) -> None:
    from xbloom_barista.cli.main import brew_app

    home_dir = tmp_path / "start_home"
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    registered = {cmd.name for cmd in brew_app.registered_commands}
    assert registered == {"plan", "load", "start", "result", "stop", "cancel"}

    # `brew load` must NEVER accept `--start`
    sample_path = str(REPO_ROOT / "examples/recipes/ethiopia-washed-v1.yaml")
    r_load_start = runner.invoke(app, ["brew", "load", sample_path, "--start"])
    assert r_load_start.exit_code != 0

    # 1. Default policy (allow_remote_start = false) MUST reject `brew start` with exit 3
    r_denied = runner.invoke(app, ["brew", "start", sample_path, "--transport", "sim", "--json"])
    assert r_denied.exit_code == 3
    denied_env = json.loads(r_denied.stdout)
    assert denied_env["ok"] is False
    assert denied_env["errors"][0]["code"] == "E_SAFETY_POLICY"

    # 2. Opt-in `allow_remote_start = true` in XBAR_HOME/config.toml unlocks `brew start`
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "config.toml").write_text("allow_remote_start = true\n", encoding="utf-8")

    r_start = runner.invoke(
        app,
        [
            "brew",
            "start",
            sample_path,
            "--transport",
            "sim",
            "--card-copy",
            "预计入口是清亮的柑橘和红茶香，放温后枫糖甜会更明显。",
            "--json",
        ],
    )
    assert r_start.exit_code == 0, r_start.stdout
    start_env = json.loads(r_start.stdout)
    assert start_env["ok"] is True
    assert start_env["simulated"] is True
    assert start_env["data"]["start_command_sent"] is True
    assert start_env["data"]["state"] == "COMPLETED"
    assert start_env["data"]["card_generated"] is True
    brew_id = start_env["data"]["brew_id"]
    if start_env["data"]["card_png_path"]:
        assert Path(start_env["data"]["card_png_path"]).is_file()
        assert start_env["data"]["card_svg_path"] is None
    else:
        assert Path(start_env["data"]["card_svg_path"]).is_file()

    # 3. Same recipe within 15 min is deduplicated unless --again is passed
    r_dup = runner.invoke(app, ["brew", "start", sample_path, "--transport", "sim", "--json"])
    assert r_dup.exit_code == 0
    dup_env = json.loads(r_dup.stdout)
    assert dup_env["data"]["deduplicated"] is True
    assert dup_env["data"]["brew_id"] == brew_id
    assert dup_env["data"]["start_command_sent"] is False

    r_again = runner.invoke(
        app, ["brew", "start", sample_path, "--again", "--transport", "sim", "--json"]
    )
    assert r_again.exit_code == 0
    again_env = json.loads(r_again.stdout)
    assert again_env["data"]["deduplicated"] is False
    assert again_env["data"]["brew_id"] != brew_id

    # 4. brew result, journal card, and brew stop
    r_res = runner.invoke(app, ["brew", "result", brew_id, "--json"])
    assert r_res.exit_code == 0
    res_env = json.loads(r_res.stdout)
    assert res_env["ok"] is True
    assert res_env["data"]["card_generated"] is True
    assert "模拟演示" in res_env["data"]["text_card"]

    custom_svg = tmp_path / "custom.svg"
    r_card = runner.invoke(
        app, ["journal", "card", brew_id, "-o", str(custom_svg), "--no-png", "--json"]
    )
    assert r_card.exit_code == 0
    assert custom_svg.is_file()

    r_embed = runner.invoke(app, ["journal", "card", brew_id, "--embed-html"])
    assert r_embed.exit_code == 0
    assert "<!DOCTYPE html>" in r_embed.stdout and "<svg " in r_embed.stdout

    r_clean = runner.invoke(app, ["data", "clean", "--keep-cards", "1", "--json"])
    assert r_clean.exit_code == 0
    assert json.loads(r_clean.stdout)["command"] == "data.clean"

    r_stop = runner.invoke(app, ["brew", "stop", "--transport", "sim", "--json"])
    assert r_stop.exit_code == 0
    assert json.loads(r_stop.stdout)["data"]["cancelled"] is True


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


def test_cli_config_errors_command_names_kb_export_redact_and_trace_sanitize(
    tmp_path: Path, monkeypatch
) -> None:
    home_dir = tmp_path / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XBAR_HOME", str(home_dir))
    monkeypatch.setenv("XB_TRANSPORT", "sim")

    # 1. Malformed config.toml MUST emit valid JSON envelope with E_CONFIG (exit 8)
    cfg_file = home_dir / "config.toml"
    cfg_file.write_text("not valid toml === [\n", encoding="utf-8")
    r_bad_cfg = runner.invoke(app, ["doctor", "--json"])
    assert r_bad_cfg.exit_code == 8
    bad_cfg_env = json.loads(r_bad_cfg.stdout)
    assert bad_cfg_env["ok"] is False
    assert bad_cfg_env["errors"][0]["code"] == "E_CONFIG"

    # 2. Invalid default_transport MUST fail with E_CONFIG (never silently fall back to sim)
    cfg_file.write_text('default_transport = "bluetooth"\n', encoding="utf-8")
    r_bad_tr = runner.invoke(app, ["doctor", "--json"])
    assert r_bad_tr.exit_code == 8
    assert json.loads(r_bad_tr.stdout)["errors"][0]["code"] == "E_CONFIG"
    cfg_file.unlink()

    # 3. doctor --redact hides local paths
    r_red = runner.invoke(app, ["doctor", "--redact", "--json"])
    assert r_red.exit_code == 0
    red_data = json.loads(r_red.stdout)["data"]
    assert red_data["home_dir"] == "<REDACTED_XBAR_HOME>"
    assert red_data["python_executable"] == "<REDACTED_PYTHON>"
    assert str(home_dir) not in red_data["home_dir"]

    # 4. brew plan & device status emit accurate command names
    sample_path = str(REPO_ROOT / "examples/recipes/ethiopia-washed-v1.yaml")
    r_plan = runner.invoke(app, ["brew", "plan", sample_path, "--json"])
    assert r_plan.exit_code == 0
    assert json.loads(r_plan.stdout)["command"] == "brew.plan"

    r_status = runner.invoke(app, ["device", "status", "--transport", "sim", "--json"])
    assert r_status.exit_code == 0
    assert json.loads(r_status.stdout)["command"] == "device.status"

    # 5. kb show accepts YAML recipe id and kb export writes valid YAML
    r_show = runner.invoke(app, ["kb", "show", "recipe-1-17-five-pour-balanced", "--json"])
    assert r_show.exit_code == 0
    assert json.loads(r_show.stdout)["data"]["yaml_id"] == "recipe-1-17-five-pour-balanced"

    exported_path = tmp_path / "exported.yaml"
    r_exp = runner.invoke(
        app, ["kb", "export", "recipe-1-17-five-pour-balanced", "-o", str(exported_path), "--json"]
    )
    assert r_exp.exit_code == 0
    assert exported_path.is_file()
    r_reval = runner.invoke(app, ["recipe", "validate", str(exported_path), "--json"])
    assert r_reval.exit_code == 0

    # 6. trace sanitize CLI command
    raw_trace = tmp_path / "raw.jsonl"
    clean_trace = tmp_path / "clean.jsonl"
    r_rec = runner.invoke(
        app,
        [
            "brew",
            "load",
            sample_path,
            "--transport",
            "sim",
            "--record-trace",
            str(raw_trace),
            "--json",
        ],
    )
    assert r_rec.exit_code == 0
    r_san = runner.invoke(
        app, ["trace", "sanitize", str(raw_trace), "-o", str(clean_trace), "--json"]
    )
    assert r_san.exit_code == 0
    san_env = json.loads(r_san.stdout)
    assert san_env["ok"] is True
    assert san_env["data"]["redacted_frames"] >= 1
    assert clean_trace.is_file()
