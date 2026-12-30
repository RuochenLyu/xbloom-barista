"""Strict Pydantic v2 domain models for recipes, beans, brews, tastings, and presets."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import spec

DripperName = Literal["xpod", "omni", "other", "tea"]
PatternName = Literal["center", "circular", "spiral"]
SlotName = Literal["A", "B", "C"]
RoastLevel = Literal[
    "ultra_light", "light", "light_medium", "medium", "medium_dark", "dark", "unknown"
]
BrewStyle = Literal["hot", "iced"]

SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_safe_identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string identifier.")
    cleaned = value.strip()
    if not cleaned or ".." in cleaned or not SAFE_ID_PATTERN.match(cleaned):
        raise ValueError(
            f"'{field_name}'={value!r} is not a safe identifier "
            "(allowed: ASCII letters/digits/._-, starting with alphanumeric, max 128 chars, no '..')."
        )
    return cleaned


def _reject_bool_or_nonfinite(value: Any, field_name: str) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"'{field_name}' must not be a boolean.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"'{field_name}' must be finite.")
    return value


def _to_strict_float(value: Any, field_name: str) -> float:
    _reject_bool_or_nonfinite(value, field_name)
    if value is None or isinstance(value, (list, dict, set, tuple)):
        raise ValueError(f"'{field_name}' must be a finite number.")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{field_name}' must be a number, got {value!r}.") from exc
    if not math.isfinite(out):
        raise ValueError(f"'{field_name}' must be finite.")
    return out


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class GrinderConfig(StrictModel):
    enabled: bool = True
    size: int | None = Field(
        default=55,
        ge=0,
        le=spec.GRIND_MAX,
        description="Wire grind size 1..80 when enabled (null or 0 when disabled)",
    )
    rpm: int | None = Field(
        default=90,
        ge=0,
        le=spec.RPM_MAX,
        description="Grinder speed 60..120 in steps of 10 when enabled",
    )

    @field_validator("size", "rpm", mode="before")
    @classmethod
    def _no_bool(cls, v: Any, info: Any) -> Any:
        if v is None:
            return None
        _reject_bool_or_nonfinite(v, info.field_name)
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError(f"'{info.field_name}' must be an integer, got {v}.")
            return int(v)
        if not isinstance(v, int):
            raise ValueError(f"'{info.field_name}' must be an integer.")
        return v

    @model_validator(mode="after")
    def _check_enabled_consistency(self) -> GrinderConfig:
        if self.enabled:
            if self.size is None:
                raise ValueError("grinder.size is required when grinder.enabled is true.")
            if not (spec.GRIND_MIN <= self.size <= spec.GRIND_MAX):
                raise ValueError(
                    f"grinder.size={self.size} out of range [{spec.GRIND_MIN}, {spec.GRIND_MAX}]."
                )
            if self.rpm is None:
                raise ValueError("grinder.rpm is required when grinder.enabled is true.")
            if not (spec.RPM_MIN <= self.rpm <= spec.RPM_MAX) or (
                (self.rpm - spec.RPM_MIN) % spec.RPM_STEP != 0
            ):
                raise ValueError(f"grinder.rpm={self.rpm} must be 60..120 in steps of 10.")
        else:
            if self.size not in (None, 0):
                raise ValueError("grinder.size must be null or 0 when grinder.enabled is false.")
            if self.rpm not in (None, 0):
                raise ValueError("grinder.rpm must be null or 0 when grinder.enabled is false.")
        return self


class PourStep(StrictModel):
    volume_ml: int = Field(
        ...,
        ge=spec.POUR_VOLUME_MIN_ML,
        le=spec.POUR_VOLUME_MAX_ML,
        description="Logical pour volume in mL (1..240)",
    )
    temperature: int | Literal["RT", "BP"] = Field(
        ..., description="Discrete wire temp: 'RT', integer 40..95 °C, or 'BP'"
    )
    flow_ml_s: float = Field(
        default=3.0,
        ge=spec.FLOW_MIN_ML_S,
        le=spec.FLOW_MAX_ML_S,
        description="Flow rate 3.0..3.5 mL/s (step 0.1)",
    )
    pattern: PatternName = Field(default="spiral")
    pause_s: int = Field(
        default=0,
        ge=spec.PAUSE_MIN_S,
        le=spec.PAUSE_MAX_S,
        description="Post-pour dwell/pause in seconds (0..59)",
    )
    agitate_before: bool = False
    agitate_after: bool = False
    label: str | None = None

    @field_validator("volume_ml", "pause_s", mode="before")
    @classmethod
    def _strict_int(cls, v: Any, info: Any) -> int:
        _reject_bool_or_nonfinite(v, info.field_name)
        if isinstance(v, float) and not v.is_integer():
            raise ValueError(f"'{info.field_name}' must be an integer, got {v}.")
        if not isinstance(v, (int, float)):
            raise ValueError(f"'{info.field_name}' must be an integer.")
        return int(v)

    @field_validator("flow_ml_s", mode="before")
    @classmethod
    def _strict_flow(cls, v: Any) -> float:
        val = round(_to_strict_float(v, "flow_ml_s"), 2)
        if val < spec.FLOW_MIN_ML_S or val > spec.FLOW_MAX_ML_S:
            raise ValueError(
                f"flow_ml_s={val} out of xBloom Studio range [{spec.FLOW_MIN_ML_S}, {spec.FLOW_MAX_ML_S}]."
            )
        tenths = round(val * 10)
        if abs(val * 10 - tenths) > 1e-6:
            raise ValueError(f"flow_ml_s={val} must use 0.1 mL/s steps (e.g. 3.0..3.5).")
        return round(tenths / 10.0, 1)

    @field_validator("temperature", mode="before")
    @classmethod
    def _strict_temp(cls, v: Any) -> int | Literal["RT", "BP"]:
        _reject_bool_or_nonfinite(v, "temperature")
        if isinstance(v, str):
            upper = v.strip().upper()
            if upper in ("RT", "BP"):
                return upper  # type: ignore[return-value]
            raise ValueError(
                f"Invalid temperature string {v!r}. Use 'RT', 'BP', or integer 40..95."
            )
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError(f"Temperature must be an integer °C, got {v}.")
            v = int(v)
        if isinstance(v, int):
            if v == spec.TEMP_RT_WIRE:
                return "RT"
            if v == spec.TEMP_BP_WIRE:
                return "BP"
            if spec.TEMP_MIN_C <= v <= spec.TEMP_MAX_C:
                return v
            raise ValueError(
                f"Temperature {v} is invalid on xBloom Studio (allowed: 'RT'/20, 40..95, 'BP'/98; 96 and 97 are rejected)."
            )
        raise ValueError(f"Invalid temperature {v!r}.")

    @property
    def wire_temperature(self) -> int:
        return spec.temperature_to_wire(self.temperature)


class RecipeLocaleText(StrictModel):
    name: str | None = Field(default=None, description="Localized recipe display name")
    method_name: str | None = Field(
        default=None,
        max_length=32,
        description="Localized short brew method name for result cards",
    )
    notes: str | None = Field(default=None, description="Localized usage or brewing notes")
    target_profile: str | None = Field(
        default=None, description="Localized flavor/body target profile"
    )
    rationale: str | None = Field(default=None, description="Localized extraction rationale")


class RecipeSuitability(StrictModel):
    """Optional structured matching metadata for two-stage recipe recommendation."""

    roast_levels: list[RoastLevel] = Field(default_factory=list)
    processes: list[str] = Field(default_factory=list)
    brew_style: BrewStyle | None = None
    origins: list[str] = Field(default_factory=list)
    varietals: list[str] = Field(default_factory=list)
    rest_days_min: int | None = Field(default=None, ge=0, le=180)
    rest_days_max: int | None = Field(default=None, ge=0, le=365)
    flavor_targets: list[str] = Field(default_factory=list)


class RecipeProvenance(StrictModel):
    source: Literal["agent", "human", "archetype", "curated", "community", "refinement"] = "agent"
    archetype: str | None = None
    community_id: str | None = None
    author: str | None = None
    method: str | None = None
    reference_url: str | None = None
    verified_on_hardware: bool = False
    firmware_version: str | None = None
    rationale: str | None = None
    target_profile: str | None = None


class Recipe(StrictModel):
    schema_version: Literal[1] = 1
    id: str = Field(..., min_length=1, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    name: str = Field(..., min_length=1)
    method_name: str | None = Field(
        default=None,
        max_length=32,
        description="Optional short brew method name for result cards (e.g. '四段阶梯降温')",
    )
    parent_id: str | None = Field(default=None, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    bean_id: str | None = Field(default=None, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    device: Literal["xbloom-studio"] = "xbloom-studio"
    dripper: DripperName = "omni"
    dose_g: int = Field(
        ...,
        ge=1,
        le=25,
        description="Integer coffee dose in grams (matches 8102 wire frame)",
    )
    ratio: float = Field(
        ...,
        ge=spec.RATIO_MIN,
        le=spec.RATIO_MAX,
        description="Brew ratio denominator in 0.1 steps (e.g. 16.0 for 1:16)",
    )
    bypass_ml: int = Field(
        default=0, ge=0, le=0, description="Bypass water in mL (must be 0 in v0.2)"
    )
    ice_g: int | None = Field(
        default=None,
        ge=0,
        le=300,
        description="Optional server ice weight in grams for flash-iced pour-over recipes",
    )
    grinder: GrinderConfig = Field(default_factory=GrinderConfig)
    pours: list[PourStep] = Field(
        ..., min_length=spec.POUR_COUNT_MIN, max_length=spec.POUR_COUNT_MAX
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Searchable metadata tags (process, roast, dripper, style, origin)",
    )
    suitability: RecipeSuitability | None = Field(
        default=None,
        description="Optional structured applicability metadata for recipe recommendation",
    )
    provenance: RecipeProvenance | None = None
    notes: str | None = None
    i18n: dict[str, RecipeLocaleText] = Field(
        default_factory=dict,
        description="Optional localized text overrides keyed by language code (e.g. 'en')",
    )

    @field_validator("id", mode="before")
    @classmethod
    def _validate_id(cls, v: Any) -> str:
        return _validate_safe_identifier(v, "id")

    @field_validator("parent_id", "bean_id", mode="before")
    @classmethod
    def _validate_optional_ids(cls, v: Any, info: Any) -> str | None:
        if v is None:
            return None
        return _validate_safe_identifier(v, info.field_name)

    @field_validator("dose_g", "bypass_ml", mode="before")
    @classmethod
    def _strict_int_fields(cls, v: Any, info: Any) -> int:
        _reject_bool_or_nonfinite(v, info.field_name)
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError(
                    f"'{info.field_name}' must be an integer (wire 8102 uses integer grams), got {v}."
                )
            v = int(v)
        if not isinstance(v, int):
            raise ValueError(f"'{info.field_name}' must be an integer.")
        return v

    @field_validator("ice_g", mode="before")
    @classmethod
    def _strict_optional_int(cls, v: Any) -> int | None:
        if v is None:
            return None
        _reject_bool_or_nonfinite(v, "ice_g")
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError(f"'ice_g' must be an integer, got {v}.")
            return int(v)
        if not isinstance(v, int):
            raise ValueError("'ice_g' must be an integer.")
        return v

    @field_validator("ratio", mode="before")
    @classmethod
    def _strict_ratio(cls, v: Any) -> float:
        val = _to_strict_float(v, "ratio")
        if not (spec.RATIO_MIN <= val <= spec.RATIO_MAX):
            raise ValueError(f"ratio={val} out of range [{spec.RATIO_MIN}, {spec.RATIO_MAX}].")
        tenths = round(val * 10)
        if abs(val * 10 - tenths) > 1e-6:
            raise ValueError(
                f"ratio={val} must use 0.1 increments to match firmware ratio_byte (e.g. 16.0 or 16.5)."
            )
        return round(tenths / 10.0, 1)

    @property
    def total_pour_water_ml(self) -> int:
        return sum(p.volume_ml for p in self.pours)

    @property
    def planned_water_ml(self) -> int:
        return self.total_pour_water_ml + self.bypass_ml

    @property
    def nominal_total_liquid_ml(self) -> int:
        """Total brew water plus server ice (nominal input before bed water retention)."""
        return self.planned_water_ml + (self.ice_g or 0)

    @property
    def estimated_pour_time_s(self) -> int:
        """Estimated pour + pause + drawdown duration excluding burr adjust & grinding."""
        pour_time = sum(p.volume_ml / p.flow_ml_s for p in self.pours)
        pause_time = sum(p.pause_s for p in self.pours[:-1])
        return round(pour_time + pause_time + 22)

    @property
    def estimated_brew_time_s(self) -> int:
        """Estimated total wall time from start (8002) to enjoy (40512), including RPM-scaled grinding."""
        if not self.grinder.enabled:
            return self.estimated_pour_time_s
        rpm = self.grinder.rpm or 100
        # Calibrated across real xBloom Studio runs (60–120 RPM): grind + 3.5s arm transition + pre-grind settle
        grind_time = round((self.dose_g / 15.0) * (2050.0 / rpm) + 6.5)
        return grind_time + self.estimated_pour_time_s

    def localized_name(self, lang: str = "zh") -> str:
        loc = self.i18n.get(lang)
        if loc and loc.name:
            return loc.name
        return self.name

    def localized_method_name(self, lang: str = "zh") -> str | None:
        loc = self.i18n.get(lang)
        if loc and loc.method_name:
            return loc.method_name
        if self.method_name and (lang == "zh" or self.method_name.isascii()):
            return self.method_name
        return None

    def localized_notes(self, lang: str = "zh") -> str | None:
        loc = self.i18n.get(lang)
        if loc and loc.notes:
            return loc.notes
        return self.notes

    def localized_target_profile(self, lang: str = "zh") -> str | None:
        loc = self.i18n.get(lang)
        if loc and loc.target_profile:
            return loc.target_profile
        return self.provenance.target_profile if self.provenance else None

    def localized_rationale(self, lang: str = "zh") -> str | None:
        loc = self.i18n.get(lang)
        if loc and loc.rationale:
            return loc.rationale
        return self.provenance.rationale if self.provenance else None


# ---------------------------------------------------------------------------
# Validation & Compilation Models
# ---------------------------------------------------------------------------
class ValidationIssue(StrictModel):
    severity: Literal["error", "warning"]
    layer: Literal["L1_SCHEMA", "L2_RECIPE", "L3_HARDWARE", "L4_WIRE", "L5_RUNTIME"]
    code: str
    message: str
    path: str | None = None
    hint: str | None = None
    expected: Any = None
    actual: Any = None


class ValidationReport(StrictModel):
    ok: bool
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)
    commit_gate_passed: bool | None = None
    ratio_byte: int | None = None
    wire_total_ml: int | None = None
    expected_gate_ml: int | None = None


class FrameSpec(StrictModel):
    index: int
    opcode: int
    name: str
    frame_type: int
    length: int
    hex: str
    summary: str


class CompiledRecipe(StrictModel):
    recipe_id: str
    recipe_hash: str
    codec_version: str = "xbloom-py==0.8.0"
    dose_wire_g: int
    grinder_enabled: bool
    grind_wire_byte: int
    rpm_wire_byte: int
    ratio_byte: int
    wire_total_ml: int
    expected_gate_ml: int
    commit_gate_passed: bool
    recipe_cmd: int
    recipe_blob_hex: str
    wire_pours: list[dict[str, Any]]
    validation: ValidationReport


class CommandPlan(StrictModel):
    operation: Literal["load", "preset_sync", "brew_start"]
    plan_hash: str
    recipe_ids: list[str]
    frames: list[FrameSpec]
    contains_start_opcode: bool
    risk_level: Literal["low", "medium"] = "low"
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Preset 3-Slot Manifest (A / B / C)
# ---------------------------------------------------------------------------
class SlotEntry(StrictModel):
    recipe_path: str
    scale: bool = True


class SlotManifest(StrictModel):
    schema_version: Literal[1] = 1
    slots: dict[SlotName, SlotEntry]

    @model_validator(mode="after")
    def _require_all_three_slots(self) -> SlotManifest:
        missing = [s for s in spec.SLOT_NAMES if s not in self.slots]
        if missing:
            raise ValueError(
                f"Preset manifest must specify all three slots A, B, and C to avoid xBloom Studio 'RETRY' state. Missing: {missing}"
            )
        return self


# ---------------------------------------------------------------------------
# Bean, Brew Journal, Tasting & Refinement Models
# ---------------------------------------------------------------------------
class Bean(StrictModel):
    schema_version: Literal[1] = 1
    id: str = Field(..., min_length=1, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    name: str
    roaster: str | None = None
    origin: str | None = None
    region: str | None = None
    producer: str | None = None
    varietal: str | None = None
    process: str | None = None
    altitude_m: str | None = None
    roast_level: RoastLevel = "unknown"
    roast_date: date | None = None
    tasting_notes: list[str] = Field(default_factory=list)
    confidence: dict[str, Literal["high", "medium", "low"]] = Field(default_factory=dict)
    notes: str | None = None
    created_at: datetime | None = None

    @field_validator("id", mode="before")
    @classmethod
    def _validate_id(cls, v: Any) -> str:
        return _validate_safe_identifier(v, "id")

    def days_off_roast(self, on_date: date | None = None) -> int | None:
        if self.roast_date is None:
            return None
        ref = on_date or date.today()
        return (ref - self.roast_date).days


class TastingBalance(StrictModel):
    acidity: int = Field(default=0, ge=-2, le=2)
    sweetness: int = Field(default=0, ge=-2, le=2)
    bitterness: int = Field(default=0, ge=-2, le=2)
    body: int = Field(default=0, ge=-2, le=2)


class TastingFeedback(StrictModel):
    overall: int | None = Field(default=None, ge=1, le=5)
    balance: TastingBalance = Field(default_factory=TastingBalance)
    defects: list[
        Literal[
            "sour",
            "under_extracted",
            "bitter",
            "astringent",
            "hollow",
            "muddy",
            "watery",
            "too_strong",
            "channeling",
        ]
    ] = Field(default_factory=list)
    raw_feedback: str
    recorded_at: datetime | None = None


class BrewStageSummary(StrictModel):
    label: str
    start_s: float
    end_s: float
    target_ml: int
    cumulative_ml: int
    pause_s: int = 0
    temperature: int | Literal["RT", "BP"] | None = None
    pattern: PatternName = "center"
    flow_ml_s: float = 3.0


class BrewSummary(StrictModel):
    """Semantic brew summary consumed by Brew Result Cards and future App UIs (no serial/raw opcodes)."""

    status: Literal["armed", "brewing", "paused", "completed", "aborted", "unknown", "failed"]
    start_mode: Literal["manual", "remote"] = "manual"
    simulated: bool = False
    hot_water_only: bool = False
    bean_name: str | None = None
    bean_meta: str | None = None
    bean_meta_items: list[str] = Field(default_factory=list)
    process: str | None = None
    roast_level: RoastLevel = "unknown"
    tasting_notes: list[str] = Field(default_factory=list)
    method_name: str | None = None
    ratio: float | None = None
    ice_g: int | None = None
    dose_g: int
    planned_water_ml: int
    actual_water_ml: float | None = None
    grind_size: int = 0
    estimated_duration_s: int | None = None
    estimated_total_s: int | None = None
    actual_duration_s: float | None = None
    watch_end_reason: str | None = None
    curve_points: list[tuple[float, float]] = Field(default_factory=list)
    planned_curve_points: list[tuple[float, float]] = Field(default_factory=list)
    curve_complete: bool = False
    recorded_stage_count: int | None = None
    stages: list[BrewStageSummary] = Field(default_factory=list)
    card_copy: str | None = None
    card_svg_path: str | None = None
    card_png_path: str | None = None
    updated_at: datetime | None = None


class BrewExecution(StrictModel):
    transport: Literal["sim", "ble", "replay"]
    simulated: bool
    status: Literal["armed", "brewing", "paused", "completed", "aborted", "unknown", "failed"]
    firmware_version: str | None = None
    device_serial: str | None = None
    acknowledged_opcodes: list[int] = Field(default_factory=list)
    readback_grind: int | None = None
    readback_status: Literal[
        "verified", "deferred", "inconclusive", "mismatch", "unavailable", "not_applicable"
    ] = "verified"
    planned_water_ml: int | None = None
    reported_water_ml: float | None = None
    raw_scale_g: float | None = None
    external_scale_g: float | None = None
    total_time_s: int | None = None
    start_command_sent: bool = False
    start_mode: Literal["manual", "remote"] = "manual"
    watch_end_reason: str | None = None
    user_confirmed_finished: bool = False
    worker_pid: int | None = None
    error_message: str | None = None
    initial_mode: str | None = None
    final_mode: str | None = None
    final_ui_state: int | None = None
    water_enough_at_end: bool | None = None
    post_brew_mode_note: str | None = None


class BrewDecisionRecord(StrictModel):
    """Structured provenance for an LLM/barista brew decision."""

    base: str | None = None
    root: str | None = None
    root_grind_size: int | None = None
    intent: Literal["new", "repeat", "adjust", "explore"] = "new"
    why: str | None = None
    confirm_outliers: list[str] = Field(default_factory=list)
    diff: str | None = None
    physical_hash: str | None = None


class BrewRecord(StrictModel):
    schema_version: Literal[1, 2] = 2
    id: str = Field(..., min_length=1, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    created_at: datetime
    bean_id: str | None = Field(default=None, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    days_off_roast: int | None = None
    recipe_id: str = Field(..., min_length=1, max_length=128, pattern=SAFE_ID_PATTERN.pattern)
    recipe_hash: str
    recipe_snapshot: dict[str, Any]
    compiled_summary: dict[str, Any]
    execution: BrewExecution
    decision: BrewDecisionRecord | None = None
    card_copy: str | None = None
    summary: BrewSummary | None = None
    tasting: TastingFeedback | None = None

    @field_validator("id", "recipe_id", mode="before")
    @classmethod
    def _validate_ids(cls, v: Any, info: Any) -> str:
        return _validate_safe_identifier(v, info.field_name)

    @field_validator("bean_id", mode="before")
    @classmethod
    def _validate_bean_id(cls, v: Any) -> str | None:
        if v is None:
            return None
        return _validate_safe_identifier(v, "bean_id")


class RefinementChange(StrictModel):
    parameter: str
    current: Any
    proposed: Any
    delta_desc: str
    reason: str


class RefinementSuggestion(StrictModel):
    brew_id: str
    base_recipe_id: str
    diagnosis: str
    confidence: Literal["high", "medium", "low"]
    primary_change: RefinementChange
    alternative_changes: list[RefinementChange] = Field(default_factory=list)
    keep_unchanged: list[str] = Field(default_factory=list)
    caution: str | None = None
