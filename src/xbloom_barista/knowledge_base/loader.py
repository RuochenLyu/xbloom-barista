"""Shared knowledge base loader for xBloom Studio facts, drippers, extraction guides, and archetypes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..config import resolve_repo_root
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe


@dataclass(frozen=True)
class KnowledgeEntry:
    id: str
    category: str
    path: Path
    title: str
    summary: str


class KnowledgeBase:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or (resolve_repo_root() / "knowledge")).resolve()

    def list_entries(self) -> list[KnowledgeEntry]:
        if not self.root.is_dir():
            return []
        entries: list[KnowledgeEntry] = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix not in (".md", ".yaml", ".yml"):
                continue
            rel = path.relative_to(self.root)
            category = rel.parts[0] if len(rel.parts) > 1 else "root"
            entry_id = rel.with_suffix("").as_posix()
            text = path.read_text(encoding="utf-8")
            title, summary = self._extract_title_summary(path, text)
            entries.append(
                KnowledgeEntry(
                    id=entry_id,
                    category=category,
                    path=path,
                    title=title,
                    summary=summary,
                )
            )
        return entries

    def search(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        tokens = [t.lower() for t in query.split() if t.strip()]
        scored: list[tuple[int, KnowledgeEntry]] = []
        for entry in self.list_entries():
            haystack = f"{entry.id} {entry.title} {entry.summary} {entry.path.read_text(encoding='utf-8')}".lower()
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
                "score": sc,
            }
            for sc, e in scored[:limit]
        ]

    def show(self, entry_id: str) -> dict[str, Any]:
        for entry in self.list_entries():
            if entry.id == entry_id or entry.path.stem == entry_id:
                return {
                    "id": entry.id,
                    "category": entry.category,
                    "title": entry.title,
                    "path": str(entry.path),
                    "content": entry.path.read_text(encoding="utf-8"),
                }
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Knowledge entry '{entry_id}' not found under {self.root}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )

    def list_archetypes(self) -> list[Recipe]:
        arch_dir = self.root / "archetypes"
        if not arch_dir.is_dir():
            return []
        recipes: list[Recipe] = []
        for path in sorted(arch_dir.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            recipes.append(Recipe.model_validate(data))
        return recipes

    def recommend_archetypes(
        self,
        *,
        process: str | None = None,
        roast_level: str | None = None,
        iced: bool = False,
    ) -> list[dict[str, Any]]:
        archetypes = self.list_archetypes()
        scored: list[tuple[int, Recipe]] = []
        proc = (process or "").lower()
        roast = (roast_level or "").lower()
        for r in archetypes:
            score = 0
            primary = f"{r.id} {r.name}".lower()
            secondary = (
                f"{r.notes or ''} {(r.provenance.target_profile if r.provenance else '')}".lower()
            )
            if iced and "iced" in primary:
                score += 12
            if not iced and "iced" in primary:
                score -= 8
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
            if proc and any(k in proc for k in ("anaerobic", "厌氧", "特殊")):
                if "anaerobic" in primary or "厌氧" in primary:
                    score += 12
                elif "anaerobic" in secondary or "厌氧" in secondary:
                    score += 2
            if proc and any(k in proc for k in ("honey", "蜜处理")):
                if "honey" in primary or "蜜" in primary:
                    score += 10
                elif "honey" in secondary or "蜜" in secondary:
                    score += 2
            if roast and "light" in roast and "medium" not in roast:
                if "light" in primary or "浅烘" in primary:
                    score += 8
            if roast and "medium" in roast:
                if "medium" in primary or "中" in primary:
                    score += 6
            if roast and "dark" in roast:
                if "dark" in primary or "深烘" in primary:
                    score += 10
            scored.append((score, r))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "id": r.id,
                "name": r.name,
                "dripper": r.dripper,
                "dose_g": r.dose_g,
                "ratio": r.ratio,
                "total_water_ml": r.total_pour_water_ml,
                "grind_size": r.grinder.size,
                "rpm": r.grinder.rpm,
                "score": sc,
                "notes": r.notes,
            }
            for sc, r in scored[:3]
        ]

    @staticmethod
    def _extract_title_summary(path: Path, text: str) -> tuple[str, str]:
        if path.suffix in (".yaml", ".yml"):
            try:
                data = yaml.safe_load(text)
                if isinstance(data, dict):
                    title = str(data.get("name") or data.get("title") or path.stem)
                    summary = str(data.get("description") or data.get("notes") or "")[:160]
                    return title, summary
            except Exception:
                pass
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        title = lines[0].lstrip("# ") if lines else path.stem
        summary = lines[1][:160] if len(lines) > 1 else ""
        return title, summary
