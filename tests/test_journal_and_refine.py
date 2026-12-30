"""Bean catalog, journal YAML+SQLite reindex, menu context, and tasting memory tests."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from xbloom_barista.config import AppConfig
from xbloom_barista.services import brew_service, journal_service
from xbloom_barista.storage.journal import JournalStore


async def test_end_to_end_bean_brew_tasting_memory_and_reindex(tmp_path: Path) -> None:
    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    roast_date = (date.today() - timedelta(days=12)).isoformat()
    bean = journal_service.add_bean(
        cfg,
        {
            "name": "Ethiopia Worka Sakaro",
            "roaster": "Test Roaster",
            "origin": "Ethiopia",
            "producer": "Worka Co-op",
            "altitude_m": "2050m",
            "process": "Washed",
            "roast_level": "light",
            "roast_date": roast_date,
            "tasting_notes": ["jasmine", "peach"],
            "notes": "Bag printed roast date",
            "confidence": {"roast_date": "high"},
        },
    )
    assert bean.days_off_roast() == 12

    ctx = journal_service.build_menu_context(cfg, bean_id=bean.id)
    assert ctx["language"] == "zh"
    assert ctx["bean"]["days_off_roast"] == 12
    assert ctx["bean"]["producer"] == "Worka Co-op"
    assert ctx["bean"]["altitude_m"] == "2050m"
    assert ctx["bean"]["notes"] == "Bag printed roast date"
    assert ctx["bean"]["confidence"] == {"roast_date": "high"}
    assert ctx["menu"]["count"] >= 40
    assert "plan" not in ctx

    raw_recipe = {
        "schema_version": 1,
        "id": "worka-v1",
        "name": "Worka v1",
        "bean_id": bean.id,
        "device": "xbloom-studio",
        "dripper": "omni",
        "dose_g": 15,
        "ratio": 16.0,
        "bypass_ml": 0,
        "grinder": {"enabled": True, "size": 56, "rpm": 100},
        "pours": [
            {
                "volume_ml": 45,
                "temperature": 93,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 35,
            },
            {
                "volume_ml": 65,
                "temperature": 93,
                "flow_ml_s": 3.2,
                "pattern": "spiral",
                "pause_s": 15,
            },
            {
                "volume_ml": 70,
                "temperature": 92,
                "flow_ml_s": 3.2,
                "pattern": "circular",
                "pause_s": 15,
            },
            {
                "volume_ml": 60,
                "temperature": 91,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 0,
            },
        ],
    }
    _, simulated, load_res = await brew_service.load_recipe_to_device(
        cfg, raw_recipe, cli_transport="sim"
    )
    assert simulated is True
    brew_id = load_res["brew_id"]

    # Simulated brews must NOT pollute default real brew history
    store = JournalStore(cfg)
    assert store.list_brews(bean_id=bean.id, include_simulated=False) == []
    assert len(store.list_brews(bean_id=bean.id, include_simulated=True)) == 1

    # Tasting feedback persists defects (including watery/sour/astringent) and raw feedback
    journal_service.record_tasting_feedback(
        cfg,
        brew_id,
        {
            "overall": 3,
            "balance": {"acidity": 2, "sweetness": -1},
            "defects": ["sour", "watery"],
            "raw_feedback": "有点尖酸且偏淡",
        },
    )
    ctx_sim = journal_service.build_menu_context(cfg, bean_id=bean.id, include_simulated=True)
    assert len(ctx_sim["cups"]) == 1
    assert ctx_sim["cups"][0]["said"] == "有点尖酸且偏淡"
    assert ctx_sim["cups"][0]["defects"] == ["sour", "watery"]

    # Wipe SQLite index and verify reindex rebuilds cleanly from canonical YAML files
    cfg.index_db.unlink()
    rebuilt_store = JournalStore(cfg)
    counts = rebuilt_store.reindex()
    assert counts == {"beans": 1, "recipes": 1, "brews": 1}
    assert rebuilt_store.get_brew(brew_id).tasting is not None


def test_storage_path_traversal_immutability_and_relative_index_portability(
    tmp_path: Path,
) -> None:
    import shutil
    import sqlite3

    import pytest

    from xbloom_barista.domain.errors import ErrorCode, XBarError
    from xbloom_barista.domain.models import GrinderConfig, PourStep, Recipe

    cfg = AppConfig(home_dir=tmp_path / "home_a")
    store = JournalStore(cfg)

    # Path traversal blocked across bean/recipe/brew lookups
    for bad_id in ("../secret", "../../etc/passwd", "a/b"):
        with pytest.raises(XBarError) as exc_b:
            store.get_bean(bad_id)
        assert exc_b.value.code == ErrorCode.E_STORAGE
        with pytest.raises(XBarError) as exc_r:
            store.get_brew(bad_id)
        assert exc_r.value.code == ErrorCode.E_STORAGE

    # Recipe immutability: identical save is idempotent, mutated content under same ID is rejected
    recipe = Recipe(
        id="immutable-v1",
        name="Immutable v1",
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=55, rpm=90),
        pours=[
            PourStep(volume_ml=80, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=80, temperature=92, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=80, temperature=91, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )
    store.save_recipe(recipe)
    store.save_recipe(recipe)  # Idempotent OK

    mutated = recipe.model_copy(update={"name": "Mutated Name"})
    with pytest.raises(XBarError) as exc_imm:
        store.save_recipe(mutated)
    assert exc_imm.value.code == ErrorCode.E_STORAGE

    # SQLite stores relative paths, so copying XBAR_HOME to a new location stays portable
    bean = journal_service.add_bean(cfg, {"name": "Portable Bean", "origin": "Kenya"})
    conn = sqlite3.connect(cfg.index_db)
    stored_path = conn.execute("SELECT path FROM beans WHERE id = ?", (bean.id,)).fetchone()[0]
    conn.close()
    assert not Path(stored_path).is_absolute()

    home_b = tmp_path / "home_b"
    shutil.copytree(cfg.home_dir, home_b)
    cfg_b = AppConfig(home_dir=home_b)
    assert JournalStore(cfg_b).get_bean(bean.id).name == "Portable Bean"


def test_cross_bean_taste_notes_and_hot_iced_baseline_separation(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from xbloom_barista.domain.models import (
        BrewExecution,
        BrewRecord,
        GrinderConfig,
        PourStep,
        Recipe,
    )

    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    store = JournalStore(cfg)
    b1 = journal_service.add_bean(
        cfg,
        {"name": "Eth Washed A", "origin": "Ethiopia", "process": "Washed", "roast_level": "light"},
    )
    b2 = journal_service.add_bean(
        cfg,
        {"name": "Eth Washed B", "origin": "Ethiopia", "process": "Washed", "roast_level": "light"},
    )

    hot_recipe = Recipe(
        id="eth-hot-v1",
        name="Eth Hot",
        bean_id=b1.id,
        dripper="omni",
        dose_g=15,
        ratio=16.0,
        grinder=GrinderConfig(enabled=True, size=55, rpm=90),
        pours=[
            PourStep(volume_ml=80, temperature=93, flow_ml_s=3.0, pattern="center", pause_s=30),
            PourStep(volume_ml=80, temperature=92, flow_ml_s=3.0, pattern="spiral", pause_s=15),
            PourStep(volume_ml=80, temperature=91, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )
    iced_recipe = Recipe(
        id="eth-iced-v1",
        name="Eth Iced",
        bean_id=b1.id,
        dripper="omni",
        dose_g=15,
        ratio=10.0,
        ice_g=100,
        grinder=GrinderConfig(enabled=True, size=50, rpm=90),
        pours=[
            PourStep(volume_ml=50, temperature=93, flow_ml_s=3.0, pattern="spiral", pause_s=30),
            PourStep(volume_ml=50, temperature=92, flow_ml_s=3.0, pattern="circular", pause_s=15),
            PourStep(volume_ml=50, temperature=90, flow_ml_s=3.0, pattern="center", pause_s=0),
        ],
    )

    def _save_real(recipe: Recipe, brew_id: str, minutes_ago: int) -> None:
        store.save_brew(
            BrewRecord(
                id=brew_id,
                created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
                bean_id=b1.id,
                recipe_id=recipe.id,
                recipe_hash=f"sha256:{brew_id}",
                recipe_snapshot=recipe.model_dump(mode="json"),
                compiled_summary={"wire_total_ml": recipe.total_pour_water_ml},
                execution=BrewExecution(
                    transport="ble",
                    simulated=False,
                    status="completed",
                    planned_water_ml=recipe.total_pour_water_ml,
                    reported_water_ml=float(recipe.total_pour_water_ml),
                    start_command_sent=True,
                ),
            )
        )

    _save_real(hot_recipe, "brew_HOT001", 30)
    _save_real(hot_recipe, "brew_HOT002", 20)
    _save_real(iced_recipe, "brew_ICED01", 10)

    # Untasted real brews do not appear in cross-bean taste_notes
    ctx_untasted = journal_service.build_menu_context(cfg, bean_id=b2.id)
    assert ctx_untasted["taste_notes"] == []

    # Unrated feedback (overall=None) with defects surfaces in cross-bean taste_notes
    # AND causes brew_HOT002 to be skipped as baseline in favor of clean brew_HOT001
    journal_service.record_tasting_feedback(
        cfg,
        "brew_HOT002",
        {"overall": None, "defects": ["sour"], "raw_feedback": "放凉略偏酸"},
    )
    ctx_noted = journal_service.build_menu_context(cfg, bean_id=b2.id)
    assert len(ctx_noted["taste_notes"]) == 1
    assert ctx_noted["taste_notes"][0]["brew"] == "brew_HOT002"
    assert ctx_noted["taste_notes"][0]["said"] == "放凉略偏酸"
    assert ctx_noted["taste_notes"][0]["defects"] == ["sour"]

    # Bean 1 separates hot baseline and iced baseline cleanly (skipping defective brew_HOT002)
    ctx_b1 = journal_service.build_menu_context(cfg, bean_id=b1.id)
    assert ctx_b1["baseline"]["brew"] == "brew_HOT001"
    assert any(s["brew"] == "brew_HOT002" for s in ctx_b1["baseline"]["skipped"])
    assert ctx_b1["baseline_iced"]["brew"] == "brew_ICED01"

    # Legacy v1/v2 saved snapshots with `suitability: null` still deserialize cleanly,
    # while non-null `suitability` remains rejected by strict L1 validation.
    import pytest
    from pydantic import ValidationError

    legacy_snap = {**hot_recipe.model_dump(mode="json"), "suitability": None}
    assert Recipe.model_validate(legacy_snap).id == hot_recipe.id
    with pytest.raises(ValidationError):
        Recipe.model_validate({**hot_recipe.model_dump(mode="json"), "suitability": {"roast": []}})
