"""Optional read-only search, detail lookup, and safe YAML conversion for xBloom's public community recipe hub.

Uses ``xbloom.community.XBloomCommunityClient`` against ``collective-api.xbloom.com``
without requiring any user login. Network failures never block local validation or BLE brewing.
"""

from __future__ import annotations

import re
from typing import Any

from ..config import WaterSource
from ..domain import spec
from ..domain.errors import ErrorCode, ExitCode, XBarError
from ..domain.models import Recipe
from ..validation.validator import normalize_recipe, validate_recipe_dict

_CUP_TYPE_TO_DRIPPER: dict[int, str] = {
    1: "xpod",
    2: "omni",
    3: "other",
    4: "tea",
}


def _slugify(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] if slug else fallback


def _try_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _check_machine_compatibility(detail: dict[str, Any], cid: str) -> None:
    """Reject recipes explicitly marked for non-Studio hardware (e.g., Original xBloom only)."""
    machine_fields: list[str] = []
    for key in ("machine", "machine_type", "machines"):
        raw = detail.get(key)
        if isinstance(raw, str) and raw.strip():
            machine_fields.append(raw.strip().lower())
        elif isinstance(raw, list):
            for item in raw:
                if str(item).strip():
                    machine_fields.append(str(item).strip().lower())
    if not machine_fields:
        return
    if any(("studio" in token or "j15" in token) for token in machine_fields):
        return
    raise XBarError(
        ErrorCode.E_HARDWARE_RANGE,
        f"Community recipe #{cid} targets unsupported machine(s): {machine_fields}; only xBloom Studio (J15) is supported.",
        exit_code=ExitCode.VALIDATION_ERROR,
        hint="Search with `xbar community search` (filtered to xBloom Studio) and pick a Studio-compatible recipe.",
    )


def _convert_rpm(raw_rpm: Any, notes: list[str]) -> int:
    val_f = _try_float(raw_rpm)
    if val_f is None or val_f <= 0:
        notes.append(f"grinder.rpm omitted or non-positive ({raw_rpm!r}) -> defaulted to 90 RPM")
        return 90
    raw_int = round(val_f)
    clamped = max(spec.RPM_MIN, min(spec.RPM_MAX, raw_int))
    snapped = round(clamped / spec.RPM_STEP) * spec.RPM_STEP
    if snapped != raw_int:
        notes.append(f"grinder.rpm snapped to wire step: {raw_rpm} -> {snapped}")
    return snapped


def _convert_temperature(
    raw_temp: Any,
    *,
    pour_idx: int,
    cid: str,
    auto_normalize: bool,
    notes: list[str],
) -> int | str:
    if isinstance(raw_temp, str):
        token = raw_temp.strip().upper()
        if token in ("RT", "BP"):
            return token

    val_f = _try_float(raw_temp)
    if val_f is None or val_f <= 0:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Community recipe #{cid} pours[{pour_idx}] has missing or non-positive temperature_c ({raw_temp!r}).",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Inspect the raw detail payload with `xbar community show <id> --json`.",
        )

    val = round(val_f)
    if val == spec.TEMP_RT_WIRE:
        return "RT"
    if val == spec.TEMP_BP_WIRE:
        return "BP"
    if spec.TEMP_MIN_C <= val <= spec.TEMP_MAX_C:
        if abs(val_f - val) > 1e-6:
            notes.append(f"pours[{pour_idx}].temperature rounded: {raw_temp} -> {val}")
        return val

    if not auto_normalize:
        raise XBarError(
            ErrorCode.E_TEMP_DOMAIN,
            f"Community recipe #{cid} pours[{pour_idx}] temperature {raw_temp!r} is outside xBloom Studio's wire domain (RT/20 | 40..95 | BP/98).",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Re-run with --normalize to snap near-boundary temperatures into the legal wire domain.",
        )

    if val <= 25:
        notes.append(f"pours[{pour_idx}].temperature snapped to RT: {raw_temp} -> RT")
        return "RT"
    if val >= 98:
        notes.append(f"pours[{pour_idx}].temperature snapped to BP: {raw_temp} -> BP")
        return "BP"
    if val in (96, 97):
        notes.append(
            f"pours[{pour_idx}].temperature snapped out of forbidden 96/97 gap: {raw_temp} -> 95"
        )
        return 95
    clamped = max(spec.TEMP_MIN_C, min(spec.TEMP_MAX_C, val))
    notes.append(f"pours[{pour_idx}].temperature clamped to legal domain: {raw_temp} -> {clamped}")
    return clamped


