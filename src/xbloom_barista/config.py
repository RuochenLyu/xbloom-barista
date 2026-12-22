"""Runtime configuration and directory resolution for xbloom-barista.

Personal user data (beans, recipes, brew records, telemetry, device pairing)
lives outside the Git repository under ``XBAR_HOME`` (default: ``~/.xbloom-barista``).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .i18n import DEFAULT_LANGUAGE, Language, resolve_lang

TransportKind = Literal["sim", "ble", "replay"]
WaterSource = Literal["tank", "plumbed", "unknown"]


@dataclass(frozen=True)
class AppConfig:
    home_dir: Path
    default_transport: TransportKind = "sim"
    water_source: WaterSource = "tank"
    default_dripper: str = "omni"
    preferred_ratio: float | None = None
    preferred_pours: int | None = None
    language: Language = DEFAULT_LANGUAGE
    device_name: str | None = None
    device_address: str | None = None
    command_timeout_s: float = 3.0
    allow_remote_start: bool = False  # Always disabled by default; requires physical confirmation.

    @property
    def config_file(self) -> Path:
        return self.home_dir / "config.toml"

    @property
    def beans_dir(self) -> Path:
        return self.home_dir / "beans"

    @property
    def recipes_dir(self) -> Path:
        return self.home_dir / "recipes"

    @property
    def brews_dir(self) -> Path:
        return self.home_dir / "brews"

    @property
    def telemetry_dir(self) -> Path:
        return self.home_dir / "telemetry"

    @property
    def presets_file(self) -> Path:
        return self.home_dir / "presets.yaml"

    @property
    def index_db(self) -> Path:
        return self.home_dir / "index.sqlite3"

    @property
    def lock_file(self) -> Path:
        return self.home_dir / "ble.lock"


def resolve_home_dir(override: str | Path | None = None) -> Path:
    if override is not None:
        return Path(override).expanduser().resolve()
    env_home = os.environ.get("XBAR_HOME") or os.environ.get("XB_DATA_DIR")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".xbloom-barista").resolve()


def resolve_repo_root() -> Path:
    """Locate the repository root containing ``knowledge/``."""
    # 1. Explicit env override
    env_kb = os.environ.get("XBAR_REPO_ROOT")
    if env_kb:
        return Path(env_kb).expanduser().resolve()
    # 2. Walk up from this module (editable/source checkout)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "knowledge").is_dir():
            return parent
    # 3. Fallback to cwd
    cwd = Path.cwd()
    if (cwd / "knowledge").is_dir():
        return cwd
    return here.parents[2]


def resolve_knowledge_dir() -> Path:
    """Locate the shared knowledge directory (checkout `knowledge/` or wheel `_knowledge/`)."""
    repo_kb = resolve_repo_root() / "knowledge"
    if repo_kb.is_dir():
        return repo_kb.resolve()
    packaged_kb = Path(__file__).resolve().parent / "_knowledge"
    if packaged_kb.is_dir():
        return packaged_kb.resolve()
    return repo_kb.resolve()


def load_config(home_override: str | Path | None = None) -> AppConfig:
    home = resolve_home_dir(home_override)
    raw: dict = {}
    cfg_path = home / "config.toml"
    if cfg_path.is_file():
        with cfg_path.open("rb") as fh:
            raw = tomllib.load(fh)

    env_transport = os.environ.get("XB_TRANSPORT") or os.environ.get("XBAR_TRANSPORT")
    transport = str(env_transport or raw.get("default_transport", "sim")).lower()
    if transport not in ("sim", "ble", "replay"):
        transport = "sim"

    water_source = str(raw.get("water_source", "tank")).lower()
    if water_source not in ("tank", "plumbed", "unknown"):
        water_source = "tank"

    language = resolve_lang(config_lang=raw.get("language"))

    pref_ratio = raw.get("preferred_ratio")
    pref_pours = raw.get("preferred_pours")

    return AppConfig(
        home_dir=home,
        default_transport=transport,  # type: ignore[arg-type]
        water_source=water_source,  # type: ignore[arg-type]
        default_dripper=str(raw.get("default_dripper", "omni")),
        preferred_ratio=float(pref_ratio) if pref_ratio is not None else None,
        preferred_pours=int(pref_pours) if pref_pours is not None else None,
        language=language,
        device_name=raw.get("device_name"),
        device_address=raw.get("device_address"),
        command_timeout_s=float(raw.get("command_timeout_s", 3.0)),
        allow_remote_start=bool(raw.get("allow_remote_start", False)),
    )


def resolve_transport_name(
    cli_transport: str | None,
    config: AppConfig,
) -> TransportKind:
    """Resolve active transport without ever silently falling back from ble to sim."""
    chosen = (cli_transport or config.default_transport).lower()
    if chosen not in ("sim", "ble", "replay"):
        raise ValueError(f"Unsupported transport '{chosen}'. Expected one of: sim, ble, replay.")
    return chosen  # type: ignore[return-value]
