"""File-first personal brew journal store (YAML files as source of truth + rebuildable SQLite index).

All personal data lives in ``XBAR_HOME`` (outside the code Git repository) so users
can optionally sync ``XBAR_HOME`` in a private Git repository with zero binary SQLite
merge conflicts, while retaining fast structured lookup via ``index.sqlite3``.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import secrets
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from ..config import AppConfig
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import SAFE_ID_PATTERN, Bean, BrewRecord, Recipe, TastingFeedback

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


def _validate_safe_id(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned or not SAFE_ID_PATTERN.fullmatch(cleaned):
        raise XBarError(
            ErrorCode.E_STORAGE,
            f"Unsafe {label} identifier {value!r}; only [A-Za-z0-9._-] without path traversal is allowed.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return cleaned


def _normalize_process_canonical(proc: str | None) -> str | None:
    """Normalize bilingual coffee processing names so '水洗' and 'washed' deduplicate cleanly."""
    if not proc:
        return None
    s = " ".join(proc.strip().lower().split())
    if not s:
        return None
    alias_map = {
        "水洗": "washed",
        "washed": "washed",
        "日晒": "natural",
        "日曬": "natural",
        "natural": "natural",
        "蜜处理": "honey",
        "蜜處理": "honey",
        "honey": "honey",
        "红蜜": "red honey",
        "紅蜜": "red honey",
        "red honey": "red honey",
        "黄蜜": "yellow honey",
        "黃蜜": "yellow honey",
        "yellow honey": "yellow honey",
        "黑蜜": "black honey",
        "black honey": "black honey",
        "白蜜": "white honey",
        "white honey": "white honey",
        "厌氧水洗": "anaerobic washed",
        "厭氧水洗": "anaerobic washed",
        "anaerobic washed": "anaerobic washed",
        "厌氧日晒": "anaerobic natural",
        "厭氧日曬": "anaerobic natural",
        "anaerobic natural": "anaerobic natural",
        "厌氧": "anaerobic",
        "anaerobic": "anaerobic",
        "湿刨": "wet-hulled",
        "wet-hulled": "wet-hulled",
        "wet hulled": "wet-hulled",
    }
    return alias_map.get(s, s)


@contextlib.contextmanager
def brew_record_lock(config: AppConfig, brew_id: str) -> Iterator[None]:
    """Cross-process exclusive lock for mutating a single brew YAML + SQLite row safely."""
    safe_id = _validate_safe_id(brew_id, "brew_id")
    locks_dir = config.home_dir / ".locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_path = locks_dir / f"brew_{safe_id}.lock"
    fh = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(Exception):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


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
            self.config.cards_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.config.index_db, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _safe_path(self, base_dir: Path, filename: str) -> Path:
        base_resolved = base_dir.resolve()
        candidate = (base_resolved / filename).resolve()
        if not candidate.is_relative_to(base_resolved):
            raise XBarError(
                ErrorCode.E_STORAGE,
                f"Refusing path outside storage directory: {filename!r}",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        return candidate

    def _to_index_path(self, path: Path) -> str:
        home_resolved = self.config.home_dir.resolve()
        resolved = path.resolve()
        if resolved.is_relative_to(home_resolved):
            return resolved.relative_to(home_resolved).as_posix()
        return str(resolved)

    def _from_index_path(self, raw_path: str) -> Path | None:
        home_resolved = self.config.home_dir.resolve()
        p = Path(raw_path)
        candidate = p.resolve() if p.is_absolute() else (home_resolved / p).resolve()
        if not candidate.is_relative_to(home_resolved):
            return None
        return candidate if candidate.is_file() else None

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
                    has_feedback INTEGER NOT NULL DEFAULT 0,
                    path TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
        # Transactional write-locked migration & retryable backfill for legacy SQLite indexes
        conn = sqlite3.connect(self.config.index_db, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(brews)").fetchall()}
                added_col = False
                if "has_feedback" not in cols:
                    conn.execute(
                        "ALTER TABLE brews ADD COLUMN has_feedback INTEGER NOT NULL DEFAULT 0"
                    )
                    added_col = True
                meta_row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'has_feedback_backfilled'"
                ).fetchone()
                needs_backfill = added_col or (meta_row is None) or (meta_row["value"] != "1")
                if needs_backfill:
                    rows = list(conn.execute("SELECT id, path FROM brews").fetchall())
                    all_ok = True
                    for row in rows:
                        resolved = self._from_index_path(row["path"])
                        if resolved is None:
                            all_ok = False
                            continue
                        try:
                            rec = BrewRecord.model_validate(self._read_yaml(resolved))
                            has_fb = (
                                1
                                if (rec.tasting and (rec.tasting.raw_feedback or "").strip())
                                else 0
                            )
                            conn.execute(
                                "UPDATE brews SET has_feedback = ? WHERE id = ?",
                                (has_fb, row["id"]),
                            )
                        except Exception:
                            all_ok = False
                    if all_ok:
                        conn.execute(
                            "INSERT OR REPLACE INTO meta (key, value) VALUES ('has_feedback_backfilled', '1')"
                        )
                conn.execute("COMMIT")
            except Exception:
                with contextlib.suppress(Exception):
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Beans
    # ------------------------------------------------------------------
    def save_bean(self, bean: Bean) -> Path:
        _validate_safe_id(bean.id, "bean.id")
        if bean.created_at is None:
            bean.created_at = datetime.now(UTC)
        path = self._safe_path(self.config.beans_dir, f"{bean.id}.yaml")
        self._write_yaml(path, bean.model_dump(mode="json"))
        self._index_bean(bean, path)
        return path

    def get_bean(self, bean_id: str) -> Bean:
        safe_id = _validate_safe_id(bean_id, "bean_id")
        path = self._safe_path(self.config.beans_dir, f"{safe_id}.yaml")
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

    def find_matching_bean(
        self,
        *,
        name: str,
        roaster: str | None = None,
        roast_date: Any = None,
        process: str | None = None,
        warnings_out: list[dict[str, Any]] | None = None,
    ) -> Bean | None:
        """Find an existing bean by normalized (name, roaster, roast_date, process) for deduplication.

        Normalizes bilingual process aliases ('水洗' == 'washed') and avoids merging conflicting
        processes or conflicting roast dates. When roast_date is omitted while multiple dated
        batches exist, matches the most recent batch and emits ``W_BEAN_UNDATED_MATCHED_LATEST``
        instead of spawning duplicate undated bean records on repeated bag scans.
        """
        target_name = " ".join(name.strip().lower().split())
        target_roaster = " ".join(roaster.strip().lower().split()) if roaster else None
        target_proc = _normalize_process_canonical(process)
        target_date = (
            roast_date.isoformat()
            if hasattr(roast_date, "isoformat")
            else (str(roast_date) if roast_date else None)
        )
        candidates: list[Bean] = []
        for existing in self.list_beans():
            ex_name = " ".join(existing.name.strip().lower().split())
            if ex_name != target_name:
                continue
            ex_roaster = (
                " ".join(existing.roaster.strip().lower().split()) if existing.roaster else None
            )
            if target_roaster and ex_roaster and target_roaster != ex_roaster:
                continue
            ex_proc = _normalize_process_canonical(existing.process)
            if target_proc and ex_proc and target_proc != ex_proc:
                continue
            ex_date = existing.roast_date.isoformat() if existing.roast_date else None
            if target_date and ex_date and target_date != ex_date:
                continue
            candidates.append(existing)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        if target_date:
            exact_dated = [
                b for b in candidates if b.roast_date and b.roast_date.isoformat() == target_date
            ]
            if len(exact_dated) == 1:
                return exact_dated[0]
            return None
        # Undated re-scan with multiple existing batches -> match the latest batch (never split memory)
        candidates.sort(
            key=lambda b: (
                b.roast_date.isoformat() if b.roast_date else "",
                b.created_at.isoformat() if b.created_at else "",
            ),
            reverse=True,
        )
        latest = candidates[0]
        if warnings_out is not None:
            warnings_out.append(
                {
                    "code": "W_BEAN_UNDATED_MATCHED_LATEST",
                    "message": (
                        f"Roast date omitted while {len(candidates)} batches of '{name}' exist; "
                        f"matched latest batch '{latest.id}' (roast_date={latest.roast_date})."
                    ),
                }
            )
        return latest

    def list_same_name_beans(
        self,
        *,
        name: str,
        roaster: str | None = None,
        process: str | None = None,
        exclude_bean_id: str | None = None,
    ) -> list[Bean]:
        """Return other batches sharing normalized (name, roaster, compatible process), newest first."""
        target_name = " ".join(name.strip().lower().split())
        target_roaster = " ".join(roaster.strip().lower().split()) if roaster else None
        target_proc = _normalize_process_canonical(process)
        out: list[Bean] = []
        for b in self.list_beans():
            if exclude_bean_id and b.id == exclude_bean_id:
                continue
            if " ".join(b.name.strip().lower().split()) != target_name:
                continue
            ex_roaster = " ".join(b.roaster.strip().lower().split()) if b.roaster else None
            if target_roaster and ex_roaster and target_roaster != ex_roaster:
                continue
            ex_proc = _normalize_process_canonical(b.process)
            if target_proc and ex_proc and target_proc != ex_proc:
                continue
            out.append(b)
        out.sort(
            key=lambda b: (
                b.roast_date.isoformat() if b.roast_date else "",
                b.created_at.isoformat() if b.created_at else "",
            ),
            reverse=True,
        )
        return out

    def _index_bean(self, bean: Bean, path: Path) -> None:
        with self._connect() as conn:
            self._insert_bean_row(conn, bean, path)

    def _insert_bean_row(self, conn: sqlite3.Connection, bean: Bean, path: Path) -> None:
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
                self._to_index_path(path),
            ),
        )

    # ------------------------------------------------------------------
    # Recipes (immutable versions unless explicitly allowed)
    # ------------------------------------------------------------------
    def save_recipe(self, recipe: Recipe, *, allow_overwrite: bool = False) -> Path:
        _validate_safe_id(recipe.id, "recipe.id")
        path = self._safe_path(self.config.recipes_dir, f"{recipe.id}.yaml")
        payload = recipe.model_dump(mode="json")
        if path.is_file() and not allow_overwrite:
            existing = Recipe.model_validate(self._read_yaml(path)).model_dump(mode="json")
            if existing == payload:
                self._index_recipe(recipe, path)
                return path
            raise XBarError(
                ErrorCode.E_STORAGE,
                f"Recipe '{recipe.id}' already exists with different parameters; saved recipes are immutable.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
                hint="Assign a new recipe id with `parent_id` pointing to the base recipe, or pass allow_overwrite=True explicitly.",
            )
        self._write_yaml(path, payload)
        self._index_recipe(recipe, path)
        return path

    def get_recipe(self, recipe_id: str) -> Recipe:
        safe_id = _validate_safe_id(recipe_id, "recipe_id")
        path = self._safe_path(self.config.recipes_dir, f"{safe_id}.yaml")
        if not path.is_file():
            raise XBarError(
                ErrorCode.E_NOT_FOUND,
                f"Recipe '{recipe_id}' not found in {self.config.recipes_dir}.",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            )
        return Recipe.model_validate(self._read_yaml(path))

    def _index_recipe(self, recipe: Recipe, path: Path) -> None:
        with self._connect() as conn:
            self._insert_recipe_row(conn, recipe, path)

    def _insert_recipe_row(self, conn: sqlite3.Connection, recipe: Recipe, path: Path) -> None:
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
                self._to_index_path(path),
            ),
        )

    # ------------------------------------------------------------------
    # Brews & Tastings (append-only YAML files)
    # ------------------------------------------------------------------
    def save_brew(self, record: BrewRecord) -> Path:
        _validate_safe_id(record.id, "brew.id")
        ym_dir = (
            self.config.brews_dir
            / record.created_at.strftime("%Y")
            / record.created_at.strftime("%m")
        )
        ym_dir.mkdir(parents=True, exist_ok=True)
        path = self._safe_path(ym_dir, f"{record.id}.yaml")
        self._write_yaml(path, record.model_dump(mode="json"))
        self._index_brew(record, path)
        return path

    def get_brew(self, brew_id: str) -> BrewRecord:
        safe_id = _validate_safe_id(brew_id, "brew_id")
        with self._connect() as conn:
            row = conn.execute("SELECT path FROM brews WHERE id = ?", (safe_id,)).fetchone()
        if row:
            resolved = self._from_index_path(row["path"])
            if resolved is not None:
                return BrewRecord.model_validate(self._read_yaml(resolved))
        # Fallback scan if index is stale or moved
        for candidate in self.config.brews_dir.rglob(f"{safe_id}.yaml"):
            if candidate.resolve().is_relative_to(self.config.brews_dir.resolve()):
                record = BrewRecord.model_validate(self._read_yaml(candidate))
                self._index_brew(record, candidate)
                return record
        raise XBarError(
            ErrorCode.E_NOT_FOUND,
            f"Brew record '{brew_id}' not found.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
        )

    def _query_brews_raw(
        self,
        *,
        bean_id: str | None,
        include_simulated: bool,
        limit: int,
    ) -> list[sqlite3.Row]:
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
            return list(conn.execute(query, params).fetchall())

    def list_brews(
        self,
        *,
        bean_id: str | None = None,
        include_simulated: bool = False,
        limit: int = 20,
    ) -> list[BrewRecord]:
        if bean_id is not None:
            _validate_safe_id(bean_id, "bean_id")
        rows = self._query_brews_raw(
            bean_id=bean_id, include_simulated=include_simulated, limit=limit
        )
        # Auto-heal if SQLite index is empty or contains stale/moved paths while YAML files exist
        stale = False
        out: list[BrewRecord] = []
        for row in rows:
            resolved = self._from_index_path(row["path"])
            if resolved is None:
                stale = True
                break
            out.append(BrewRecord.model_validate(self._read_yaml(resolved)))

        if not stale and not out:
            with self._connect() as conn:
                total_indexed = conn.execute("SELECT COUNT(*) FROM brews").fetchone()[0]
            if total_indexed == 0 and any(self.config.brews_dir.rglob("*.yaml")):
                stale = True

        if stale:
            self.reindex()
            rows = self._query_brews_raw(
                bean_id=bean_id, include_simulated=include_simulated, limit=limit
            )
            out = []
            for row in rows:
                resolved = self._from_index_path(row["path"])
                if resolved is not None:
                    out.append(BrewRecord.model_validate(self._read_yaml(resolved)))
        return out

    def list_brews_for_bean_ids(
        self,
        bean_ids: list[str],
        *,
        include_simulated: bool = False,
        limit: int = 10,
    ) -> list[BrewRecord]:
        if not bean_ids:
            return []
        safe_ids = [_validate_safe_id(bid, "bean_id") for bid in bean_ids]
        placeholders = ",".join("?" for _ in safe_ids)
        sim_clause = "" if include_simulated else " AND simulated = 0"
        query = (
            f"SELECT path FROM brews WHERE bean_id IN ({placeholders}){sim_clause} "
            "ORDER BY created_at DESC LIMIT ?"
        )
        with self._connect() as conn:
            rows = list(conn.execute(query, [*safe_ids, limit]).fetchall())
        out: list[BrewRecord] = []
        for row in rows:
            resolved = self._from_index_path(row["path"])
            if resolved is not None:
                out.append(BrewRecord.model_validate(self._read_yaml(resolved)))
        return out

    def list_brews_with_feedback(
        self,
        *,
        exclude_bean_ids: set[str] | None = None,
        include_simulated: bool = False,
        limit: int = 20,
    ) -> list[BrewRecord]:
        sim_clause = "" if include_simulated else " AND simulated = 0"
        query = (
            f"SELECT path FROM brews WHERE has_feedback = 1{sim_clause} "
            "ORDER BY created_at DESC LIMIT ?"
        )
        with self._connect() as conn:
            rows = list(conn.execute(query, (limit * 2,)).fetchall())
        out: list[BrewRecord] = []
        excluded = exclude_bean_ids or set()
        for row in rows:
            resolved = self._from_index_path(row["path"])
            if resolved is None:
                continue
            rec = BrewRecord.model_validate(self._read_yaml(resolved))
            if rec.bean_id and rec.bean_id in excluded:
                continue
            if rec.tasting and (rec.tasting.raw_feedback or "").strip():
                out.append(rec)
                if len(out) >= limit:
                    break
        return out

    def save_brew_preserving_tasting(self, record: BrewRecord) -> Path:
        """Save execution/summary updates under per-brew lock without clobbering concurrent tasting notes."""
        with brew_record_lock(self.config, record.id):
            with contextlib.suppress(XBarError):
                latest = self.get_brew(record.id)
                if latest.tasting is not None and (
                    record.tasting is None
                    or (
                        latest.tasting.recorded_at
                        and (
                            record.tasting.recorded_at is None
                            or latest.tasting.recorded_at >= record.tasting.recorded_at
                        )
                    )
                ):
                    record.tasting = latest.tasting
            return self.save_brew(record)

    def record_tasting(
        self,
        brew_id: str,
        tasting: TastingFeedback,
        *,
        merge_existing: bool = True,
        explicit_balance_keys: set[str] | None = None,
        explicit_defects: bool | None = None,
    ) -> BrewRecord:
        with brew_record_lock(self.config, brew_id):
            record = self.get_brew(brew_id)
            if tasting.recorded_at is None:
                tasting.recorded_at = datetime.now(UTC)
            if merge_existing and record.tasting is not None:
                prev = record.tasting
                # Merge verbatim notes idempotently (handles single-line AND multi-line retries)
                prev_text = (prev.raw_feedback or "").strip()
                new_text = (tasting.raw_feedback or "").strip()
                if prev_text and new_text:
                    prev_lines = [p.strip() for p in prev_text.splitlines() if p.strip()]
                    new_lines = [p.strip() for p in new_text.splitlines() if p.strip()]
                    prev_norm = "\n".join(prev_lines)
                    new_norm = "\n".join(new_lines)
                    if (
                        new_norm == prev_norm
                        or (len(new_lines) == 1 and new_norm in prev_lines)
                        or f"\n{new_norm}\n" in f"\n{prev_norm}\n"
                    ):
                        merged_text = prev_text
                    else:
                        merged_text = f"{prev_text}\n{new_text}"
                else:
                    merged_text = new_text or prev_text
                merged_overall = tasting.overall if tasting.overall is not None else prev.overall
                # Update only explicitly-set (or non-zero when unspecified) balance axes so
                # explicit 0 resets while omitted axes preserve previous values.
                incoming_bal = tasting.balance.model_dump()
                if explicit_balance_keys is not None:
                    bal_updates = {
                        k: incoming_bal[k] for k in explicit_balance_keys if k in incoming_bal
                    }
                else:
                    bal_updates = {k: v for k, v in incoming_bal.items() if v != 0}
                merged_balance = prev.balance.model_copy(update=bal_updates)
                # Preserve existing defects unless defects were explicitly provided or non-empty
                if explicit_defects is True:
                    merged_defects = list(dict.fromkeys(tasting.defects))
                elif explicit_defects is False:
                    merged_defects = list(prev.defects)
                elif tasting.defects:
                    merged_defects = list(dict.fromkeys(tasting.defects))
                else:
                    merged_defects = list(prev.defects)
                tasting = TastingFeedback(
                    overall=merged_overall,
                    balance=merged_balance,
                    defects=merged_defects,
                    raw_feedback=merged_text,
                    recorded_at=tasting.recorded_at,
                )
            record.tasting = tasting
            self.save_brew(record)
            return record

    def _index_brew(self, record: BrewRecord, path: Path) -> None:
        with self._connect() as conn:
            self._insert_brew_row(conn, record, path)

    def _insert_brew_row(self, conn: sqlite3.Connection, record: BrewRecord, path: Path) -> None:
        has_fb = 1 if (record.tasting and (record.tasting.raw_feedback or "").strip()) else 0
        conn.execute(
            """
            INSERT OR REPLACE INTO brews
            (id, created_at, bean_id, recipe_id, transport, simulated, status, overall, has_feedback, path)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                has_fb,
                self._to_index_path(path),
            ),
        )

    def append_telemetry(self, brew_id: str, events: list[dict[str, Any]]) -> Path:
        safe_id = _validate_safe_id(brew_id, "brew_id")
        path = self._safe_path(self.config.telemetry_dir, f"{safe_id}.jsonl")
        with path.open("a", encoding="utf-8") as fh:
            for ev in events:
                sanitized = dict(ev)
                sanitized.pop("serial", None)
                fh.write(json.dumps(sanitized, ensure_ascii=False) + "\n")
        return path

    def read_telemetry(self, brew_id: str) -> list[dict[str, Any]]:
        safe_id = _validate_safe_id(brew_id, "brew_id")
        path = self._safe_path(self.config.telemetry_dir, f"{safe_id}.jsonl")
        if not path.is_file():
            return []
        events: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            with contextlib.suppress(json.JSONDecodeError):
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    obj.pop("serial", None)
                    events.append(obj)
        return events

    def card_paths(self, brew_id: str) -> tuple[Path, Path]:
        safe_id = _validate_safe_id(brew_id, "brew_id")
        self.config.cards_dir.mkdir(parents=True, exist_ok=True)
        return (
            self._safe_path(self.config.cards_dir, f"{safe_id}.svg"),
            self._safe_path(self.config.cards_dir, f"{safe_id}.png"),
        )

    def _list_brews_filtered(
        self,
        *,
        simulated: bool | None = None,
        statuses: tuple[str, ...] | None = None,
        limit: int = 40,
    ) -> list[BrewRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if simulated is not None:
            clauses.append("simulated = ?")
            params.append(1 if simulated else 0)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT path FROM brews {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = list(conn.execute(query, params).fetchall())
        out: list[BrewRecord] = []
        for row in rows:
            resolved = self._from_index_path(row["path"])
            if resolved is not None:
                out.append(BrewRecord.model_validate(self._read_yaml(resolved)))
        return out

    def find_active_or_uncertain_brew(
        self,
        *,
        within_s: float = 900.0,
        simulated: bool | None = None,
    ) -> BrewRecord | None:
        """Return any recent started brew that is still brewing/paused or has uncertain outcome."""
        now = datetime.now(UTC)
        for rec in self._list_brews_filtered(
            simulated=simulated,
            statuses=("brewing", "paused", "unknown"),
            limit=40,
        ):
            if not rec.execution.start_command_sent:
                continue
            created = rec.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            age_s = (now - created).total_seconds()
            if 0.0 <= age_s <= within_s:
                return rec
        return None

    def find_recent_started_brew(
        self,
        recipe_hash: str,
        *,
        physical_hash: str | None = None,
        bean_id: str | None = None,
        within_s: float = 900.0,
        simulated: bool | None = None,
        include_active_or_uncertain: bool = True,
    ) -> BrewRecord | None:
        """Return a blocking recent started brew (active/unknown globally, or recent completed match).

        Filters ``simulated`` and ``status`` in SQL before limiting, and matches by physical wire
        parameters (``physical_hash``) so rewording a recipe or toggling server ice cannot bypass
        duplicate-start protection.
        """
        if include_active_or_uncertain:
            active = self.find_active_or_uncertain_brew(within_s=within_s, simulated=simulated)
            if active is not None:
                return active

        from ..validation.validator import physical_recipe_hash

        now = datetime.now(UTC)
        for rec in self._list_brews_filtered(
            simulated=simulated,
            statuses=("completed",),
            limit=40,
        ):
            if not rec.execution.start_command_sent:
                continue
            matched_hash = rec.recipe_hash == recipe_hash
            if not matched_hash and physical_hash is not None:
                rec_phys: str | None = None
                with contextlib.suppress(Exception):
                    rec_phys = physical_recipe_hash(Recipe.model_validate(rec.recipe_snapshot))
                if rec_phys is None and rec.decision:
                    rec_phys = rec.decision.physical_hash
                matched_hash = rec_phys == physical_hash
            if not matched_hash:
                continue
            if bean_id is not None and rec.bean_id is not None and rec.bean_id != bean_id:
                continue
            created = rec.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            age_s = (now - created).total_seconds()
            if 0.0 <= age_s <= within_s:
                return rec
        return None

    def reindex(self) -> dict[str, int]:
        """Atomically rebuild the SQLite index from canonical YAML files in XBAR_HOME.

        Reads and validates all YAML files before mutating SQLite so a single malformed
        file never wipes the existing index.
        """
        beans_rows: list[tuple[Bean, Path]] = [
            (Bean.model_validate(self._read_yaml(path)), path)
            for path in sorted(self.config.beans_dir.glob("*.yaml"))
        ]
        recipe_rows: list[tuple[Recipe, Path]] = [
            (Recipe.model_validate(self._read_yaml(path)), path)
            for path in sorted(self.config.recipes_dir.glob("*.yaml"))
        ]
        brew_rows: list[tuple[BrewRecord, Path]] = [
            (BrewRecord.model_validate(self._read_yaml(path)), path)
            for path in sorted(self.config.brews_dir.rglob("*.yaml"))
        ]

        with self._connect() as conn:
            conn.execute("DELETE FROM beans")
            conn.execute("DELETE FROM recipes")
            conn.execute("DELETE FROM brews")
            for bean, path in beans_rows:
                self._insert_bean_row(conn, bean, path)
            for recipe, path in recipe_rows:
                self._insert_recipe_row(conn, recipe, path)
            for brew, path in brew_rows:
                self._insert_brew_row(conn, brew, path)

        return {
            "beans": len(beans_rows),
            "recipes": len(recipe_rows),
            "brews": len(brew_rows),
        }

    def prune_card_cache(self, max_cards: int) -> dict[str, int]:
        """Remove duplicate intermediate SVGs (when sibling PNG exists) and bound rendered card cache."""
        cards_dir = self.config.cards_dir
        dup_svgs = 0
        old_cards = 0
        freed_bytes = 0
        if not cards_dir.is_dir():
            return {
                "duplicate_svgs_removed": 0,
                "old_cards_removed": 0,
                "freed_bytes": 0,
            }

        # 1. Remove duplicate .svg whenever a matching .png already exists
        for svg_file in list(cards_dir.glob("*.svg")):
            if svg_file.with_suffix(".png").is_file():
                with contextlib.suppress(OSError):
                    freed_bytes += svg_file.stat().st_size
                    svg_file.unlink()
                    dup_svgs += 1

        # 2. Keep newest `max_cards` brew card groups (0 disables pruning)
        if max_cards > 0:
            groups: dict[str, list[Path]] = {}
            for f in cards_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".png", ".svg"):
                    groups.setdefault(f.stem, []).append(f)
            if len(groups) > max_cards:
                ordered = sorted(
                    groups.items(),
                    key=lambda kv: max(p.stat().st_mtime for p in kv[1]),
                    reverse=True,
                )
                for _stem, files in ordered[max_cards:]:
                    for f in files:
                        with contextlib.suppress(OSError):
                            freed_bytes += f.stat().st_size
                            f.unlink()
                            old_cards += 1

        return {
            "duplicate_svgs_removed": dup_svgs,
            "old_cards_removed": old_cards,
            "freed_bytes": freed_bytes,
        }

    def clean_storage(
        self,
        *,
        keep_cards: int = 30,
        keep_plans: int = 10,
        prune_telemetry_days: int | None = None,
    ) -> dict[str, int]:
        """Clean duplicate SVGs, excess card cache, stale temp plans/jobs, and optional old raw telemetry."""
        card_res = self.prune_card_cache(keep_cards)
        freed_bytes = card_res["freed_bytes"]
        old_plans = 0
        old_jobs = 0
        old_telemetry = 0

        now_ts = time.time()
        plans_dir = self.config.home_dir / ".plans"
        if plans_dir.is_dir():
            plan_files = sorted(
                (p for p in plans_dir.glob("*.yaml") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            kept_fresh = 0
            for p in plan_files:
                try:
                    st = p.stat()
                except OSError:
                    continue
                expired = (now_ts - st.st_mtime) > 86400.0
                if expired or kept_fresh >= max(0, keep_plans):
                    with contextlib.suppress(OSError):
                        freed_bytes += st.st_size
                        p.unlink()
                        old_plans += 1
                else:
                    kept_fresh += 1

        jobs_dir = self.config.home_dir / ".jobs"
        if jobs_dir.is_dir():
            for p in jobs_dir.iterdir():
                if p.is_file() and (now_ts - p.stat().st_mtime) > 86400.0:
                    with contextlib.suppress(OSError):
                        freed_bytes += p.stat().st_size
                        p.unlink()
                        old_jobs += 1

        if prune_telemetry_days is not None and prune_telemetry_days >= 0:
            cutoff_ts = now_ts - float(prune_telemetry_days) * 86400.0
            for tf in self.config.telemetry_dir.rglob("*.jsonl"):
                if not tf.is_file():
                    continue
                if tf.stat().st_mtime > cutoff_ts:
                    continue
                brew_id = tf.stem
                try:
                    rec = self.get_brew(brew_id)
                except XBarError:
                    continue
                # Only prune raw telemetry after curve_points are safely persisted in BrewSummary
                if (
                    rec.execution.status == "completed"
                    and rec.summary is not None
                    and bool(rec.summary.curve_points)
                ):
                    with contextlib.suppress(OSError):
                        freed_bytes += tf.stat().st_size
                        tf.unlink()
                        old_telemetry += 1

        removed_total = (
            card_res["duplicate_svgs_removed"]
            + card_res["old_cards_removed"]
            + old_plans
            + old_jobs
            + old_telemetry
        )
        return {
            "removed_files": removed_total,
            "freed_bytes": freed_bytes,
            "duplicate_svgs_removed": card_res["duplicate_svgs_removed"],
            "old_cards_removed": card_res["old_cards_removed"],
            "old_plans_removed": old_plans,
            "old_jobs_removed": old_jobs,
            "old_telemetry_removed": old_telemetry,
        }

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
        content = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise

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
