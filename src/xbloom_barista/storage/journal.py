"""File-first personal brew journal store (YAML files as source of truth + rebuildable SQLite index).

All personal data lives in ``XBAR_HOME`` (outside the code Git repository) so users
can optionally sync ``XBAR_HOME`` in a private Git repository with zero binary SQLite
merge conflicts, while retaining fast structured lookup via ``index.sqlite3``.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from ..config import AppConfig
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Bean, BrewRecord, Recipe, TastingFeedback

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def generate_ulid(prefix: str = "") -> str:
    """Dependency-free monotonic-friendly ULID generator (timestamp + randomness)."""
    ts_ms = int(time.time() * 1000)
    rand_bits = secrets.randbits(80)
    value = (ts_ms << 80) | rand_bits
    chars: list[str] = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    ulid = "".join(reversed(chars))
    return f"{prefix}_{ulid}" if prefix else ulid


class JournalStore:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.ensure_dirs()
        self._init_db()

    def ensure_dirs(self) -> None:
        for d in (
            self.config.home_dir,
            self.config.beans_dir,
            self.config.recipes_dir,
            self.config.brews_dir,
            self.config.telemetry_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.config.index_db)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS beans (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    roaster TEXT,
                    origin TEXT,
                    process TEXT,
                    roast_level TEXT,
                    roast_date TEXT,
                    path TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recipes (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    bean_id TEXT,
                    parent_id TEXT,
                    dripper TEXT,
                    dose_g INTEGER,
                    ratio REAL,
                    path TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS brews (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    bean_id TEXT,
                    recipe_id TEXT NOT NULL,
                    transport TEXT NOT NULL,
                    simulated INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    overall INTEGER,
                    path TEXT NOT NULL
                );
                """
            )

    # ------------------------------------------------------------------
    # Beans
    # ------------------------------------------------------------------
    def save_bean(self, bean: Bean) -> Path:
        if bean.created_at is None:
            bean.created_at = datetime.now(UTC)
        path = self.config.beans_dir / f"{bean.id}.yaml"
        self._write_yaml(path, bean.model_dump(mode="json"))
        self._index_bean(bean, path)
        return path

    def get_bean(self, bean_id: str) -> Bean:
        path = self.config.beans_dir / f"{bean_id}.yaml"
        if not path.is_file():
            raise XBarError(
                ErrorCode.E_NOT_FOUND,
                f"Bean '{bean_id}' not found in {self.config.beans_dir}.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        return Bean.model_validate(self._read_yaml(path))

    def list_beans(self) -> list[Bean]:
        beans: list[Bean] = []
        for path in sorted(self.config.beans_dir.glob("*.yaml")):
            beans.append(Bean.model_validate(self._read_yaml(path)))
        return beans

    def _index_bean(self, bean: Bean, path: Path) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO beans (id, name, roaster, origin, process, roast_level, roast_date, path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bean.id,
                    bean.name,
                    bean.roaster,
                    bean.origin,
                    bean.process,
                    bean.roast_level,
                    bean.roast_date.isoformat() if bean.roast_date else None,
                    str(path),
                ),
            )

    # ------------------------------------------------------------------
    # Recipes (immutable versions)
    # ------------------------------------------------------------------
    def save_recipe(self, recipe: Recipe) -> Path:
        path = self.config.recipes_dir / f"{recipe.id}.yaml"
        self._write_yaml(path, recipe.model_dump(mode="json"))
        self._index_recipe(recipe, path)
        return path

    def get_recipe(self, recipe_id: str) -> Recipe:
        path = self.config.recipes_dir / f"{recipe_id}.yaml"
        if not path.is_file():
            raise XBarError(
                ErrorCode.E_NOT_FOUND,
                f"Recipe '{recipe_id}' not found in {self.config.recipes_dir}.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        return Recipe.model_validate(self._read_yaml(path))

    def _index_recipe(self, recipe: Recipe, path: Path) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO recipes (id, name, bean_id, parent_id, dripper, dose_g, ratio, path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    recipe.id,
                    recipe.name,
                    recipe.bean_id,
                    recipe.parent_id,
                    recipe.dripper,
                    recipe.dose_g,
                    recipe.ratio,
                    str(path),
                ),
            )

    # ------------------------------------------------------------------
    # Brews & Tastings (append-only YAML files)
    # ------------------------------------------------------------------
    def save_brew(self, record: BrewRecord) -> Path:
        ym_dir = (
            self.config.brews_dir
            / record.created_at.strftime("%Y")
            / record.created_at.strftime("%m")
        )
        ym_dir.mkdir(parents=True, exist_ok=True)
        path = ym_dir / f"{record.id}.yaml"
        self._write_yaml(path, record.model_dump(mode="json"))
        self._index_brew(record, path)
        return path

    def get_brew(self, brew_id: str) -> BrewRecord:
        with self._connect() as conn:
            row = conn.execute("SELECT path FROM brews WHERE id = ?", (brew_id,)).fetchone()
        if row and Path(row["path"]).is_file():
            return BrewRecord.model_validate(self._read_yaml(Path(row["path"])))
        # Fallback scan if index is stale
        for candidate in self.config.brews_dir.rglob(f"{brew_id}.yaml"):
            return BrewRecord.model_validate(self._read_yaml(candidate))
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Brew record '{brew_id}' not found.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )

    def list_brews(
        self,
        *,
        bean_id: str | None = None,
        include_simulated: bool = False,
        limit: int = 20,
    ) -> list[BrewRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if bean_id is not None:
            clauses.append("bean_id = ?")
            params.append(bean_id)
        if not include_simulated:
            clauses.append("simulated = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT path FROM brews {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        out: list[BrewRecord] = []
        for row in rows:
            p = Path(row["path"])
            if p.is_file():
                out.append(BrewRecord.model_validate(self._read_yaml(p)))
        return out

    def record_tasting(self, brew_id: str, tasting: TastingFeedback) -> BrewRecord:
        record = self.get_brew(brew_id)
        if tasting.recorded_at is None:
            tasting.recorded_at = datetime.now(UTC)
        record.tasting = tasting
        self.save_brew(record)
        return record

    def _index_brew(self, record: BrewRecord, path: Path) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO brews
                (id, created_at, bean_id, recipe_id, transport, simulated, status, overall, path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.created_at.isoformat(),
                    record.bean_id,
                    record.recipe_id,
                    record.execution.transport,
                    1 if record.execution.simulated else 0,
                    record.execution.status,
                    record.tasting.overall if record.tasting else None,
                    str(path),
                ),
            )

    def append_telemetry(self, brew_id: str, events: list[dict[str, Any]]) -> Path:
        path = self.config.telemetry_dir / f"{brew_id}.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            for ev in events:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return path

    def reindex(self) -> dict[str, int]:
        """Rebuild SQLite index cleanly from canonical YAML files in XBAR_HOME."""
        with self._connect() as conn:
            conn.executescript("DELETE FROM beans; DELETE FROM recipes; DELETE FROM brews;")
        counts = {"beans": 0, "recipes": 0, "brews": 0}
        for path in sorted(self.config.beans_dir.glob("*.yaml")):
            bean = Bean.model_validate(self._read_yaml(path))
            self._index_bean(bean, path)
            counts["beans"] += 1
        for path in sorted(self.config.recipes_dir.glob("*.yaml")):
            recipe = Recipe.model_validate(self._read_yaml(path))
            self._index_recipe(recipe, path)
            counts["recipes"] += 1
        for path in sorted(self.config.brews_dir.rglob("*.yaml")):
            brew = BrewRecord.model_validate(self._read_yaml(path))
            self._index_brew(brew, path)
            counts["brews"] += 1
        return counts

    # ------------------------------------------------------------------
    # Preset Sync Snapshot
    # ------------------------------------------------------------------
    def save_preset_snapshot(self, payload: dict[str, Any]) -> Path:
        self._write_yaml(self.config.presets_file, payload)
        return self.config.presets_file

    def load_preset_snapshot(self) -> dict[str, Any] | None:
        if not self.config.presets_file.is_file():
            return None
        return self._read_yaml(self.config.presets_file)

    @staticmethod
    def _write_yaml(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    @staticmethod
    def _read_yaml(path: Path) -> dict[str, Any]:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise XBarError(
                ErrorCode.E_STORAGE,
                f"Expected YAML mapping in {path}.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        return loaded