def convert_community_detail_to_recipe(
    detail: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
    auto_normalize: bool = True,
) -> tuple[Recipe, list[str]]:
    """Convert a community hub recipe detail dict into a validated ``xbar`` ``Recipe``.

    Maps cloud API pour pattern IDs (1=center, 2=spiral, 3=circular) explicitly via
    ``spec.PATTERN_API_TO_NAME``, refuses silently fabricating missing volumes/temperatures
    or truncating >9 pours, and logs every normalization/defaulting step transparently.
    """
    notes: list[str] = []
    cid = str(detail.get("id") or "unknown")
    name = str(detail.get("name") or f"xBloom Hub #{cid}").strip()
    _check_machine_compatibility(detail, cid)

    raw_cup = detail.get("cup_type")
    if raw_cup is None:
        dripper = "omni"
        notes.append("dripper omitted in hub response -> defaulted to omni")
    else:
        try:
            cup_int = int(raw_cup)
        except (TypeError, ValueError) as exc:
            raise XBarError(
                ErrorCode.E_HARDWARE_RANGE,
                f"Community recipe #{cid} has invalid cup_type ({raw_cup!r}).",
                exit_code=ExitCode.VALIDATION_ERROR,
            ) from exc
        if cup_int not in _CUP_TYPE_TO_DRIPPER:
            raise XBarError(
                ErrorCode.E_HARDWARE_RANGE,
                f"Community recipe #{cid} uses unknown cup_type={cup_int}.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        dripper = _CUP_TYPE_TO_DRIPPER[cup_int]

    if dripper == "tea":
        raise XBarError(
            ErrorCode.E_HARDWARE_RANGE,
            f"Community recipe #{cid} is a tea recipe (cup_type=4) which uses tea ratios outside current coffee bounds.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Select a coffee recipe (xPod, Omni, or Other dripper).",
        )

    raw_dose_f = _try_float(detail.get("dose_g"))
    if raw_dose_f is None or raw_dose_f <= 0:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Community recipe #{cid} has missing or non-positive dose_g ({detail.get('dose_g')!r}).",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    dose_g = round(raw_dose_f)
    if abs(raw_dose_f - dose_g) > 1e-6:
        notes.append(f"dose_g rounded to integer wire unit: {raw_dose_f} -> {dose_g}")
    dripper_spec = spec.DRIPPERS[dripper]
    if not (dripper_spec.dose_min_g <= dose_g <= dripper_spec.dose_max_g):
        if not auto_normalize:
            raise XBarError(
                ErrorCode.E_HARDWARE_RANGE,
                f"Community recipe #{cid} dose_g={dose_g} is outside {dripper} bounds [{dripper_spec.dose_min_g}..{dripper_spec.dose_max_g}].",
                exit_code=ExitCode.VALIDATION_ERROR,
                hint="Re-run with --normalize or adjust dose_g manually.",
            )
        clamped_dose = max(dripper_spec.dose_min_g, min(dripper_spec.dose_max_g, dose_g))
        notes.append(f"dose_g clamped for {dripper}: {dose_g} -> {clamped_dose}")
        dose_g = clamped_dose

    raw_pours = detail.get("pours")
    if not isinstance(raw_pours, list) or not raw_pours:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Community recipe #{cid} has no pours in detail response.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    if len(raw_pours) > spec.POUR_COUNT_MAX:
        raise XBarError(
            ErrorCode.E_HARDWARE_RANGE,
            f"Community recipe #{cid} has {len(raw_pours)} pours, exceeding xBloom Studio's limit of {spec.POUR_COUNT_MAX}.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="xBloom Studio wire frames support at most 9 pours; choose another recipe or manually combine pours.",
        )

    pours: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_pours):
        if not isinstance(p, dict):
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Community recipe #{cid} pours[{idx}] is not a mapping.",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        raw_vol_f = _try_float(p.get("volume_ml"))
        if raw_vol_f is None or raw_vol_f <= 0:
            raise XBarError(
                ErrorCode.E_SCHEMA,
                f"Community recipe #{cid} pours[{idx}] has missing or non-positive volume_ml ({p.get('volume_ml')!r}).",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        vol = round(raw_vol_f)
        if abs(raw_vol_f - vol) > 1e-6:
            notes.append(f"pours[{idx}].volume_ml rounded: {raw_vol_f} -> {vol}")
        if vol > spec.POUR_VOLUME_MAX_ML:
            if not auto_normalize:
                raise XBarError(
                    ErrorCode.E_HARDWARE_RANGE,
                    f"Community recipe #{cid} pours[{idx}].volume_ml={vol} exceeds max {spec.POUR_VOLUME_MAX_ML} mL.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            notes.append(f"pours[{idx}].volume_ml clamped: {vol} -> {spec.POUR_VOLUME_MAX_ML}")
            vol = spec.POUR_VOLUME_MAX_ML

        temp = _convert_temperature(
            p.get("temperature_c"),
            pour_idx=idx,
            cid=cid,
            auto_normalize=auto_normalize,
            notes=notes,
        )

        raw_pat = p.get("pattern")
        if raw_pat is None:
            pattern = "spiral"
            notes.append(f"pours[{idx}].pattern omitted -> defaulted to spiral")
        else:
            try:
                api_pat = int(raw_pat)
            except (TypeError, ValueError):
                api_pat = -1
            if api_pat in spec.PATTERN_API_TO_NAME:
                pattern = spec.PATTERN_API_TO_NAME[api_pat]
            else:
                pattern = "spiral"
                notes.append(
                    f"pours[{idx}].pattern unknown api code {raw_pat!r} -> defaulted to spiral"
                )

        raw_pause_f = _try_float(p.get("pause_s"))
        raw_pause = round(raw_pause_f) if raw_pause_f is not None else 0
        pause_s = max(spec.PAUSE_MIN_S, min(spec.PAUSE_MAX_S, raw_pause))
        if pause_s != raw_pause:
            notes.append(f"pours[{idx}].pause_s clamped: {raw_pause} -> {pause_s}")

        pours.append(
            {
                "label": str(p.get("name") or f"pour-{idx + 1}"),
                "volume_ml": vol,
                "temperature": temp,
                "flow_ml_s": 3.0,  # Hub API omits flow rate; use safe 3.0 mL/s baseline
                "pattern": pattern,
                "pause_s": pause_s,
                "agitate_before": False,
                "agitate_after": False,
            }
        )
    notes.append(
        "pours[*].flow_ml_s defaulted to 3.0 mL/s and agitation disabled (omitted by Hub API)"
    )

    raw_ratio_f = _try_float(detail.get("water_ratio"))
    pour_sum = sum(p["volume_ml"] for p in pours)
    if raw_ratio_f is None or raw_ratio_f <= 0:
        ratio = round(pour_sum / dose_g, 1)
        notes.append(f"ratio derived from pour_sum/dose_g: {pour_sum}/{dose_g} -> 1:{ratio}")
    else:
        ratio = round(raw_ratio_f, 1)
        if abs(raw_ratio_f - ratio) > 1e-6:
            notes.append(f"ratio rounded to 0.1 step: {raw_ratio_f} -> {ratio}")
    if not (spec.RATIO_MIN <= ratio <= spec.RATIO_MAX):
        if not auto_normalize:
            raise XBarError(
                ErrorCode.E_HARDWARE_RANGE,
                f"Community recipe #{cid} ratio 1:{ratio} is outside bounds [{spec.RATIO_MIN}..{spec.RATIO_MAX}].",
                exit_code=ExitCode.VALIDATION_ERROR,
            )
        clamped_ratio = max(spec.RATIO_MIN, min(spec.RATIO_MAX, ratio))
        notes.append(f"ratio clamped to legal bounds: 1:{ratio} -> 1:{clamped_ratio}")
        ratio = clamped_ratio

    raw_grind_f = _try_float(detail.get("grinder_size"))
    grind_val = round(raw_grind_f) if raw_grind_f is not None else 0
    if grind_val <= 0:
        grinder: dict[str, Any] = {"enabled": False, "size": None, "rpm": None}
        notes.append(
            f"grinder disabled (grinder_size={detail.get('grinder_size')!r} in hub response)"
        )
    else:
        clamped_grind = max(spec.GRIND_MIN, min(spec.GRIND_MAX, grind_val))
        if clamped_grind != grind_val:
            notes.append(f"grinder.size clamped: {grind_val} -> {clamped_grind}")
        grinder = {
            "enabled": True,
            "size": clamped_grind,
            "rpm": _convert_rpm(detail.get("rpm"), notes),
        }

    tags: list[str] = ["community-hub", dripper]
    if detail.get("official"):
        tags.append("official")
    for bucket in (detail.get("origin"), detail.get("process"), detail.get("varietal")):
        if isinstance(bucket, list):
            for item in bucket[:3]:
                cleaned = _slugify(str(item), "")
                if cleaned and cleaned not in tags:
                    tags.append(cleaned)
    if detail.get("roast"):
        roast_tag = _slugify(str(detail["roast"]), "")
        if roast_tag and roast_tag not in tags:
            tags.append(roast_tag)

    raw_recipe: dict[str, Any] = {
        "schema_version": 1,
        "id": f"hub-{_slugify(cid, 'id')}-{_slugify(name, 'recipe')}",
        "name": name,
        "device": "xbloom-studio",
        "dripper": dripper,
        "dose_g": dose_g,
        "ratio": ratio,
        "bypass_ml": 0,
        "grinder": grinder,
        "pours": pours,
        "tags": tags,
        "provenance": {
            "source": "community",
            "community_id": cid,
            "author": str(
                detail.get("author")
                or ("xBloom Official" if detail.get("official") else "Community")
            ),
            "reference_url": str(detail.get("share_url") or "") or None,
            "verified_on_hardware": False,
            "target_profile": ", ".join(detail.get("flavor") or []) or None,
            "rationale": str(detail.get("description") or "").strip()[:300] or None,
        },
        "notes": (
            "由 xBloom 公开配方库导入（Hub 接口不含流速与震动参数，已默认设为 3.0 mL/s 且关闭震动）。"
        ),
    }

    recipe, report = validate_recipe_dict(raw_recipe, water_source=water_source)
    if recipe is None:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Converted community recipe #{cid} failed schema validation: {report.errors[0].message}",
            exit_code=ExitCode.VALIDATION_ERROR,
        )
    if not report.ok:
        if auto_normalize:
            recipe, adj = normalize_recipe(recipe, water_source=water_source)
            notes.extend(adj)
        else:
            first_err = report.errors[0]
            raise XBarError(
                first_err.code,
                f"Community recipe #{cid} failed validation: {first_err.message}",
                exit_code=ExitCode.VALIDATION_ERROR,
                hint="Re-run with --normalize to align pour volumes onto the float32 commit gate.",
            )
    return recipe, notes


def _classify_community_exception(exc: Exception, context: str) -> XBarError:
    status = getattr(exc, "status", None)
    if status == 404:
        return XBarError(
            ErrorCode.E_NOT_FOUND,
            f"{context}: resource not found (HTTP 404).",
            exit_code=ExitCode.VALIDATION_ERROR,
            retryable=False,
        )
    if isinstance(status, int) and 400 <= status < 500:
        return XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            f"{context}: rejected by hub API (HTTP {status}): {exc}",
            exit_code=ExitCode.VALIDATION_ERROR,
            retryable=False,
        )
    if isinstance(exc, (KeyError, ValueError, TypeError)):
        return XBarError(
            ErrorCode.E_SCHEMA,
            f"{context}: unexpected payload from hub API: {exc}",
            exit_code=ExitCode.VALIDATION_ERROR,
            retryable=False,
        )
    return XBarError(
        ErrorCode.E_COMMUNITY_UNAVAILABLE,
        f"{context}: {exc}",
        exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
        hint="Use local curated recipes (`xbar kb recipes`) when offline.",
        retryable=True,
    )


