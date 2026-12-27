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

from .domain.errors import ErrorCode, ExitCode, XBarError
from .i18n import DEFAULT_LANGUAGE, Language, resolve_lang

TransportKind = Literal["sim", "ble", "replay"]
WaterSource = Literal["tank", "plumbed", "unknown"]
PostBrewMode = Literal["keep", "restore", "auto", "pro"]

_KB_MARKER_REL = Path("schemas") / "recipe.schema.json"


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
    allow_remote_start: bool = False
    auto_switch_pro: bool = False
    post_brew_mode: PostBrewMode = "keep"
    max_cached_cards: int = 30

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
    def cards_dir(self) -> Path:
        return self.home_dir / "cards"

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


def _is_valid_knowledge_dir(path: Path) -> bool:
    return path.is_dir() and ((path / _KB_MARKER_REL).is_file() or (path / "archetypes").is_dir())


def resolve_repo_root() -> Path:
    """Locate the repository root containing ``knowledge/``."""
    env_kb = os.environ.get("XBAR_REPO_ROOT")
    if env_kb:
        return Path(env_kb).expanduser().resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and _is_valid_knowledge_dir(parent / "knowledge"):
            return parent
    return here.parents[2]


def resolve_knowledge_dir() -> Path:
    """Locate shared knowledge directory without ever getting hijacked by unrelated cwd folders.

    Priority:
      1. Explicit ``XBAR_REPO_ROOT`` environment override
      2. Packaged ``xbloom_barista/_knowledge`` (formal wheel / non-editable installs)
      3. Editable source checkout ``<repo>/knowledge`` verified by ``pyproject.toml``
    """
    env_root = os.environ.get("XBAR_REPO_ROOT")
    if env_root:
        candidate = Path(env_root).expanduser().resolve() / "knowledge"
        if _is_valid_knowledge_dir(candidate):
            return candidate

    packaged_kb = Path(__file__).resolve().parent / "_knowledge"
    if _is_valid_knowledge_dir(packaged_kb):
        return packaged_kb.resolve()

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and _is_valid_knowledge_dir(parent / "knowledge"):
            return (parent / "knowledge").resolve()

    return (resolve_repo_root() / "knowledge").resolve()


def _parse_optional_float(raw: dict, key: str) -> float | None:
    val = raw.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid config value for '{key}': expected a number, got {val!r}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path=key,
            hint=f"Set '{key}' to a numeric value (e.g. 17.0) in config.toml.",
        )
    return float(val)


def _parse_optional_int(raw: dict, key: str) -> int | None:
    val = raw.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, int):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid config value for '{key}': expected an integer, got {val!r}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path=key,
            hint=f"Set '{key}' to an integer (e.g. 5) in config.toml.",
        )
    return int(val)


