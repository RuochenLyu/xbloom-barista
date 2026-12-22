"""Bean catalog, journal YAML+SQLite reindex, agent context, and refinement engine tests."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from xbloom_barista.config import AppConfig
from xbloom_barista.services import brew_service, journal_service
from xbloom_barista.storage.journal import JournalStore


async def test_end_to_end_bean_brew_tasting_refinement_and_reindex(tmp_path: Path) -> None:
    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    roast_date = (date.today() - timedelta(days=12)).isoformat()
    bean = journal_service.add_bean(
        cfg,
        {
            "name": "Ethiopia Worka Sakaro",
            "roaster": "Test Roaster",
            "origin": "Ethiopia",
            "process": "Washed",
            "roast_level": "light",
            "roast_date": roast_date,
            "tasting_notes": ["jasmine", "peach"],
        },
    )
    assert bean.days_off_roast() == 12

    ctx = journal_service.build_agent_context(cfg, bean_id=bean.id)
    assert ctx["language"] == "zh"
    assert ctx["bean"]["days_off_roast"] == 12
    assert len(ctx["recommended_archetypes"]) >= 1
    assert "washed" in ctx["recommended_archetypes"][0]["id"]
    assert len(ctx["recommended_recipes"]) >= 1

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

    # Case 1: Under-extracted -> finer grind
    journal_service.record_tasting_feedback(
        cfg,
        brew_id,
        {
            "overall": 3,
            "balance": {"acidity": 2, "sweetness": -1},
            "defects": ["sour"],
            "raw_feedback": "有点尖酸",
        },
    )
    ref1 = journal_service.suggest_refinement(cfg, brew_id)
    assert ref1.primary_change.parameter == "grinder.size"
    assert ref1.primary_change.proposed == 53
    assert "萃取不足" in ref1.diagnosis

    ref1_en = journal_service.suggest_refinement(cfg, brew_id, lang="en")
    assert "Under-extraction" in ref1_en.diagnosis

    # Case 2: Mixed sour + astringent -> DO NOT grind finer; coarsen & warn!
    journal_service.record_tasting_feedback(
        cfg,
        brew_id,
        {
            "overall": 2,
            "balance": {"acidity": 1, "bitterness": 1},
            "defects": ["sour", "astringent"],
            "raw_feedback": "又酸又涩",
        },
    )
    ref2 = journal_service.suggest_refinement(cfg, brew_id)
    assert ref2.primary_change.parameter == "grinder.size"
    assert ref2.primary_change.proposed == 58
    assert ref2.caution is not None
    assert "通道效应" in ref2.caution

    # Case 3: Wipe SQLite index and verify reindex rebuilds cleanly from canonical YAML files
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


async def test_similar_high_rated_brews_and_refinement_edge_cases(tmp_path: Path) -> None:
    cfg = AppConfig(home_dir=tmp_path / "xbar_home")
    b1 = journal_service.add_bean(
        cfg,
        {"name": "Eth Washed A", "origin": "Ethiopia", "process": "Washed", "roast_level": "light"},
    )
    b2 = journal_service.add_bean(
        cfg,
        {"name": "Eth Washed B", "origin": "Ethiopia", "process": "Washed", "roast_level": "light"},
    )

    base_recipe = {
        "schema_version": 1,
        "id": "eth-base-v1",
        "name": "Eth Base",
        "bean_id": b1.id,
        "device": "xbloom-studio",
        "dripper": "omni",
        "dose_g": 15,
        "ratio": 16.0,
        "bypass_ml": 0,
        "grinder": {"enabled": True, "size": 55, "rpm": 120},
        "pours": [
            {
                "volume_ml": 80,
                "temperature": 93,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 30,
            },
            {
                "volume_ml": 80,
                "temperature": 92,
                "flow_ml_s": 3.0,
                "pattern": "spiral",
                "pause_s": 15,
            },
            {
                "volume_ml": 80,
                "temperature": 91,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 0,
            },
        ],
    }
    _, _, load1 = await brew_service.load_recipe_to_device(cfg, base_recipe, cli_transport="sim")
    brew_id = load1["brew_id"]

    # Untasted brew must NOT appear in similar_high_rated_brews
    ctx_untasted = journal_service.build_agent_context(cfg, bean_id=b2.id, include_simulated=True)
    assert ctx_untasted["similar_high_rated_brews"] == []

    # High-score (5/5) brew DOES appear with recipe_summary AND refine locks baseline!
    journal_service.record_tasting_feedback(
        cfg,
        brew_id,
        {"overall": 5, "balance": {"acidity": 1}, "defects": [], "raw_feedback": "惊艳"},
    )
    ctx_rated = journal_service.build_agent_context(cfg, bean_id=b2.id, include_simulated=True)
    assert len(ctx_rated["similar_high_rated_brews"]) == 1
    assert ctx_rated["similar_high_rated_brews"][0]["recipe_summary"]["grind_size"] == 55

    ref_five = journal_service.suggest_refinement(cfg, brew_id)
    assert ref_five.primary_change.parameter == "none"

    # Channeling defect triggers uneven-extraction coarsening
    journal_service.record_tasting_feedback(
        cfg, brew_id, {"overall": 2, "defects": ["channeling"], "raw_feedback": "明显通道"}
    )
    ref_chan = journal_service.suggest_refinement(cfg, brew_id)
    assert ref_chan.primary_change.parameter == "grinder.size"
    assert ref_chan.primary_change.proposed == 57
    assert ref_chan.caution is not None

    # Muddy at rpm=120 and last pour already 'center' must NEVER suggest center -> center!
    journal_service.record_tasting_feedback(
        cfg, brew_id, {"overall": 3, "defects": ["muddy"], "raw_feedback": "浑浊"}
    )
    ref_muddy = journal_service.suggest_refinement(cfg, brew_id)
    assert ref_muddy.primary_change.current != ref_muddy.primary_change.proposed

    # No-grind at 95 °C + sour must lengthen ratio (NOT 95 -> 95) and exclude 'ratio' from keep_unchanged
    no_grind_95 = {
        **base_recipe,
        "id": "nogrind-95-v1",
        "grinder": {"enabled": False, "size": None, "rpm": None},
        "pours": [
            {
                "volume_ml": 80,
                "temperature": 95,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 30,
            },
            {
                "volume_ml": 80,
                "temperature": 95,
                "flow_ml_s": 3.0,
                "pattern": "spiral",
                "pause_s": 15,
            },
            {
                "volume_ml": 80,
                "temperature": 95,
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 0,
            },
        ],
    }
    _, _, load2 = await brew_service.load_recipe_to_device(cfg, no_grind_95, cli_transport="sim")
    journal_service.record_tasting_feedback(
        cfg, load2["brew_id"], {"overall": 2, "defects": ["sour"], "raw_feedback": "尖酸"}
    )
    ref_ng95 = journal_service.suggest_refinement(cfg, load2["brew_id"])
    assert ref_ng95.primary_change.parameter == "ratio"
    assert ref_ng95.primary_change.proposed == 17.0
    assert "ratio" not in ref_ng95.keep_unchanged

    # No-grind at RT + sour must propose RT -> 90 (not "+2 °C")
    no_grind_rt = {
        **no_grind_95,
        "id": "nogrind-rt-v1",
        "pours": [
            {
                "volume_ml": 80,
                "temperature": "RT",
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 30,
            },
            {
                "volume_ml": 80,
                "temperature": "RT",
                "flow_ml_s": 3.0,
                "pattern": "spiral",
                "pause_s": 15,
            },
            {
                "volume_ml": 80,
                "temperature": "RT",
                "flow_ml_s": 3.0,
                "pattern": "center",
                "pause_s": 0,
            },
        ],
    }
    _, _, load3 = await brew_service.load_recipe_to_device(cfg, no_grind_rt, cli_transport="sim")
    journal_service.record_tasting_feedback(
        cfg, load3["brew_id"], {"overall": 2, "defects": ["sour"], "raw_feedback": "酸"}
    )
    ref_rt = journal_service.suggest_refinement(cfg, load3["brew_id"])
    assert ref_rt.primary_change.parameter == "pours[0].temperature"
    assert ref_rt.primary_change.current == "RT"
    assert ref_rt.primary_change.proposed == 90
