"""Shared bilingual knowledge base loader, Chinese-aware search index, and 2-stage recipe recommender."""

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

_ROAST_INDEX: dict[str, int] = {
    "ultra_light": 0,
    "ultra-light": 0,
    "light": 1,
    "light_medium": 2,
    "light-medium": 2,
    "medium": 3,
    "medium_dark": 4,
    "medium-dark": 4,
    "dark": 5,
}

_PROCESS_SYNONYMS: dict[str, tuple[str, ...]] = {
    "washed": ("washed", "wet process", "水洗"),
    "natural": ("natural", "dry process", "日晒"),
    "honey": (
        "honey",
        "red-honey",
        "black-honey",
        "yellow-honey",
        "蜜处理",
        "红蜜",
        "黑蜜",
        "黄蜜",
    ),
    "anaerobic": (
        "anaerobic",
        "thermal-shock",
        "thermal shock",
        "co-ferment",
        "coferment",
        "carbonic-maceration",
        "carbonic maceration",
        "yeast-ferment",
        "yeast",
        "enzyme",
        "enzymatic",
        "cm",
        "厌氧",
        "热冲击",
        "碳酸浸渍",
        "酵素",
        "酵母",
        "酒桶",
        "蜜酿",
        "特殊处理",
    ),
    "infused": (
        "infused",
        "floral-infused",
        "窨制",
        "鲜花窨",
        "花香窨",
        "增味",
        "浸香",
    ),
    "wet_hulled": ("wet-hulled", "wet hulled", "giling basah", "湿刨"),
    "decaf": ("decaf", "ea decaf", "swiss water", "低因"),
}

_SPECIALTY_PROCESSES: frozenset[str] = frozenset({"anaerobic", "infused", "decaf", "wet_hulled"})

_ZH_DOMAIN_TERMS: tuple[str, ...] = (
    "极浅烘",
    "中浅烘",
    "中深烘",
    "浅烘",
    "中烘",
    "深烘",
    "水洗",
    "日晒",
    "蜜处理",
    "红蜜",
    "黑蜜",
    "厌氧",
    "酵素",
    "酵母",
    "窨制",
    "碳酸浸渍",
    "热冲击",
    "湿刨",
    "低因",
    "埃塞俄比亚",
    "埃塞",
    "耶加雪菲",
    "耶加",
    "古吉",
    "西达摩",
    "肯尼亚",
    "巴拿马",
    "瑰夏",
    "哥伦比亚",
    "粉红波旁",
    "哥斯达黎加",
    "云南",
    "印尼",
    "曼特宁",
    "冰手冲",
    "冰咖啡",
    "急冷",
    "五段",
    "四段",
    "三段",
    "二段",
    "六段",
    "低温闷蒸",
    "渗透流",
    "双闷蒸",
    "免研磨",
    "外置磨",
    "分享壶",
    "花香",
    "果香",
    "甜感",
    "茶感",
    "黑巧",
)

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
    """Tokenize queries cleanly across English words, ratios (1:17, 4:6), and continuous Chinese."""
    cleaned = query.strip().lower()
    if not cleaned:
        return []
    tokens: list[str] = []
    # Extract ASCII words / ratios / numbers
    for tok in re.findall(r"[a-z0-9]+(?:[:._-][a-z0-9]+)*", cleaned):
        if tok not in tokens:
            tokens.append(tok)
    # Extract known Chinese coffee terms even without spaces (e.g. "埃塞水洗浅烘")
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", cleaned)
    for run in cjk_runs:
        matched_any = False
        for term in _ZH_DOMAIN_TERMS:
            if term in run:
                matched_any = True
                if term not in tokens:
                    tokens.append(term)
        if not matched_any:
            if len(run) <= 4:
                if run not in tokens:
                    tokens.append(run)
            else:
                for i in range(len(run) - 1):
                    bg = run[i : i + 2]
                    if bg not in tokens:
                        tokens.append(bg)
    return tokens


def _canonical_process(text: str | None) -> set[str]:
    if not text:
        return set()
    low = text.lower()
    found: set[str] = set()
    for canon, syns in _PROCESS_SYNONYMS.items():
        if any(s in low for s in syns):
            found.add(canon)
    return found


def _recipe_roast_bands(recipe: Recipe) -> set[int]:
    if recipe.suitability and recipe.suitability.roast_levels:
        return {_ROAST_INDEX[r] for r in recipe.suitability.roast_levels if r in _ROAST_INDEX}
    tag_set = {t.lower() for t in recipe.tags}
    bands: set[int] = set()
    for key, idx in _ROAST_INDEX.items():
        if key in tag_set:
            bands.add(idx)
    return bands