def load_config(home_override: str | Path | None = None) -> AppConfig:
    home = resolve_home_dir(home_override)
    raw: dict = {}
    cfg_path = home / "config.toml"
    if cfg_path.is_file():
        try:
            with cfg_path.open("rb") as fh:
                raw = tomllib.load(fh)
        except Exception as exc:
            raise XBarError(
                ErrorCode.E_CONFIG,
                f"Failed to parse config file {cfg_path}: {exc}",
                exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
                hint="Fix TOML syntax in ~/.xbloom-barista/config.toml.",
            ) from exc

    file_transport = raw.get("default_transport")
    if file_transport is not None and (
        not isinstance(file_transport, str)
        or file_transport.strip().lower() not in ("sim", "ble", "replay")
    ):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid default_transport in {cfg_path}: {file_transport!r} (expected 'sim', 'ble', or 'replay').",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="default_transport",
            hint='Set `default_transport = "sim"` or `"ble"` in config.toml.',
        )

    env_transport = os.environ.get("XB_TRANSPORT") or os.environ.get("XBAR_TRANSPORT")
    transport_raw = (
        env_transport if env_transport is not None else raw.get("default_transport", "sim")
    )
    transport = str(transport_raw).strip().lower()
    if transport not in ("sim", "ble", "replay"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid transport '{transport_raw}'. Expected one of: sim, ble, replay.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="default_transport",
            hint="Use 'sim', 'ble', or 'replay'; xbar never silently falls back to simulator.",
        )

    water_raw = raw.get("water_source", "tank")
    water_source = str(water_raw).strip().lower()
    if water_source not in ("tank", "plumbed", "unknown"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid water_source '{water_raw}'. Expected one of: tank, plumbed, unknown.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="water_source",
        )

    dripper_raw = str(raw.get("default_dripper", "omni")).strip().lower()
    if dripper_raw not in ("omni", "other", "xpod", "tea"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid default_dripper '{dripper_raw}'. Expected one of: omni, other, xpod, tea.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="default_dripper",
        )

    pref_ratio = _parse_optional_float(raw, "preferred_ratio")
    if pref_ratio is not None and not (5.0 <= pref_ratio <= 25.0):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"preferred_ratio={pref_ratio} out of range [5.0, 25.0].",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="preferred_ratio",
        )

    pref_pours = _parse_optional_int(raw, "preferred_pours")
    if pref_pours is not None and not (1 <= pref_pours <= 9):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"preferred_pours={pref_pours} out of range [1, 9].",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="preferred_pours",
        )

    timeout_val = _parse_optional_float(raw, "command_timeout_s")
    if timeout_val is None:
        timeout_val = 3.0
    elif timeout_val <= 0 or timeout_val > 60.0:
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"command_timeout_s={timeout_val} must be within (0, 60].",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="command_timeout_s",
        )

    raw_remote = raw.get("allow_remote_start", False)
    if not isinstance(raw_remote, bool):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid config value for 'allow_remote_start': expected a boolean (true/false), got {raw_remote!r}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="allow_remote_start",
            hint="Set `allow_remote_start = true` or `false` in config.toml.",
        )

    raw_auto_pro = raw.get("auto_switch_pro", False)
    if not isinstance(raw_auto_pro, bool):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid config value for 'auto_switch_pro': expected a boolean (true/false), got {raw_auto_pro!r}.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="auto_switch_pro",
            hint="Set `auto_switch_pro = true` or `false` in config.toml.",
        )

    raw_post_mode = raw.get("post_brew_mode", "keep")
    post_brew_mode = str(raw_post_mode).strip().lower() if isinstance(raw_post_mode, str) else ""
    if post_brew_mode not in ("keep", "restore", "auto", "pro"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Invalid config value for 'post_brew_mode': {raw_post_mode!r}. Expected one of: keep, restore, auto, pro.",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="post_brew_mode",
            hint='Set `post_brew_mode = "auto"`, `"restore"`, `"pro"`, or `"keep"` in config.toml.',
        )

    max_cards = _parse_optional_int(raw, "max_cached_cards")
    if max_cards is None:
        max_cards = 30
    elif max_cards < 0 or max_cards > 10000:
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"max_cached_cards={max_cards} must be within [0, 10000] (0 disables pruning).",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            path="max_cached_cards",
        )

    language = resolve_lang(config_lang=raw.get("language"))

    return AppConfig(
        home_dir=home,
        default_transport=transport,  # type: ignore[arg-type]
        water_source=water_source,  # type: ignore[arg-type]
        default_dripper=dripper_raw,
        preferred_ratio=pref_ratio,
        preferred_pours=pref_pours,
        language=language,
        device_name=str(raw["device_name"]) if raw.get("device_name") is not None else None,
        device_address=(
            str(raw["device_address"]) if raw.get("device_address") is not None else None
        ),
        command_timeout_s=timeout_val,
        allow_remote_start=raw_remote,
        auto_switch_pro=raw_auto_pro,
        post_brew_mode=post_brew_mode,  # type: ignore[arg-type]
        max_cached_cards=max_cards,
    )


def resolve_transport_name(
    cli_transport: str | None,
    config: AppConfig,
) -> TransportKind:
    """Resolve active transport without ever silently falling back from ble to sim."""
    chosen = (cli_transport or config.default_transport).strip().lower()
    if chosen not in ("sim", "ble", "replay"):
        raise XBarError(
            ErrorCode.E_CONFIG,
            f"Unsupported transport '{chosen}'. Expected one of: sim, ble, replay.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    return chosen  # type: ignore[return-value]
