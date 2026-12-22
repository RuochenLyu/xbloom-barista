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
