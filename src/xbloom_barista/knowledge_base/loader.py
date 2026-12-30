"""Shared bilingual knowledge base loader, dictionary-free search index, and unbiased method menu."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..config import resolve_knowledge_dir
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe
from ..i18n import DEFAULT_LANGUAGE, Language, normalize_lang

_LANG_SWITCHER_RE = re.compile(r"^(简体中文|\[简体中文\])")


@dataclass(frozen=True)
class KnowledgeEntry:
    id: str
    category: str
    path: Path
    title: str
    summary: str
    lang: Language
    yaml_id: str | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class IndexedRecipe:
    entry_id: str
    source_kind: str  # "archetype" | "recipe"
    path: Path
    recipe: Recipe


def _tokenize_bilingual_query(query: str) -> list[str]:
    """Dictionary-free tokenizer for ASCII words, ratios (1:17, 4:6), and CJK bigrams."""
    cleaned = query.strip().lower()
    if not cleaned:
        return []
    tokens: list[str] = []
    for tok in re.findall(r"[a-z0-9]+(?:[:._-][a-z0-9]+)*", cleaned):
        if tok not in tokens:
            tokens.append(tok)
    for run in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        if len(run) <= 2:
            if run not in tokens:
                tokens.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in tokens:
                    tokens.append(bg)
    return tokens


def _recipe_is_iced(recipe: Recipe) -> bool:
    """Physical check only: a recipe is flash-iced iff it specifies positive server ice weight."""
    return bool(recipe.ice_g is not None and recipe.ice_g > 0)


_PATTERN_ABBR: dict[str, str] = {
    "center": "C",
    "spiral": "S",
    "circular": "O",
}


def format_recipe_compact_params(
    recipe: Recipe,
    *,
    include_dripper: bool = False,
    lang: Language = "zh",
) -> str:
    """Compact single-line recipe spec shared by `context --menu` and `cups` brew history.

    Example: ``15g 1:16|54@100|45/65/70/60|65/92/92/90|45/15/15/0|3.0|S S O C``
    """
    ratio_s = f"{recipe.ratio:g}"
    head = f"{recipe.dose_g}g 1:{ratio_s}"
    if include_dripper or recipe.dripper != "omni":
        head = f"{recipe.dripper} {head}"
    if recipe.ice_g:
        ice_unit = "g冰" if lang == "zh" else "g ice"
        head = f"{head}+{recipe.ice_g}{ice_unit}"
    grind_s = (
        f"{recipe.grinder.size}@{recipe.grinder.rpm}"
        if (recipe.grinder.enabled and recipe.grinder.size is not None)
        else "nogrind"
    )
    vols = "/".join(str(p.volume_ml) for p in recipe.pours)
    temps = "/".join(str(p.temperature) for p in recipe.pours)
    pauses = "/".join(str(p.pause_s) for p in recipe.pours)
    flows_raw = [f"{p.flow_ml_s:g}" for p in recipe.pours]
    flows = flows_raw[0] if len(set(flows_raw)) == 1 else "/".join(flows_raw)
    pats: list[str] = []
    for p in recipe.pours:
        ch = _PATTERN_ABBR.get(p.pattern, p.pattern[:1].upper())
        if p.agitate_before:
            ch = "~" + ch
        if p.agitate_after:
            ch = ch + "~"
        pats.append(ch)
    return f"{head}|{grind_s}|{vols}|{temps}|{pauses}|{flows}|{' '.join(pats)}"


def _recipe_menu_group(item: IndexedRecipe) -> str:
    r = item.recipe
    if _recipe_is_iced(r):
        return "iced"
    if item.source_kind == "archetype":
        return "archetypes"
    if "/drippers/" in item.entry_id:
        return "drippers"
    if "/origins/" in item.entry_id:
        return "origins"
    if r.id.startswith("recipe-1-"):
        return "ratios"
    return "methods"


class KnowledgeBase:
    """Query Git-tracked (or wheel-bundled) xBloom Studio coffee knowledge and curated recipes."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or resolve_knowledge_dir()).resolve()
        self._recipe_cache: list[IndexedRecipe] | None = None

    def _resolve_localized_path(self, rel: Path, lang: Language) -> Path:
        if lang == "en":
            en_candidate = self.root / "en" / rel
            if en_candidate.is_file():
                return en_candidate
        return self.root / rel

    def list_entries(
        self,
        *,
        lang: str = DEFAULT_LANGUAGE,
        category: str | None = None,
    ) -> list[KnowledgeEntry]:
        if not self.root.is_dir():
            return []
        eff_lang = normalize_lang(lang)
        entries: list[KnowledgeEntry] = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            rel = path.relative_to(self.root)
            if rel.parts[0] in ("en", "schemas"):
                continue
            if path.suffix not in (".md", ".yaml", ".yml"):
                continue
            cat = rel.parts[0] if len(rel.parts) > 1 else "root"
            if category and cat != category:
                continue
            entry_id = rel.with_suffix("").as_posix()
            display_path = self._resolve_localized_path(rel, eff_lang)
            text = display_path.read_text(encoding="utf-8")
            title, summary, yaml_id, tags = self._extract_metadata(
                display_path, text, lang=eff_lang
            )
            entries.append(
                KnowledgeEntry(
                    id=entry_id,
                    category=cat,
                    path=display_path,
                    title=title,
                    summary=summary,
                    lang=eff_lang,
                    yaml_id=yaml_id,
                    tags=tags,
                )
            )
        return entries

    def search(
        self,
        query: str,
        *,
        lang: str = DEFAULT_LANGUAGE,
        category: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        eff_lang = normalize_lang(lang)
        tokens = _tokenize_bilingual_query(query)
        scored: list[tuple[int, KnowledgeEntry]] = []
        for entry in self.list_entries(lang=eff_lang, category=category):
            rel = (
                entry.path.relative_to(self.root / "en")
                if entry.path.is_relative_to(self.root / "en")
                else entry.path.relative_to(self.root)
            )
            body_texts = [entry.path.read_text(encoding="utf-8")]
            for extra in (self.root / rel, self.root / "en" / rel):
                if extra != entry.path and extra.is_file():
                    body_texts.append(extra.read_text(encoding="utf-8"))

            title_and_tags = (
                f"{entry.id} {entry.yaml_id or ''} {entry.title} {' '.join(entry.tags)}".lower()
            )
            full_body = " ".join(body_texts).lower()

            if not tokens:
                score = 1
            else:
                matched_tokens = 0
                score = 0
                for tok in tokens:
                    in_head = tok in title_and_tags
                    body_hits = min(full_body.count(tok), 4)
                    if in_head or body_hits > 0:
                        matched_tokens += 1
                    if in_head:
                        score += 8
                    score += body_hits * 2
                if matched_tokens == len(tokens) and len(tokens) > 1:
                    score += 10
                # Down-weight directory/catalog overview pages so concrete guides/recipes rank first
                if entry.path.stem.upper() in ("CATALOG", "README"):
                    score = max(1, score // 4) if score > 0 else 0

            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "id": e.id,
                "yaml_id": e.yaml_id,
                "category": e.category,
                "title": e.title,
                "summary": e.summary,
                "lang": e.lang,
                "score": sc,
            }
            for sc, e in scored[:limit]
        ]

    def show(self, entry_id: str, *, lang: str = DEFAULT_LANGUAGE) -> dict[str, Any]:
        """Resolve a knowledge entry by relative entry_id, file stem, OR YAML recipe/archetype `id`."""
        eff_lang = normalize_lang(lang)
        needle = entry_id.strip()
        for entry in self.list_entries(lang=eff_lang):
            if needle in (entry.id, entry.path.stem) or (
                entry.yaml_id is not None and entry.yaml_id == needle
            ):
                return {
                    "id": entry.id,
                    "yaml_id": entry.yaml_id,
                    "category": entry.category,
                    "title": entry.title,
                    "lang": entry.lang,
                    "path": str(entry.path),
                    "content": entry.path.read_text(encoding="utf-8"),
                }
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Knowledge entry '{entry_id}' not found under {self.root}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            hint="Use `xbar kb list`, `xbar kb archetypes`, or `xbar kb recipes` to view available IDs.",
        )

    def _load_indexed_recipes(self) -> list[IndexedRecipe]:
        if self._recipe_cache is not None:
            return self._recipe_cache
        indexed: list[IndexedRecipe] = []
        for source_kind, subdir in (("archetype", "archetypes"), ("recipe", "recipes")):
            target_dir = self.root / subdir
            if not target_dir.is_dir():
                continue
            for path in sorted(target_dir.rglob("*.yaml")):
                rel = path.relative_to(self.root)
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                recipe = Recipe.model_validate(data)
                indexed.append(
                    IndexedRecipe(
                        entry_id=rel.with_suffix("").as_posix(),
                        source_kind=source_kind,
                        path=path,
                        recipe=recipe,
                    )
                )
        self._recipe_cache = indexed
        return indexed

    def get_recipe(self, identifier: str) -> IndexedRecipe:
        """Fetch a curated recipe or archetype by YAML `id`, `entry_id`, or file stem."""
        needle = identifier.strip()
        for item in self._load_indexed_recipes():
            if needle in (item.recipe.id, item.entry_id, item.path.stem):
                return item
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Curated recipe/archetype '{identifier}' not found.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            hint="Run `xbar kb recipes` or `xbar kb archetypes` to list valid IDs.",
        )

    def list_archetypes(self) -> list[Recipe]:
        """Return generic starter recipe archetypes (`knowledge/archetypes/`)."""
        return [x.recipe for x in self._load_indexed_recipes() if x.source_kind == "archetype"]

    def list_recipes(
        self,
        *,
        group: str | None = None,
        dripper: str | None = None,
        ratio: float | None = None,
        pours: int | None = None,
        tag: str | None = None,
    ) -> list[Recipe]:
        """Return curated brew recipes (`knowledge/recipes/**/*.yaml`) with optional filters."""
        items = [x for x in self._load_indexed_recipes() if x.source_kind == "recipe"]
        if group:
            prefix = f"recipes/{group.strip().lower()}/"
            items = [x for x in items if x.entry_id.startswith(prefix)]
        recipes = [x.recipe for x in items]
        if dripper:
            d_low = dripper.strip().lower()
            recipes = [r for r in recipes if r.dripper == d_low]
        if ratio is not None:
            recipes = [r for r in recipes if abs(r.ratio - ratio) < 0.05]
        if pours is not None:
            recipes = [r for r in recipes if len(r.pours) == pours]
        if tag:
            t_low = tag.strip().lower()
            recipes = [
                r
                for r in recipes
                if any(t_low in tk.lower() for tk in r.tags)
                or t_low in r.id.lower()
                or t_low in r.name.lower()
            ]
        return recipes

    def list_all_curated_recipes(self) -> list[Recipe]:
        """Return all Git-tracked archetypes and curated brew recipes."""
        return [x.recipe for x in self._load_indexed_recipes()]

    def build_menu(
        self,
        *,
        dripper: str | None = "omni",
        grinder_enabled: bool = True,
        water_source: str = "tank",
        lang: str = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        """Build an unbiased, byte-compact method menu of ALL hardware-compatible recipes.

        Applies ONLY hard physical compatibility filters (dripper, grinder mode, water cap).
        Zero bean scoring, zero ranking bias, fixed deterministic group ordering so the LLM
        can see every compatible brewing method equally.
        """
        eff_lang = normalize_lang(lang)
        water_cap = spec.effective_water_limit_ml(water_source)
        drip_req = (dripper or "omni").strip().lower()
        show_all_drippers = drip_req == "all"

        compatible: list[IndexedRecipe] = []
        for item in self._load_indexed_recipes():
            r = item.recipe
            if not show_all_drippers and r.dripper != drip_req:
                continue
            if grinder_enabled and not r.grinder.enabled:
                continue
            if not grinder_enabled and r.grinder.enabled:
                continue
            if r.planned_water_ml > water_cap:
                continue
            compatible.append(item)

        group_order = (
            ("ratios", "methods", "origins", "archetypes", "iced", "drippers")
            if show_all_drippers
            else ("ratios", "methods", "origins", "archetypes", "iced")
        )
        group_titles = (
            {
                "ratios": "比例基准",
                "methods": "流派与名家技法",
                "origins": "产区与处理法专项",
                "archetypes": "通用原型",
                "iced": "冰手冲",
                "drippers": "滤杯专项",
            }
            if eff_lang == "zh"
            else {
                "ratios": "Ratio Baselines",
                "methods": "Brewing Methods & Champions",
                "origins": "Origins & Processes",
                "archetypes": "Starter Archetypes",
                "iced": "Flash-Iced",
                "drippers": "Dripper Specific",
            }
        )

        grouped: dict[str, list[IndexedRecipe]] = {g: [] for g in group_order}
        for item in compatible:
            g = _recipe_menu_group(item)
            if g not in grouped:
                grouped["methods"].append(item)
            else:
                grouped[g].append(item)

        lines: list[str] = []
        group_counts: dict[str, int] = {}
        for g in group_order:
            items = sorted(grouped[g], key=lambda x: x.recipe.id)
            if not items:
                continue
            group_counts[g] = len(items)
            lines.append(f"# {group_titles[g]}")
            for item in items:
                r = item.recipe
                params_s = format_recipe_compact_params(
                    r, include_dripper=show_all_drippers, lang=eff_lang
                )
                label = r.localized_method_name(eff_lang) or r.localized_name(eff_lang)
                flags: list[str] = []
                tags_low = {t.lower() for t in r.tags}
                if "manual-bypass" in tags_low or "bypass" in tags_low:
                    flags.append("[需手兑]" if eff_lang == "zh" else "[manual-bypass]")
                if any(p.volume_ml > 127 for p in r.pours):
                    flags.append("[>127mL]")
                flag_prefix = "".join(flags)
                label_out = f"{flag_prefix}{label}"
                lines.append(f"{r.id}|{params_s}|{label_out}")

        cols = (
            "id|粉量 比例|研磨@转速|水量|温度|停顿|流速|轨迹|方法"
            if eff_lang == "zh"
            else "id|dose ratio|grind@rpm|pours|temps|pauses|flow|patterns|method"
        )
        return {
            "dripper": drip_req,
            "grinder_enabled": grinder_enabled,
            "count": len(compatible),
            "groups": group_counts,
            "cols": cols,
            "text": "\n".join(lines),
        }

    @staticmethod
    def _extract_metadata(
        path: Path, text: str, *, lang: Language = DEFAULT_LANGUAGE
    ) -> tuple[str, str, str | None, tuple[str, ...]]:
        if path.suffix in (".yaml", ".yml"):
            try:
                data = yaml.safe_load(text)
                if isinstance(data, dict):
                    i18n_block = data.get("i18n", {})
                    loc = i18n_block.get(lang, {}) if isinstance(i18n_block, dict) else {}
                    title = str(
                        (loc.get("name") if isinstance(loc, dict) else None)
                        or data.get("name")
                        or data.get("title")
                        or path.stem
                    )
                    summary = str(
                        (loc.get("description") if isinstance(loc, dict) else None)
                        or (loc.get("notes") if isinstance(loc, dict) else None)
                        or data.get("description")
                        or data.get("notes")
                        or ""
                    )[:160]
                    raw_id = data.get("id")
                    yaml_id = str(raw_id) if isinstance(raw_id, str) and raw_id.strip() else None
                    raw_tags = data.get("tags")
                    tags = tuple(str(x) for x in raw_tags) if isinstance(raw_tags, list) else ()
                    return title, summary, yaml_id, tags
            except Exception:
                pass
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        title = lines[0].lstrip("# ") if lines else path.stem
        summary = ""
        for ln in lines[1:]:
            if _LANG_SWITCHER_RE.match(ln) or ln.startswith("---") or ln.startswith("```"):
                continue
            summary = ln.lstrip("> ").strip()[:160]
            break
        return title, summary, None, ()
