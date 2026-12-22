"""Shared bilingual knowledge base loader for xBloom Studio facts, drippers, guides, archetypes, and curated recipes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..config import resolve_knowledge_dir
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe
from ..i18n import DEFAULT_LANGUAGE, Language, normalize_lang


@dataclass(frozen=True)
class KnowledgeEntry:
    id: str
    category: str
    path: Path
    title: str
    summary: str
    lang: Language


class KnowledgeBase:
    """Query Git-tracked (or wheel-bundled) xBloom Studio coffee knowledge and curated recipes.

    Default language is Simplified Chinese (``zh``). English markdown mirrors under
    ``knowledge/en/`` and ``i18n.en`` blocks inside YAML files are transparently used
    when ``lang="en"``, while full-text search indexes both Chinese and English content.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or resolve_knowledge_dir()).resolve()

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
            # Skip mirrored language subtrees and generated JSON schema files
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
            title, summary = self._extract_title_summary(display_path, text, lang=eff_lang)
            entries.append(
                KnowledgeEntry(
                    id=entry_id,
                    category=cat,
                    path=display_path,
                    title=title,
                    summary=summary,
                    lang=eff_lang,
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
        tokens = [tok.lower() for tok in query.split() if tok.strip()]
        scored: list[tuple[int, KnowledgeEntry]] = []
        for entry in self.list_entries(lang=eff_lang, category=category):
            rel = (
                entry.path.relative_to(self.root / "en")
                if entry.path.is_relative_to(self.root / "en")
                else entry.path.relative_to(self.root)
            )
            # Search across BOTH default Chinese and English counterpart text so bilingual queries always hit
            texts = [entry.path.read_text(encoding="utf-8")]
            default_path = self.root / rel
            en_path = self.root / "en" / rel
            for extra in (default_path, en_path):
                if extra != entry.path and extra.is_file():
                    texts.append(extra.read_text(encoding="utf-8"))
            haystack = f"{entry.id} {entry.title} {entry.summary} {' '.join(texts)}".lower()
            score = sum(haystack.count(tok) for tok in tokens) if tokens else 1
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "id": e.id,
                "category": e.category,
                "title": e.title,
                "summary": e.summary,
                "lang": e.lang,
                "score": sc,
            }
            for sc, e in scored[:limit]
        ]

    def show(self, entry_id: str, *, lang: str = DEFAULT_LANGUAGE) -> dict[str, Any]:
        eff_lang = normalize_lang(lang)
        for entry in self.list_entries(lang=eff_lang):
            if entry.id == entry_id or entry.path.stem == entry_id:
                return {
                    "id": entry.id,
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
        )

    def _load_recipe_dir(self, subdir: str, *, group: str | None = None) -> list[Recipe]:
        target_dir = self.root / subdir
        if group:
            target_dir = target_dir / group
        if not target_dir.is_dir():
            return []
        recipes: list[Recipe] = []
        for path in sorted(target_dir.rglob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            recipes.append(Recipe.model_validate(data))
        return recipes

    def list_archetypes(self) -> list[Recipe]:
        """Return generic starter recipe archetypes (`knowledge/archetypes/`)."""
        return self._load_recipe_dir("archetypes")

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
        recipes = self._load_recipe_dir("recipes", group=group)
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
        return self.list_archetypes() + self.list_recipes()

    def _score_recipes(
        self,
        recipes: list[Recipe],
        *,
        process: str | None = None,
        roast_level: str | None = None,
        origin: str | None = None,
        varietal: str | None = None,
        dripper: str | None = None,
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        iced: bool = False,
        lang: Language = DEFAULT_LANGUAGE,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        scored: list[tuple[int, Recipe]] = []
        proc = (process or "").lower()
        roast = (roast_level or "").lower()
        orig = (origin or "").lower()
        var = (varietal or "").lower()
        drip = (dripper or "").lower()

        for r in recipes:
            score = 0
            en_name = r.localized_name("en")
            primary = f"{r.id} {r.name} {en_name} {' '.join(r.tags)}".lower()
            secondary = (
                f"{r.notes or ''} {r.localized_notes('en') or ''} "
                f"{r.localized_target_profile('zh') or ''} {r.localized_target_profile('en') or ''}"
            ).lower()

            if iced and ("iced" in primary or "冰" in primary):
                score += 14
            if not iced and ("iced" in primary or "冰" in primary):
                score -= 10
            if drip and r.dripper == drip:
                score += 4
            if not r.grinder.enabled:
                score -= 4  # Prefer grinder-enabled defaults unless user asks for pre-ground

            # User style preferences (e.g., preferred_ratio=17.0, preferred_pours=5)
            if preferred_ratio is not None and not iced and abs(r.ratio - preferred_ratio) < 0.05:
                score += 8
            if preferred_pours is not None and len(r.pours) == preferred_pours:
                score += 6

            # Origin & varietal affinity
            for token_src, bonus in ((orig, 9), (var, 8)):
                if token_src:
                    for tok in (t for t in token_src.replace("/", " ").split() if len(t) >= 2):
                        if tok in primary:
                            score += bonus
                            break
                        if tok in secondary:
                            score += 3
                            break

            if proc and any(k in proc for k in ("washed", "水洗")):
                if "washed" in primary or "水洗" in primary:
                    score += 10
                elif "washed" in secondary or "水洗" in secondary:
                    score += 2
            if proc and any(k in proc for k in ("natural", "日晒")):
                if "natural" in primary or "日晒" in primary:
                    score += 10
                elif "natural" in secondary or "日晒" in secondary:
                    score += 2
            if proc and any(k in proc for k in ("anaerobic", "厌氧", "特殊", "co-ferment", "碳酸")):
                if "anaerobic" in primary or "厌氧" in primary or "coferment" in primary:
                    score += 12
                elif "anaerobic" in secondary or "厌氧" in secondary:
                    score += 2
            if proc and any(k in proc for k in ("honey", "蜜处理", "蜜")):
                if "honey" in primary or "蜜" in primary:
                    score += 10
                elif "honey" in secondary or "蜜" in secondary:
                    score += 2
            if (
                proc
                and any(k in proc for k in ("decaf", "低因"))
                and ("decaf" in primary or "低因" in primary)
            ):
                score += 14
            if (
                proc
                and any(k in proc for k in ("wet-hulled", "湿刨"))
                and ("wet-hulled" in primary or "湿刨" in primary)
            ):
                score += 14

            if (
                roast
                and "light" in roast
                and "medium" not in roast
                and ("light" in primary or "浅烘" in primary)
            ):
                score += 8
            if (
                roast
                and "medium" in roast
                and "dark" not in roast
                and ("medium" in primary or "中" in primary)
            ):
                score += 6
            if roast and "dark" in roast and ("dark" in primary or "深烘" in primary):
                score += 10

            scored.append((score, r))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "id": r.id,
                "name": r.localized_name(lang),
                "dripper": r.dripper,
                "dose_g": r.dose_g,
                "ratio": r.ratio,
                "total_water_ml": r.total_pour_water_ml,
                "pour_count": len(r.pours),
                "grind_size": r.grinder.size,
                "rpm": r.grinder.rpm,
                "tags": r.tags,
                "score": sc,
                "notes": r.localized_notes(lang),
            }
            for sc, r in scored[:limit]
        ]

    def recommend_archetypes(
        self,
        *,
        process: str | None = None,
        roast_level: str | None = None,
        dripper: str | None = None,
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        iced: bool = False,
        lang: str = DEFAULT_LANGUAGE,
    ) -> list[dict[str, Any]]:
        return self._score_recipes(
            self.list_archetypes(),
            process=process,
            roast_level=roast_level,
            dripper=dripper,
            preferred_ratio=preferred_ratio,
            preferred_pours=preferred_pours,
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
        varietal: str | None = None,
        dripper: str | None = None,
        preferred_ratio: float | None = None,
        preferred_pours: int | None = None,
        iced: bool = False,
        lang: str = DEFAULT_LANGUAGE,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        return self._score_recipes(
            self.list_recipes(),
            process=process,
            roast_level=roast_level,
            origin=origin,
            varietal=varietal,
            dripper=dripper,
            preferred_ratio=preferred_ratio,
            preferred_pours=preferred_pours,
            iced=iced,
            lang=normalize_lang(lang),
            limit=limit,
        )

    @staticmethod
    def _extract_title_summary(
        path: Path, text: str, *, lang: Language = DEFAULT_LANGUAGE
    ) -> tuple[str, str]:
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
                    return title, summary
            except Exception:
                pass
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        title = lines[0].lstrip("# ") if lines else path.stem
        summary = lines[1][:160] if len(lines) > 1 else ""
        return title, summary
