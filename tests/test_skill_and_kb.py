"""Integrity tests for curated bilingual recipes, knowledge base, JSON schema, Agent Skill, and architecture invariants."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import yaml

from xbloom_barista.domain.models import Recipe
from xbloom_barista.knowledge_base.loader import KnowledgeBase
from xbloom_barista.validation.validator import (
    compile_recipe,
    parse_recipe_text,
    validate_recipe_dict,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_all_knowledge_archetypes_recipes_and_examples_pass_l1_to_l4_validation() -> None:
    archetype_files = sorted((REPO_ROOT / "knowledge/archetypes").glob("*.yaml"))
    recipe_files = sorted((REPO_ROOT / "knowledge/recipes").rglob("*.yaml"))
    example_files = sorted((REPO_ROOT / "examples/recipes").glob("*.yaml"))

    assert len(archetype_files) >= 10
    assert len(recipe_files) >= 31
    assert len(example_files) >= 1

    seen_ids: set[str] = set()
    for path in archetype_files + recipe_files + example_files:
        raw = parse_recipe_text(path.read_text(encoding="utf-8"))
        recipe, report = validate_recipe_dict(raw)
        assert recipe is not None, f"{path.name} failed L1 schema: {report.errors}"
        assert report.ok is True, f"{path.name} failed validation: {report.errors}"
        assert recipe.id not in seen_ids, f"Duplicate recipe id '{recipe.id}' in {path}"
        seen_ids.add(recipe.id)

        compiled, plan = compile_recipe(recipe)
        assert compiled.commit_gate_passed is True
        assert plan.contains_start_opcode is False

        # Every curated knowledge recipe/archetype must carry bilingual metadata & tags
        if path.is_relative_to(REPO_ROOT / "knowledge"):
            assert len(recipe.tags) >= 2, f"{path.name} must define searchable tags"
            assert recipe.provenance is not None, f"{path.name} missing provenance"
            assert recipe.provenance.target_profile, f"{path.name} missing target_profile"
            assert recipe.provenance.rationale, f"{path.name} missing rationale"
            assert "en" in recipe.i18n, f"{path.name} missing i18n.en localization"
            en = recipe.i18n["en"]
            assert en.name and en.notes and en.target_profile and en.rationale, (
                f"{path.name} has incomplete i18n.en fields"
            )


def test_recipe_json_schema_matches_pydantic_model() -> None:
    schema_path = REPO_ROOT / "knowledge/schemas/recipe.schema.json"
    assert schema_path.is_file(), "Missing knowledge/schemas/recipe.schema.json"
    tracked = json.loads(schema_path.read_text(encoding="utf-8"))
    assert tracked == Recipe.model_json_schema(), (
        "knowledge/schemas/recipe.schema.json drifted from Recipe.model_json_schema(); "
        "regenerate with `xbar recipe schema > knowledge/schemas/recipe.schema.json`"
    )


def test_bilingual_knowledge_base_search_show_and_mirrors() -> None:
    kb = KnowledgeBase(REPO_ROOT / "knowledge")

    # Default language is Chinese, English mirror served transparently for lang='en'
    doc_zh = kb.show("extraction/cot-framework")
    assert doc_zh["lang"] == "zh"
    assert "溶解度" in doc_zh["content"]

    doc_en = kb.show("extraction/cot-framework", lang="en")
    assert doc_en["lang"] == "en"
    assert "Solubility" in doc_en["content"]

    # Bilingual search hits with both Chinese and English queries
    assert len(kb.search("水洗 浅烘")) >= 1
    assert len(kb.search("washed light", lang="en")) >= 1
    assert any("four-six" in hit["id"] for hit in kb.search("4:6"))
    assert any("geisha" in hit["id"] for hit in kb.search("瑰夏"))
    assert any("geisha" in hit["id"] for hit in kb.search("geisha", lang="en"))

    # Entries must not duplicate mirrored `en/` or `schemas/` subtrees
    entries = kb.list_entries()
    assert all(not e.id.startswith("en/") for e in entries)
    assert all(not e.id.startswith("schemas/") for e in entries)

    # Every Chinese markdown doc in knowledge/ must have an English mirror in knowledge/en/
    kb_root = REPO_ROOT / "knowledge"
    for md_file in sorted(kb_root.rglob("*.md")):
        rel = md_file.relative_to(kb_root)
        if rel.parts[0] == "en":
            continue
        assert (kb_root / "en" / rel).is_file(), f"Missing English KB mirror for {rel}"

    # Core open-source docs must exist in both Chinese default and English mirror
    for zh_rel, en_rel in [
        ("README.md", "README.en.md"),
        ("docs/architecture.md", "docs/en/architecture.md"),
        ("docs/hardware-verification.md", "docs/en/hardware-verification.md"),
        ("CONTRIBUTING.md", "docs/en/contributing.md"),
        ("SECURITY.md", "docs/en/security.md"),
    ]:
        assert (REPO_ROOT / zh_rel).is_file(), f"Missing doc: {zh_rel}"
        assert (REPO_ROOT / en_rel).is_file(), f"Missing English doc mirror: {en_rel}"


def test_agent_skill_frontmatter_and_reference_links_exist() -> None:
    skill_dir = REPO_ROOT / ".agents/skills/xbloom-barista"
    skill_md = skill_dir / "SKILL.md"
    assert skill_md.is_file()
    text = skill_md.read_text(encoding="utf-8")

    match = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    assert match is not None, "SKILL.md missing YAML frontmatter"
    fm = yaml.safe_load(match.group(1))
    assert fm["name"] == "xbloom-barista"
    assert "xBloom Studio" in fm["description"]

    # Every relative markdown link in SKILL.md must resolve to a real file
    for rel_target in re.findall(r"\]\((\./[^)]+)\)", text):
        resolved = (skill_dir / rel_target).resolve()
        assert resolved.is_file(), f"Broken skill reference link: {rel_target}"


def test_recipe_filtering_user_preferences_and_community_converter() -> None:
    from xbloom_barista.services.community_service import convert_community_detail_to_recipe

    kb = KnowledgeBase(REPO_ROOT / "knowledge")

    # Filter 1:17 5-pour curated recipes
    r_17_5 = kb.list_recipes(ratio=17.0, pours=5)
    assert len(r_17_5) >= 5
    assert all(r.ratio == 17.0 and len(r.pours) == 5 for r in r_17_5)

    # Filter iced group
    iced = kb.list_recipes(group="iced")
    assert len(iced) >= 5

    # User preference (1:17, 5 pours) boosts matching curated recipes to top
    recs = kb.recommend_recipes(
        process="Washed",
        roast_level="light",
        dripper="omni",
        preferred_ratio=17.0,
        preferred_pours=5,
    )
    assert recs[0]["ratio"] == 17.0
    assert recs[0]["pour_count"] == 5

    # Community hub detail conversion: maps cloud API patterns (1=center, 2=spiral, 3=circular)
    # and snaps invalid temp 96 -> 95 while passing float32 commit gate
    sample_hub_detail = {
        "id": 1065,
        "name": "1:17 Brian",
        "author": "xBloom",
        "official": True,
        "cup_type": 2,
        "dose_g": 15.0,
        "water_ratio": 17.0,
        "grinder_size": 54.0,
        "rpm": 120,
        "origin": ["Ethiopia"],
        "process": ["Washed"],
        "roast": "Light",
        "flavor": ["Jasmine", "Peach"],
        "share_url": "https://share-h5.xbloom.com/?id=example",
        "pours": [
            {"name": "Bloom", "volume_ml": 60, "temperature_c": 96, "pattern": 3, "pause_s": 40},
            {"name": "P2", "volume_ml": 50, "temperature_c": 95, "pattern": 3, "pause_s": 20},
            {"name": "P3", "volume_ml": 50, "temperature_c": 95, "pattern": 2, "pause_s": 20},
            {"name": "P4", "volume_ml": 45, "temperature_c": 94, "pattern": 1, "pause_s": 15},
            {"name": "P5", "volume_ml": 50, "temperature_c": 94, "pattern": 3, "pause_s": 0},
        ],
    }
    converted, conv_notes = convert_community_detail_to_recipe(sample_hub_detail)
    assert converted.dripper == "omni"
    assert converted.dose_g == 15
    assert converted.ratio == 17.0
    assert [p.pattern for p in converted.pours] == [
        "circular",
        "circular",
        "spiral",
        "center",
        "circular",
    ]
    assert converted.pours[0].temperature == 95  # 96 snapped safely into wire domain
    assert any("96 -> 95" in n for n in conv_notes)
    compiled, plan = compile_recipe(converted)
    assert compiled.commit_gate_passed is True
    assert plan.contains_start_opcode is False


def test_architecture_protocol_isolation_invariants() -> None:
    """Enforce AGENTS.md protocol isolation invariant via static AST analysis."""
    src_root = REPO_ROOT / "src/xbloom_barista"
    allowed_xbloom_importers = {
        "protocol/xbloom_adapter.py",
        "services/community_service.py",
    }

    for py_file in sorted(src_root.rglob("*.py")):
        rel = py_file.relative_to(src_root).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)

        # Top-level bleak imports are forbidden everywhere
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("bleak"), (
                        f"Top-level bleak import forbidden in {rel}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("bleak"), (
                    f"Top-level bleak import forbidden in {rel}"
                )

        # Any xbloom or bleak import anywhere in AST must obey isolation rules
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules = [node.module]
            for mod in modules:
                top = mod.split(".")[0]
                if top == "xbloom":
                    assert rel in allowed_xbloom_importers, (
                        f"Protocol isolation violation: '{rel}' imports 'xbloom'"
                    )
                if top == "bleak":
                    assert rel == "transport/bleak_transport.py", (
                        f"Protocol isolation violation: '{rel}' imports 'bleak'"
                    )
