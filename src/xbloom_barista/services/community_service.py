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


def _snap_rpm(raw_rpm: Any) -> int:
    try:
        val = round(float(raw_rpm))
    except (TypeError, ValueError):
        return 90
    if val <= 0:
        return 90
    clamped = max(spec.RPM_MIN, min(spec.RPM_MAX, val))
    return round(clamped / spec.RPM_STEP) * spec.RPM_STEP


def _snap_temp(raw_temp: Any) -> int | str:
    try:
        val = round(float(raw_temp))
    except (TypeError, ValueError):
        return 92
    if val <= 25:
        return "RT"
    if val >= 98:
        return "BP"
    if val in (96, 97):
        return 95
    return max(spec.TEMP_MIN_C, min(spec.TEMP_MAX_C, val))


def convert_community_detail_to_recipe(
    detail: dict[str, Any],
    *,
    water_source: WaterSource = "tank",
    auto_normalize: bool = True,
) -> tuple[Recipe, list[str]]:
    """Convert a community hub recipe detail dict into a validated ``xbar`` ``Recipe``.

    Maps cloud API pour pattern IDs (1=center, 2=spiral, 3=circular) explicitly via
    ``spec.PATTERN_API_TO_NAME`` and optionally aligns pour volumes onto the firmware
    float32 grind-size commit gate.
    """
    notes: list[str] = []
    cid = str(detail.get("id") or "unknown")
    name = str(detail.get("name") or f"xBloom Hub #{cid}").strip()
    cup_int = int(detail.get("cup_type") or 2)
    dripper = _CUP_TYPE_TO_DRIPPER.get(cup_int, "omni")
    if dripper == "tea":
        raise XBarError(
            ErrorCode.E_HARDWARE_RANGE,
            f"Community recipe #{cid} is a tea recipe (cup_type=4) which uses tea ratios outside current coffee bounds.",
            exit_code=ExitCode.VALIDATION_ERROR,
            hint="Select a coffee recipe (xPod, Omni, or Other dripper).",
        )

    raw_dose = detail.get("dose_g")
    dose_g = max(5, round(float(raw_dose))) if raw_dose else 15
    dripper_spec = spec.DRIPPERS[dripper]
    if not (dripper_spec.dose_min_g <= dose_g <= dripper_spec.dose_max_g):
        clamped_dose = max(dripper_spec.dose_min_g, min(dripper_spec.dose_max_g, dose_g))
        notes.append(f"dose_g clamped for {dripper}: {dose_g} -> {clamped_dose}")
        dose_g = clamped_dose

    raw_pours = detail.get("pours") or []
    if not raw_pours:
        raise XBarError(
            ErrorCode.E_SCHEMA,
            f"Community recipe #{cid} has no pours in detail response.",
            exit_code=ExitCode.VALIDATION_ERROR,
        )

    pours: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_pours[: spec.POUR_COUNT_MAX]):
        vol = max(
            spec.POUR_VOLUME_MIN_ML,
            min(spec.POUR_VOLUME_MAX_ML, round(float(p.get("volume_ml") or 40))),
        )
        raw_t = p.get("temperature_c")
        temp = _snap_temp(raw_t)
        if raw_t is not None and str(temp) != str(round(float(raw_t))):
            notes.append(f"pours[{idx}].temperature mapped to wire domain: {raw_t} -> {temp}")
        api_pat = int(p.get("pattern") or 2)
        pattern = spec.PATTERN_API_TO_NAME.get(api_pat, "spiral")
        pause_s = max(spec.PAUSE_MIN_S, min(spec.PAUSE_MAX_S, int(p.get("pause_s") or 0)))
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

    raw_ratio = detail.get("water_ratio")
    pour_sum = sum(p["volume_ml"] for p in pours)
    ratio = round(float(raw_ratio), 1) if raw_ratio else round(pour_sum / dose_g, 1)
    ratio = max(spec.RATIO_MIN, min(spec.RATIO_MAX, ratio))

    raw_grind = detail.get("grinder_size")
    grind_val = round(float(raw_grind)) if raw_grind is not None else 0
    if grind_val <= 0:
        grinder: dict[str, Any] = {"enabled": False, "size": None, "rpm": None}
    else:
        grinder = {
            "enabled": True,
            "size": max(spec.GRIND_MIN, min(spec.GRIND_MAX, grind_val)),
            "rpm": _snap_rpm(detail.get("rpm")),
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
        "id": f"hub-{cid}-{_slugify(name, 'recipe')}",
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
            raise XBarError(
                ErrorCode.E_GRIND_COMMIT_GATE,
                f"Community recipe #{cid} failed validation: {report.errors[0].message}",
                exit_code=ExitCode.VALIDATION_ERROR,
                hint="Re-run with --normalize to align pour volumes onto the float32 commit gate.",
            )
    return recipe, notes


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
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            f"xBloom community recipe hub request failed: {exc}",
            exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            hint="Use local curated recipes (`xbar kb recipes`) when offline.",
            retryable=True,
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
            return dict(detail)
    except XBarError:
        raise
    except Exception as exc:
        raise XBarError(
            ErrorCode.E_COMMUNITY_UNAVAILABLE,
            f"Failed to fetch xBloom community recipe #{recipe_id}: {exc}",
            exit_code=ExitCode.TIMEOUT_OR_LINK_LOST,
            retryable=True,
        ) from exc
