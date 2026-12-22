"""Integrity tests for Git-tracked knowledge base archetypes, examples, and Agent Skill."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from xbloom_barista.knowledge_base.loader import KnowledgeBase
from xbloom_barista.validation.validator import (
    compile_recipe,
    parse_recipe_text,
    validate_recipe_dict,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_all_knowledge_archetypes_and_examples_pass_l1_to_l4_validation() -> None:
    recipe_files = sorted((REPO_ROOT / "knowledge/archetypes").glob("*.yaml")) + sorted(
        (REPO_ROOT / "examples/recipes").glob("*.yaml")
    )
    assert len(recipe_files) >= 7
    for path in recipe_files:
        raw = parse_recipe_text(path.read_text(encoding="utf-8"))
        recipe, report = validate_recipe_dict(raw)
        assert recipe is not None, f"{path.name} failed L1 schema: {report.errors}"
        assert report.ok is True, f"{path.name} failed validation: {report.errors}"
        compiled, plan = compile_recipe(recipe)
        assert compiled.commit_gate_passed is True
        assert plan.contains_start_opcode is False


def test_knowledge_base_search_and_show() -> None:
    kb = KnowledgeBase(REPO_ROOT / "knowledge")
    hits = kb.search("washed light")
    assert len(hits) >= 1
    doc = kb.show("extraction/cot-framework")
    assert "Solubility" in doc["content"]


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