async def search_community_recipes(
    query: str = "",
    *,
    lang: str = "zh",
    source: str | None = None,  # "official" | "community"
    kind: str = "coffee",  # "coffee" | "tea"
    sort: str = "likes",  # "likes" | "downloads" | "date"
    origins: list[str] | None = None,
    processes: list[str] | None = None,
    roasts: list[str] | None = None,
    cup_types: list[str] | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    try:
        import aiohttp  # type: ignore[import-not-found]
        from xbloom.community import XBloomCommunityClient
    except ImportError as exc:
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            "Community hub search requires the optional 'community' dependency (`aiohttp`).",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            hint="Install via `pip install -e '.[community]'`.",
        ) from exc

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as http:
            client = XBloomCommunityClient(http, language=lang)
            kwargs: dict[str, Any] = {
                "keyword": query or None,
                "machine": "Studio",
                "kind": kind if kind in ("coffee", "tea") else "coffee",
                "sort": sort if sort in ("likes", "downloads", "date") else "likes",
                "page_size": max(1, min(limit, 30)),
            }
            if source in ("official", "community"):
                kwargs["source"] = source
            if origins:
                kwargs["origins"] = origins
            if processes:
                kwargs["processes"] = processes
            if roasts:
                kwargs["roasts"] = roasts
            if cup_types:
                kwargs["cup_types"] = cup_types

            page = await client.search(**kwargs)
            recipes = page.get("recipes", []) if isinstance(page, dict) else []
            results: list[dict[str, Any]] = []
            for item in recipes[:limit]:
                cup_int = int(item.get("cup_type") or 0)
                results.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name", ""),
                        "author": item.get("author"),
                        "official": bool(item.get("official")),
                        "dripper": _CUP_TYPE_TO_DRIPPER.get(cup_int, str(cup_int)),
                        "origin": item.get("origin") or [],
                        "varietal": item.get("varietal") or [],
                        "process": item.get("process") or [],
                        "roast": item.get("roast"),
                        "flavor": item.get("flavor") or [],
                        "dose_g": item.get("dose_g"),
                        "ratio": item.get("water_ratio"),
                        "grind_size": item.get("grinder_size"),
                        "rpm": item.get("rpm"),
                        "pour_count": item.get("pour_count"),
                        "likes": item.get("likes"),
                        "share_url": item.get("share_url"),
                    }
                )
            return results
    except XBarError:
        raise
    except Exception as exc:
        raise _classify_community_exception(
            exc, "xBloom community recipe hub request failed"
        ) from exc


async def fetch_community_recipe_detail(
    recipe_id: int | str,
    *,
    lang: str = "zh",
) -> dict[str, Any]:
    try:
        import aiohttp  # type: ignore[import-not-found]
        from xbloom.community import XBloomCommunityClient
    except ImportError as exc:
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            "Community hub detail requires the optional 'community' dependency (`aiohttp`).",
            exit_code=ExitCode.STORAGE_OR_CONFIG_ERROR,
            hint="Install via `pip install -e '.[community]'`.",
        ) from exc

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as http:
            client = XBloomCommunityClient(http, language=lang)
            detail = await client.detail(recipe_id)
            if not isinstance(detail, dict) or not detail:
                raise XBarError(
                    ErrorCode.E_NOT_FOUND,
                    f"Community recipe #{recipe_id} not found.",
                    exit_code=ExitCode.VALIDATION_ERROR,
                )
            return dict(detail)
    except XBarError:
        raise
    except Exception as exc:
        raise _classify_community_exception(
            exc, f"Failed to fetch xBloom community recipe #{recipe_id}"
        ) from exc