def _recipe_processes(recipe: Recipe) -> set[str]:
    if recipe.suitability and recipe.suitability.processes:
        out: set[str] = set()
        for p in recipe.suitability.processes:
            out |= _canonical_process(p)
        return out
    tag_set = {t.lower() for t in recipe.tags}
    out = set()
    for canon, syns in _PROCESS_SYNONYMS.items():
        if any(s in tag_set for s in syns):
            out.add(canon)
    return out


def _recipe_is_iced(recipe: Recipe) -> bool:
    if recipe.suitability and recipe.suitability.brew_style:
        return recipe.suitability.brew_style == "iced"
    if recipe.ice_g is not None and recipe.ice_g > 0:
        return True
    tag_set = {t.lower() for t in recipe.tags}
    return bool(tag_set & {"iced", "flash-brew", "japanese-iced"}) or "iced" in recipe.id.lower()


def _word_tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", text.lower()))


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

    def _recommend_two_stage(
        self,
        pool: list[IndexedRecipe],
        *,
        process: str | None = None,
        roast_level: str | None = None,
        origin: str | None = None,
        region: str | None = None,
        varietal: str | None = None,
        days_off_roast: int | None = None,
        dripper: str | None = None,
        grinder_enabled: bool = True,
        water_source: str = "tank",
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        goal: str | None = None,
        iced: bool = False,
        lang: Language = DEFAULT_LANGUAGE,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Two-stage recommendation engine:
        Stage 1: Hard compatibility filter (brew style hot/iced, dripper, grinder mode, water cap).
        Stage 2: Bean-first structured scoring (roast distance, exact process, origin/varietal, degassing),
                 then flavor goal & user preference scoring ONLY inside roast-compatible candidates.
        """
        water_cap = spec.effective_water_limit_ml(water_source)
        drip_req = dripper.strip().lower() if dripper else None
        bean_roast_idx = _ROAST_INDEX.get((roast_level or "").strip().lower())
        bean_procs = _canonical_process(process)
        origin_blob = f"{origin or ''} {region or ''}".strip().lower()
        varietal_blob = (varietal or "").strip().lower()
        origin_words = _word_tokens(origin_blob)
        varietal_words = _word_tokens(varietal_blob)
        origin_aliases: dict[str, tuple[str, ...]] = {
            "ethiopia": (
                "埃塞俄比亚",
                "埃塞",
                "耶加雪菲",
                "古吉",
                "西达摩",
                "ethiopia",
                "yirgacheffe",
                "guji",
                "sidamo",
            ),
            "panama": ("巴拿马", "波奎特", "翡翠庄园", "panama", "boquete", "esmeralda"),
            "colombia": ("哥伦比亚", "慧兰", "考卡", "colombia", "huila", "cauca"),
            "costa_rica": ("哥斯达黎加", "塔拉珠", "costa rica", "costa-rica", "tarrazu"),
            "kenya": ("肯尼亚", "涅里", "kenya", "nyeri"),
            "indonesia": (
                "印度尼西亚",
                "印尼",
                "苏门答腊",
                "曼特宁",
                "indonesia",
                "sumatra",
                "mandheling",
            ),
            "yunnan": ("云南", "保山", "普洱", "yunnan"),
        }
        varietal_aliases: dict[str, tuple[str, ...]] = {
            "geisha": ("瑰夏", "艺伎", "geisha", "gesha"),
            "pink_bourbon": ("粉红波旁", "粉波旁", "pink bourbon", "pink-bourbon"),
            "sl28": ("sl28", "sl-28", "sl34"),
            "bourbon": ("波旁", "bourbon"),
            "caturra": ("卡杜拉", "caturra"),
            "catuai": ("卡杜艾", "catuai"),
        }
        bean_origin_keys = {
            key for key, pats in origin_aliases.items() if any(p in origin_blob for p in pats)
        }
        bean_varietal_keys = {
            key for key, pats in varietal_aliases.items() if any(p in varietal_blob for p in pats)
        }
        goal_norm = (goal or "").strip().lower() or None

        # --- Stage 1: Hard compatibility filter ---
        compatible: list[IndexedRecipe] = []
        for item in pool:
            r = item.recipe
            if _recipe_is_iced(r) != iced:
                continue
            if drip_req and r.dripper != drip_req:
                continue
            if grinder_enabled and not r.grinder.enabled:
                continue
            if not grinder_enabled and r.grinder.enabled:
                continue
            if r.planned_water_ml > water_cap:
                continue
            compatible.append(item)

        if not compatible:
            return []

        # --- Stage 2: Structured bean-first scoring ---
        scored: list[tuple[int, int, IndexedRecipe, list[str], list[str]]] = []
        for item in compatible:
            r = item.recipe
            score = 0
            reasons: list[str] = []
            mismatches: list[str] = []

            tag_set = {t.lower() for t in r.tags}
            rec_roasts = _recipe_roast_bands(r)
            rec_procs = _recipe_processes(r)
            rec_words = _word_tokens(f"{r.id} {r.name} {r.localized_name('en')} {' '.join(r.tags)}")

            # 1. Roast level compatibility (primary solubility driver)
            roast_compatible = True
            if bean_roast_idx is not None and rec_roasts:
                min_dist = min(abs(bean_roast_idx - rb) for rb in rec_roasts)
                if min_dist == 0:
                    score += 18
                    reasons.append(f"roast:{roast_level}")
                elif min_dist == 1:
                    score += 8
                    reasons.append(f"roast_adjacent:{roast_level}")
                elif min_dist >= 3:
                    score -= 30
                    roast_compatible = False
                    mismatches.append("roast_incompatible")
                else:
                    score -= 10
                    roast_compatible = False
                    mismatches.append("roast_far")
            elif bean_roast_idx is not None and not rec_roasts and bean_roast_idx >= 4:
                # Generic roast-agnostic recipe (e.g. balanced baseline) is mildly compatible unless dark
                score -= 4
                roast_compatible = False
                mismatches.append("generic_for_dark_bean")

            # 2. Exact processing method match (specialty processes take priority over origin)
            if bean_procs:
                overlap = bean_procs & rec_procs
                bean_spec = bean_procs & _SPECIALTY_PROCESSES
                if bean_spec:
                    spec_overlap = bean_spec & rec_procs
                    if spec_overlap:
                        extra_base = 6 if (overlap - bean_spec) else 0
                        score += 24 + extra_base
                        reasons.append(f"process:{','.join(sorted(overlap))}")
                    elif overlap:
                        # Plain base process (e.g. washed) alone must not drown out a specialty process
                        mismatches.append("specialty_process_unmatched")
                    elif rec_procs:
                        score -= 10
                        mismatches.append("process_mismatch")
                elif overlap:
                    score += 16
                    reasons.append(f"process:{','.join(sorted(overlap))}")
                elif rec_procs:
                    score -= 6
                    mismatches.append("process_mismatch")

            # 3. Origin & varietal match (canonical bilingual aliases + token/substring fallback)
            rec_blob = f"{r.id} {r.name} {r.localized_name('en')} {' '.join(r.tags)}".lower()
            rec_origin_keys = {
                key for key, pats in origin_aliases.items() if any(p in rec_blob for p in pats)
            }
            rec_varietal_keys = {
                key for key, pats in varietal_aliases.items() if any(p in rec_blob for p in pats)
            }
            if bean_origin_keys:
                matched_orig = bean_origin_keys & rec_origin_keys
                if matched_orig:
                    score += 14
                    reasons.append(f"origin:{','.join(sorted(matched_orig))}")
                elif rec_origin_keys:
                    # Penalize another specific origin's bespoke recipe (e.g. Panama Geisha for Ethiopia)
                    score -= 4
            elif origin_words:
                orig_hits = {w for w in origin_words if len(w) >= 3 or ord(w[0]) > 127} & rec_words
                if orig_hits:
                    score += 10
                    reasons.append(f"origin:{','.join(sorted(orig_hits))}")
            if bean_varietal_keys:
                matched_var = bean_varietal_keys & rec_varietal_keys
                if matched_var:
                    score += 10
                    reasons.append(f"varietal:{','.join(sorted(matched_var))}")
            elif varietal_words:
                var_hits = {w for w in varietal_words if len(w) >= 3 or ord(w[0]) > 127} & rec_words
                if var_hits:
                    score += 9
                    reasons.append(f"varietal:{','.join(sorted(var_hits))}")

            # 4. Degassing / days_off_roast affinity
            if days_off_roast is not None:
                bloom_pause = r.pours[0].pause_s if r.pours else 0
                if days_off_roast <= 5:
                    if "double-bloom" in tag_set or bloom_pause >= 40:
                        score += 5
                        reasons.append("fresh_bean_degas")
                elif days_off_roast >= 30 and bloom_pause <= 30:
                    score += 3
                    reasons.append("aged_bean_short_bloom")

            # 5. Taste goal & user preferences apply ONLY inside roast-compatible candidates
            if roast_compatible:
                if goal_norm == "sweet":
                    if (
                        tag_set & {"sweet", "honey", "caramel", "coarse", "equal-pulse"}
                        or "甜" in r.name
                    ):
                        score += 12
                        reasons.append("goal:sweet")
                    if r.ratio <= 15.5:
                        score += 4
                elif goal_norm == "bright":
                    if (
                        tag_set & {"bright", "clarity", "floral", "1-17", "120rpm", "nordic"}
                        or "明亮" in r.name
                        or "通透" in r.name
                    ):
                        score += 12
                        reasons.append("goal:bright")
                    if r.ratio >= 16.5:
                        score += 4
                elif goal_norm == "body":
                    if (
                        tag_set
                        & {"body", "syrupy", "rich", "osmotic-flow", "low-temp", "1-14", "1-15"}
                        or "醇厚" in r.name
                        or "浓郁" in r.name
                    ):
                        score += 12
                        reasons.append("goal:body")
                    if r.ratio <= 15.0:
                        score += 5
                elif goal_norm == "balanced" and (
                    tag_set & {"balanced", "daily", "standard"}
                    or "均衡" in r.name
                    or "平衡" in r.name
                ):
                    score += 6
                    reasons.append("goal:balanced")

                if (
                    preferred_ratio is not None
                    and not iced
                    and abs(r.ratio - preferred_ratio) < 0.05
                ):
                    score += 7
                    reasons.append(f"preferred_ratio:1:{r.ratio}")
                if preferred_pours is not None and len(r.pours) == preferred_pours:
                    score += 5
                    reasons.append(f"preferred_pours:{len(r.pours)}")

            # Deterministic tie-breaker: prefer curated daily baselines over niche large-carafe when score ties
            tie_break = 1 if ("balanced" in tag_set or "daily" in tag_set) else 0
            if item.source_kind == "archetype" and bean_procs and ("decaf" in bean_procs):
                tie_break += 2
            scored.append((score, tie_break, item, reasons, mismatches))

        scored.sort(key=lambda row: (row[0], row[1], row[2].recipe.id), reverse=True)
        out: list[dict[str, Any]] = []
        for sc, _, item, reasons, mismatches in scored[:limit]:
            r = item.recipe
            conf = "high" if sc >= 20 and not mismatches else ("medium" if sc >= 6 else "low")
            out.append(
                {
                    "id": r.id,
                    "entry_id": item.entry_id,
                    "source_kind": item.source_kind,
                    "name": r.localized_name(lang),
                    "method_name": r.localized_method_name(lang),
                    "dripper": r.dripper,
                    "dose_g": r.dose_g,
                    "ratio": r.ratio,
                    "total_water_ml": r.total_pour_water_ml,
                    "ice_g": r.ice_g,
                    "pour_count": len(r.pours),
                    "grind_size": r.grinder.size,
                    "rpm": r.grinder.rpm,
                    "tags": r.tags,
                    "score": sc,
                    "confidence": conf,
                    "reasons": reasons,
                    "mismatches": mismatches,
                    "notes": r.localized_notes(lang),
                }
            )
        return out

    def recommend_archetypes(
        self,
        *,
        process: str | None = None,
        roast_level: str | None = None,
        dripper: str | None = None,
        grinder_enabled: bool = True,
        water_source: str = "tank",
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        goal: str | None = None,
        iced: bool = False,
        lang: str = DEFAULT_LANGUAGE,
    ) -> list[dict[str, Any]]:
        pool = [x for x in self._load_indexed_recipes() if x.source_kind == "archetype"]
        return self._recommend_two_stage(
            pool,
            process=process,
            roast_level=roast_level,
            dripper=dripper,
            grinder_enabled=grinder_enabled,
            water_source=water_source,
            preferred_ratio=preferred_ratio,
            preferred_pours=preferred_pours,
            goal=goal,
            iced=iced,
            lang=normalize_lang(lang),
            limit=3,
        )

    def recommend_recipes(
        self,
        *,
        process: str | None = None,
        roast_level: str | None = None,
        origin: str | None = None,
        region: str | None = None,
        varietal: str | None = None,
        days_off_roast: int | None = None,
        dripper: str | None = None,
        grinder_enabled: bool = True,
        water_source: str = "tank",
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        goal: str | None = None,
        iced: bool = False,
        include_archetypes: bool = True,
        lang: str = DEFAULT_LANGUAGE,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        pool = (
            self._load_indexed_recipes()
            if include_archetypes
            else [x for x in self._load_indexed_recipes() if x.source_kind == "recipe"]
        )
        return self._recommend_two_stage(
            pool,
            process=process,
            roast_level=roast_level,
            origin=origin,
            region=region,
            varietal=varietal,
            days_off_roast=days_off_roast,
            dripper=dripper,
            grinder_enabled=grinder_enabled,
            water_source=water_source,
            preferred_ratio=preferred_ratio,
            preferred_pours=preferred_pours,
            goal=goal,
            iced=iced,
            lang=normalize_lang(lang),
            limit=limit,
        )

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
