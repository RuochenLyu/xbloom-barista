"""1:1 (1080x1080) SVG & optional PNG Brew Result Card generator (v6).

Visual & typographic design contract (verified across rsvg-convert & macOS sips):
  - Pure standard-library SVG generation; zero required third-party packages.
  - Strict 3 font sizes (72 / 36 / 28), 2 weights (400 / 600), 1 alignment (left only),
    and 4 vertical column rails (72 / 306 / 540 / 774).
  - Unified PingFang SC font stack (identical metrics in rsvg-convert and macOS sips);
    never uses <tspan>, Avenir Next, Lantinghei SC, Songti SC, or qlmanage.
  - Deterministic coffee-spectrum HSL top block + automatic WCAG contrast guard (>= 5.2:1)
    + right-hand top-down dripper bed generative artwork driven by actual pour volumes
    and patterns, strictly separated from the left text zone.
  - Time-true pour rhythm bar (bar width = pour duration, hairline gap = bloom/pause dwell)
    headed by the Brew Method Name; machine name demoted to quiet footer.
  - Never emits serial numbers, firmware strings, hashes, opcodes, or CRC metrics.
  - Aborted or failed brews do NOT render a share card (returns plain text only).
"""

from __future__ import annotations

import colorsys
import contextlib
import math
import re
import shutil
import struct
import subprocess
import sys
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape

from ..domain import spec
from ..domain.models import Bean, BrewRecord, BrewStageSummary, BrewSummary, Recipe, RoastLevel
from ..i18n import Language

CARD_WIDTH = 1080
CARD_HEIGHT = 1080
MARGIN_X = 72.0
SPLIT_Y = 592.0
COLS: tuple[float, float, float, float] = (72.0, 306.0, 540.0, 774.0)

T1 = 72  # Bean name
T2 = 36  # Flavor sentence, brew method name, ratio/duration, core metric values
T3 = 28  # Meta row, pour volumes, metric labels, footer

PAPER = "#F6F1E9"
INK = "#231B16"
SUB = "#74675C"
WHITE = "#FFFBF5"
SOFT = "#F6EADD"

FONT_STACK = (
    "'PingFang SC','Hiragino Sans GB','Noto Sans CJK SC',"
    "'Source Han Sans SC','Microsoft YaHei',sans-serif"
)

_NO_LINE_START = set("，。、；：！？）》」』”’…·,.;:!?)")
_ZH_NUMERALS = {
    1: "单",
    2: "二",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
    7: "七",
    8: "八",
    9: "九",
    10: "十",
}

CardVisualState = Literal["done", "partial", "sim", "water"]


# ---------------------------------------------------------------------------
# Color spectrum & WCAG contrast helpers
# ---------------------------------------------------------------------------
def _hsl_to_hex(h_deg: float, s_pct: float, l_pct: float) -> str:
    h = (h_deg % 360.0) / 360.0
    s = max(0.0, min(100.0, s_pct)) / 100.0
    l_val = max(0.0, min(100.0, l_pct)) / 100.0
    r, g, b = colorsys.hls_to_rgb(h, l_val, s)
    return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def _relative_luminance(hex_color: str) -> float:
    vals = [int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
    lin = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in vals]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast_ratio(color_a: str, color_b: str) -> float:
    hi, lo = sorted((_relative_luminance(color_a), _relative_luminance(color_b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def compute_coffee_hsl(
    *,
    process: str | None,
    roast_level: str | None = "unknown",
    tasting_notes: list[str] | None = None,
    neutral: bool = False,
) -> tuple[float, float, float]:
    """Deterministic coffee-spectrum HSL from process, tasting notes, and roast level."""
    if neutral:
        return (30.0, 8.0, 40.0)

    proc = (process or "").strip().lower()
    if any(k in proc for k in ("日晒", "日曬", "natural", "sun")):
        hue, sat_bias = 10.0, 2.0
    elif any(k in proc for k in ("蜜", "honey", "pulped")):
        hue, sat_bias = 30.0, 6.0
    elif any(k in proc for k in ("厌氧", "厭氧", "anaerobic", "酒", "wine")):
        hue, sat_bias = 356.0, -4.0
    elif any(k in proc for k in ("湿刨", "濕刨", "wet-hulled", "giling")):
        hue, sat_bias = 20.0, -6.0
    elif any(k in proc for k in ("水洗", "washed", "wash")):
        hue, sat_bias = 21.0, 4.0
    else:
        hue, sat_bias = 22.0, 0.0

    notes_blob = " ".join(tasting_notes or []).lower()
    if any(k in notes_blob for k in ("莓", "草莓", "蓝莓", "覆盆子", "红酒", "berry", "wine")):
        hue -= 3.5
    elif any(
        k in notes_blob for k in ("柑橘", "柠檬", "橙", "白桃", "杏", "茉莉", "citrus", "peach")
    ):
        hue += 2.5
    elif any(k in notes_blob for k in ("黑巧", "可可", "雪松", "chocolate", "cocoa")):
        sat_bias -= 6.0

    roast_table: dict[str, tuple[float, float]] = {
        "ultra_light": (42.0, 52.0),
        "light": (39.0, 51.0),
        "light_medium": (36.0, 48.0),
        "medium": (31.5, 43.0),
        "medium_dark": (25.0, 32.0),
        "dark": (19.5, 23.0),
        "unknown": (37.5, 49.0),
    }
    base_l, base_s = roast_table.get((roast_level or "unknown").strip().lower(), (37.5, 49.0))
    sat = max(18.0, min(60.0, base_s + sat_bias))
    return (hue, sat, base_l)


# ---------------------------------------------------------------------------
# Pure-Python CJK/Latin typography & SVG helpers
# ---------------------------------------------------------------------------
def _char_width_em(ch: str) -> float:
    if ch == " ":
        return 0.30
    if ch == "\u2003":
        return 1.0
    if unicodedata.east_asian_width(ch) in ("W", "F") or ch in "…—":
        return 1.0
    if ch in "ilIjt.,:'|!":
        return 0.32
    if ch in "fr()[]/-":
        return 0.42
    if ch in "mwMW%":
        return 0.84
    if ch.isupper():
        return 0.72
    if ch.isdigit():
        return 0.60
    return 0.56


def _text_width_px(text: str, size: float, *, bold: bool = False) -> float:
    scale = 1.07 if bold else 1.0
    return sum(_char_width_em(ch) * (scale if ch.isascii() else 1.0) for ch in text) * size


def _ellipsize(text: str, size: float, max_width: float) -> str:
    if _text_width_px(text, size) <= max_width:
        return text
    s = text
    while s and _text_width_px(s + "…", size) > max_width:
        s = s[:-1]
    return s.rstrip(" ·，、,") + "…"


def _svg_text(
    x: float,
    y: float,
    text: str,
    size: int,
    *,
    fill: str = INK,
    bold: bool = False,
) -> str:
    weight = 600 if bold else 400
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT_STACK}" font-size="{size}" '
        f'font-weight="{weight}" fill="{fill}">{escape(text)}</text>'
    )


def _svg_row(
    x: float,
    y: float,
    items: list[str],
    size: int,
    *,
    fill: str,
    gap: float = 28.0,
    max_right: float | None = None,
) -> list[str]:
    """Emit separate <text> per item so macOS sips never collapses inter-item spacing."""
    out: list[str] = []
    cur_x = x
    for idx, item in enumerate(items):
        if not item:
            continue
        w = _text_width_px(item, size)
        if max_right is not None and cur_x + w > max_right:
            avail = max_right - cur_x
            if idx == 0 and avail > size * 2:
                clipped = _ellipsize(item, size, avail)
                out.append(_svg_text(cur_x, y, clipped, size, fill=fill))
            break
        out.append(_svg_text(cur_x, y, item, size, fill=fill))
        cur_x += w + gap
    return out


def _split_bean_name(name: str, max_width: float = 600.0) -> list[str]:
    """Never shrink T1. Keep Latin words unbroken across up to 3 lines; balance CJK-only names."""
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        return []
    if _text_width_px(cleaned, T1, bold=True) <= max_width:
        return [cleaned]

    if " " in cleaned:
        words = cleaned.split(" ")
        opts = [(" ".join(words[:k]), " ".join(words[k:])) for k in range(1, len(words))]
        valid = [
            o
            for o in opts
            if max(_text_width_px(o[0], T1, bold=True), _text_width_px(o[1], T1, bold=True))
            <= max_width
        ]
        if valid:
            best = min(
                valid,
                key=lambda o: abs(
                    _text_width_px(o[0], T1, bold=True) - _text_width_px(o[1], T1, bold=True)
                ),
            )
            return [best[0], best[1]]

        # Multi-word wrap strictly at spaces (up to 3 lines) so English words never split mid-word
        if all(_text_width_px(w, T1, bold=True) <= max_width for w in words):
            lines: list[str] = []
            cur = ""
            for w in words:
                cand = f"{cur} {w}" if cur else w
                if cur and _text_width_px(cand, T1, bold=True) > max_width:
                    lines.append(cur)
                    cur = w
                else:
                    cur = cand
            if cur:
                lines.append(cur)
            if len(lines) <= 3:
                return lines
            tail = " ".join(lines[2:])
            return [lines[0], lines[1], _ellipsize(tail, T1, max_width)]

    # Balanced 2-line split for CJK-only names so no orphan single character drops to line 2
    if len(cleaned) >= 4:
        cjk_opts = [
            (cleaned[:k].rstrip(), cleaned[k:].lstrip())
            for k in range(2, len(cleaned) - 1)
            if max(
                _text_width_px(cleaned[:k].rstrip(), T1, bold=True),
                _text_width_px(cleaned[k:].lstrip(), T1, bold=True),
            )
            <= max_width
        ]
        if cjk_opts:
            best = min(
                cjk_opts,
                key=lambda o: (
                    abs(_text_width_px(o[0], T1, bold=True) - _text_width_px(o[1], T1, bold=True)),
                    _text_width_px(o[0], T1, bold=True),
                ),
            )
            return [best[0], best[1]]

    out: list[str] = []
    cur = ""
    for ch in cleaned:
        if cur and _text_width_px(cur + ch, T1, bold=True) > max_width:
            out.append(cur.rstrip())
            cur = ch.lstrip()
        else:
            cur += ch
    if cur:
        out.append(cur)
    if len(out) > 2:
        out = [out[0], _ellipsize("".join(out[1:]), T1, max_width)]
    return out


def _wrap_prose(text: str, size: int, max_width: float, max_lines: int = 2) -> list[str]:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []

    # Clause-aware wrap at CJK/English sentence punctuation first
    parts = [p.strip() for p in re.split(r"(?<=[，。；！？.!?;])", cleaned) if p.strip()]
    packed: list[str] = []
    for part in parts:
        joiner = " " if packed and packed[-1][-1].isascii() and part[0].isascii() else ""
        if packed and _text_width_px(packed[-1] + joiner + part, size) <= max_width:
            packed[-1] = packed[-1] + joiner + part
        else:
            packed.append(part)
    if len(packed) <= max_lines and all(_text_width_px(p, size) <= max_width for p in packed):
        return packed

    # Word-preserving token wrap fallback
    tokens: list[str] = []
    buf = ""
    for ch in cleaned:
        if ch.isascii() and ch != " ":
            buf += ch
            continue
        if buf:
            tokens.append(buf)
            buf = ""
        tokens.append(ch)
    if buf:
        tokens.append(buf)

    out: list[str] = []
    cur = ""
    for tok in tokens:
        if cur and _text_width_px(cur + tok, size) > max_width and tok[0] not in _NO_LINE_START:
            out.append(cur.rstrip())
            cur = tok.lstrip()
        else:
            cur += tok
    if cur.strip():
        out.append(cur.strip())
    if len(out) > max_lines:
        # Prefer dropping cleanly at clause punctuation over ugly mid-phrase ellipsis
        joined_fit = (
            "".join(out[:max_lines]) if not cleaned.isascii() else " ".join(out[:max_lines])
        )
        for sep in ("。", "！", "？", ".", "!", "?", "；", ";"):
            cut = joined_fit.rfind(sep)
            if cut >= max(8, len(joined_fit) // 2):
                trimmed = joined_fit[: cut + 1].strip()
                rewrapped = _wrap_prose(trimmed, size, max_width, max_lines=max_lines)
                if len(rewrapped) <= max_lines:
                    return rewrapped
        for sep in ("，", ","):
            cut = joined_fit.rfind(sep)
            if cut >= max(8, len(joined_fit) // 2):
                ending = "。" if sep == "，" else "."
                trimmed = joined_fit[:cut].strip() + ending
                rewrapped = _wrap_prose(trimmed, size, max_width, max_lines=max_lines)
                if len(rewrapped) <= max_lines:
                    return rewrapped
        tail = (
            " ".join(out[max_lines - 1 :]) if cleaned.isascii() else "".join(out[max_lines - 1 :])
        )
        return [*out[: max_lines - 1], _ellipsize(tail, size, max_width)]

    # CJK editorial polish: avoid dangling 1-2 char stub after comma or 1-2 char widow on last line
    if not cleaned.isascii() and len(out) >= 2:
        for i in range(len(out) - 1):
            m = re.search(r"([，。；！？])([^，。；！？]{1,2})$", out[i])
            if m:
                head = out[i][: m.start(2)]
                stub = m.group(2)
                cand_next = stub + out[i + 1]
                if head and _text_width_px(cand_next, size) <= max_width:
                    out[i] = head
                    out[i + 1] = cand_next

        last_core = [ch for ch in out[-1] if ch not in _NO_LINE_START and not ch.isspace()]
        if 0 < len(last_core) <= 2:
            prev = out[-2]
            moved = False
            for sep in ("，", "；", "。", "！", "？"):
                cut = prev.rfind(sep)
                if cut >= 4 and cut < len(prev) - 1:
                    cand_prev = prev[: cut + 1]
                    cand_last = prev[cut + 1 :] + out[-1]
                    if _text_width_px(cand_last, size) <= max_width:
                        out[-2] = cand_prev
                        out[-1] = cand_last
                        moved = True
                        break
            if not moved and len(prev) >= 8:
                cand_prev = prev[:-2]
                cand_last = prev[-2:] + out[-1]
                if _text_width_px(cand_last, size) <= max_width:
                    out[-2] = cand_prev
                    out[-1] = cand_last
    return out


# ---------------------------------------------------------------------------
# Top-down dripper brew-bed generative artwork
# ---------------------------------------------------------------------------
def _ripple_path(cx: float, cy: float, r0: float, r1: float, turns: float, seed: float) -> str:
    n = max(72, int(turns * 72))
    pts: list[str] = []
    for i in range(n + 1):
        t = i / n
        ang = 2.4 + t * turns * 2.0 * math.pi
        rad = (r0 + (r1 - r0) * t) * (
            1.0 + 0.020 * math.sin(2.0 * ang + seed) + 0.012 * math.sin(3.0 * ang + seed * 1.7)
        )
        pts.append(f"{cx + rad * math.cos(ang):.1f},{cy + rad * math.sin(ang):.1f}")
    return "M" + " L".join(pts)


def _render_dripper_bed(
    stages: list[BrewStageSummary],
    rings: list[str],
    line_color: str,
    seed: float,
) -> list[str]:
    """Top view of dripper bed: one ring per pour, ring area = pour water share."""
    cx, cy, radius = 1036.0, 300.0, 352.0
    pours = stages or [
        BrewStageSummary(
            label="Pour",
            start_s=0.0,
            end_s=30.0,
            target_ml=240,
            cumulative_ml=240,
            pattern="center",
        )
    ]
    total = float(max(1, sum(max(1, p.target_ml) for p in pours)))
    cum = 0.0
    edges = [0.0]
    for p in pours:
        cum += max(1, p.target_ml)
        edges.append(radius * math.sqrt(cum / total))

    out = ['<g clip-path="url(#top)">']
    for i in range(len(pours) - 1, -1, -1):
        ring_fill = rings[min(i, len(rings) - 1)]
        out.append(
            f'<path d="{_ripple_path(cx, cy, edges[i + 1], edges[i + 1], 1.0, seed)}Z" '
            f'fill="{ring_fill}"/>'
        )

    stroke_attr = f'fill="none" stroke="{line_color}" stroke-width="2.5" stroke-linecap="round"'
    for i, p in enumerate(pours):
        a, b = edges[i], edges[i + 1]
        span = b - a
        if span <= 4.0:
            continue
        if p.pattern == "spiral":
            turns = max(1, round(span / 20.0))
            margin = span / turns / 2.0
            out.append(
                f'<path d="{_ripple_path(cx, cy, a + margin, b - margin, float(turns), seed)}" '
                f"{stroke_attr}/>"
            )
        elif p.pattern == "circular":
            count = max(1, round(span / 14.0))
            for q in range(count):
                rr = a + span * (q + 0.5) / count
                out.append(f'<path d="{_ripple_path(cx, cy, rr, rr, 1.0, seed)}Z" {stroke_attr}/>')
    out.append("</g>")
    return out


# ---------------------------------------------------------------------------
# Telemetry extraction, stage alignment, & BrewSummary assembly
# ---------------------------------------------------------------------------
def _downsample_points(
    points: list[tuple[float, float]], max_points: int = 120
) -> list[tuple[float, float]]:
    if len(points) <= max_points:
        return list(points)
    step = (len(points) - 1) / (max_points - 1)
    return [points[round(i * step)] for i in range(max_points)]


def _stage_label(index: int, total: int, lang: Language) -> str:
    if total <= 1:
        return "注水" if lang == "zh" else "Pour"
    if index == 0:
        return "闷蒸" if lang == "zh" else "Bloom"
    if index == total - 1:
        return "收尾" if lang == "zh" else "Finish"
    if lang == "zh":
        ordinals = {1: "第二段", 2: "第三段", 3: "第四段", 4: "第五段"}
        return ordinals.get(index, f"第{index + 1}段")
    return f"Pour {index + 1}"


def build_planned_curve_and_stages(
    recipe: Recipe, *, lang: Language = "zh"
) -> tuple[list[tuple[float, float]], list[BrewStageSummary]]:
    """Compute piecewise linear planned cumulative water curve and rich pour stages."""
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    stages: list[BrewStageSummary] = []
    t_cur = 0.0
    v_cur = 0
    total = len(recipe.pours)

    for idx, pour in enumerate(recipe.pours):
        pour_dur = round(pour.volume_ml / max(0.5, float(pour.flow_ml_s)), 2)
        start_s = round(t_cur, 2)
        end_s = round(t_cur + pour_dur, 2)
        v_cur += int(pour.volume_ml)
        pts.append((end_s, float(v_cur)))
        stages.append(
            BrewStageSummary(
                label=_stage_label(idx, total, lang),
                start_s=start_s,
                end_s=end_s,
                target_ml=int(pour.volume_ml),
                cumulative_ml=v_cur,
                pause_s=int(pour.pause_s),
                temperature=pour.temperature,
                pattern=pour.pattern,
                flow_ml_s=float(pour.flow_ml_s),
            )
        )
        t_cur = end_s
        if pour.pause_s > 0:
            t_cur = round(t_cur + float(pour.pause_s), 2)
            pts.append((t_cur, float(v_cur)))

    return pts, stages


def extract_recorded_curve(
    telemetry_events: list[dict[str, Any]],
) -> tuple[list[tuple[float, float]], bool, float | None, list[float]]:
    """Extract normalized `(t_s, water_ml)` points, completion flag, pour duration, and 40510 pour starts.

    Returns ``(curve_points, curve_complete, pour_duration_s, bloom_start_times_s)``.
    ``curve_complete`` is True ONLY when telemetry carries ``t_ms`` timestamps on water
    volume frames AND includes the ``40512`` (NOTIFY_ENJOY) completion notification.
    """
    has_enjoy = any(ev.get("cmd") == spec.NOTIFY_ENJOY for ev in telemetry_events)

    raw_water: list[tuple[float, float]] = []
    raw_bloom_ms: list[float] = []
    first_pour_ms: float | None = None
    enjoy_ms: float | None = None

    for ev in telemetry_events:
        t_ms = ev.get("t_ms")
        if not isinstance(t_ms, (int, float)):
            continue
        cmd = ev.get("cmd")
        if cmd == spec.NOTIFY_BLOOM:
            val_ms = float(t_ms)
            if first_pour_ms is None:
                first_pour_ms = val_ms
            if not raw_bloom_ms or abs(val_ms - raw_bloom_ms[-1]) > 500.0:
                raw_bloom_ms.append(val_ms)
        elif cmd == spec.NOTIFY_ENJOY and enjoy_ms is None:
            enjoy_ms = float(t_ms)
        elif cmd == spec.NOTIFY_WATER_VOLUME:
            vol = next(
                (
                    ev[k]
                    for k in ("water_ml", "water_volume", "volume_ml", "volume")
                    if ev.get(k) is not None
                ),
                None,
            )
            if vol is not None:
                with contextlib.suppress(TypeError, ValueError):
                    vol_f = max(0.0, float(vol))
                    raw_water.append((float(t_ms), vol_f))
                    if first_pour_ms is None and vol_f > 0:
                        first_pour_ms = float(t_ms)

    if not raw_water:
        return [], False, None, []

    t0 = first_pour_ms if first_pour_ms is not None else raw_water[0][0]
    bloom_times_s = [round(max(0.0, (b_ms - t0) / 1000.0), 2) for b_ms in raw_bloom_ms]
    normalized: list[tuple[float, float]] = []
    max_v = 0.0
    for t_ms, vol in raw_water:
        t_s = round(max(0.0, (t_ms - t0) / 1000.0), 2)
        if vol < max_v and max_v > 5.0:
            continue
        max_v = max(max_v, vol)
        if normalized and abs(normalized[-1][0] - t_s) < 0.01:
            normalized[-1] = (t_s, round(vol, 1))
        else:
            normalized.append((t_s, round(vol, 1)))

    if normalized and normalized[0][0] > 0.2:
        normalized.insert(0, (0.0, 0.0))

    curve_complete = bool(has_enjoy and len(normalized) >= 2)
    pour_duration_s: float | None = None
    if normalized:
        last_t = normalized[-1][0]
        if enjoy_ms is not None and enjoy_ms >= t0:
            # Strict hardware pour-to-enjoy duration (excludes post-40512 scale settle wait)
            pour_duration_s = round((enjoy_ms - t0) / 1000.0, 1)
        elif last_t > 0:
            pour_duration_s = round(last_t, 1)

    return (
        _downsample_points(normalized, max_points=120),
        curve_complete,
        pour_duration_s,
        bloom_times_s,
    )


def _align_stages_to_telemetry(
    stages: list[BrewStageSummary],
    recorded_pts: list[tuple[float, float]],
    bloom_times_s: list[float],
) -> list[BrewStageSummary]:
    """Align pour stage start/end windows to measured 40510 timestamps and water plateaus."""
    if not stages or not recorded_pts or len(bloom_times_s) != len(stages):
        return stages
    last_t = recorded_pts[-1][0]
    if last_t <= 1.0:
        return stages

    aligned: list[BrewStageSummary] = []
    for idx, st in enumerate(stages):
        t_start = bloom_times_s[idx]
        t_limit = bloom_times_s[idx + 1] if idx + 1 < len(bloom_times_s) else last_t
        t_end = t_limit
        target_v = float(st.cumulative_ml) - 0.5
        for pt_t, pt_v in recorded_pts:
            if t_start <= pt_t <= t_limit and pt_v >= target_v:
                t_end = pt_t
                break
        if t_end <= t_start:
            t_end = max(t_start, t_limit)
        aligned.append(
            BrewStageSummary(
                label=st.label,
                start_s=round(t_start, 2),
                end_s=round(t_end, 2),
                target_ml=st.target_ml,
                cumulative_ml=st.cumulative_ml,
                pause_s=st.pause_s,
                temperature=st.temperature,
                pattern=st.pattern,
                flow_ml_s=st.flow_ml_s,
            )
        )
    return aligned


_ZH_PROCESS_DISPLAY: dict[str, str] = {
    "washed": "水洗",
    "natural": "日晒",
    "honey": "蜜处理",
    "anaerobic": "厌氧",
    "anaerobic natural": "厌氧日晒",
    "anaerobic washed": "厌氧水洗",
    "decaf": "低因",
    "wet-hulled": "湿刨",
}

_EN_PROCESS_DISPLAY: dict[str, str] = {
    "水洗": "Washed",
    "日晒": "Natural",
    "日曬": "Natural",
    "蜜处理": "Honey",
    "红蜜": "Red Honey",
    "黑蜜": "Black Honey",
    "黄蜜": "Yellow Honey",
    "厌氧": "Anaerobic",
    "厌氧日晒": "Anaerobic Natural",
    "厌氧水洗": "Anaerobic Washed",
    "湿刨": "Wet-Hulled",
    "低因": "Decaf",
}

_EN_ORIGIN_DISPLAY: dict[str, str] = {
    "巴拿马": "Panama",
    "埃塞俄比亚": "Ethiopia",
    "哥伦比亚": "Colombia",
    "哥斯达黎加": "Costa Rica",
    "肯尼亚": "Kenya",
    "印度尼西亚": "Indonesia",
    "印尼": "Indonesia",
    "云南": "Yunnan",
    "中国云南": "Yunnan, China",
    "巴西": "Brazil",
    "危地马拉": "Guatemala",
    "卢旺达": "Rwanda",
    "布隆迪": "Burundi",
    "萨尔瓦多": "El Salvador",
    "秘鲁": "Peru",
    "洪都拉斯": "Honduras",
    "也门": "Yemen",
}

_ROAST_DISPLAY: dict[str, tuple[str, str]] = {
    "medium_dark": ("中深烘", "Medium-Dark"),
    "dark": ("深烘", "Dark Roast"),
}


def _display_process(process: str, lang: Language) -> str:
    cleaned = process.strip()
    if lang == "zh":
        return _ZH_PROCESS_DISPLAY.get(cleaned.lower(), cleaned)
    return _EN_PROCESS_DISPLAY.get(cleaned, cleaned)


def _display_origin(origin: str, lang: Language) -> str:
    cleaned = origin.strip()
    if lang == "en":
        return _EN_ORIGIN_DISPLAY.get(cleaned, cleaned)
    return cleaned


def _build_bean_meta_items(
    bean: Bean | None,
    days_off_roast: int | None,
    lang: Language,
    *,
    hot_water_only: bool = False,
) -> list[str]:
    items: list[str] = []
    if bean is not None:
        if bean.origin:
            items.append(_display_origin(bean.origin, lang))
        if bean.process:
            items.append(_display_process(bean.process, lang))
        if bean.roast_level in _ROAST_DISPLAY:
            zh_r, en_r = _ROAST_DISPLAY[bean.roast_level]
            items.append(zh_r if lang == "zh" else en_r)
        if not hot_water_only:
            eff_days = days_off_roast if days_off_roast is not None else bean.days_off_roast()
            if eff_days is not None and eff_days >= 0:
                items.append(f"养豆 {eff_days} 天" if lang == "zh" else f"{eff_days}d off roast")
    return items


def _fallback_flavor_copy(bean: Bean | None, lang: Language) -> str | None:
    if bean is None or not bean.tasting_notes:
        return None
    notes = [n.strip() for n in bean.tasting_notes if n.strip()][:4]
    if not notes:
        return None
    if lang == "zh":
        return f"预计呈现{'、'.join(notes)}风味，放温后甜感会更明显。"
    return f"Expected notes of {', '.join(notes)}, opening up sweeter as it cools."


def _derive_truthful_method_name(
    stages: list[BrewStageSummary],
    *,
    ice_g: int | None,
    lang: Language,
) -> str:
    """Derive a strictly factual method label when Recipe.method_name is not explicitly set."""
    n = max(1, len(stages))
    num_temps = [st.temperature for st in stages if isinstance(st.temperature, int)]
    is_taper = (
        len(num_temps) == len(stages)
        and len(num_temps) >= 2
        and all(num_temps[i] >= num_temps[i + 1] for i in range(len(num_temps) - 1))
        and num_temps[-1] < num_temps[0]
    )
    is_iced = bool(ice_g and ice_g > 0)

    if lang == "zh":
        n_str = _ZH_NUMERALS.get(n, str(n))
        if is_iced:
            return f"冰手冲{n_str}段"
        if is_taper:
            return f"{n_str}段降温注水"
        return f"{n_str}段注水"

    base = "Single Pour" if n == 1 else f"{n}-Pour"
    if is_iced:
        return f"Iced {base}"
    if is_taper:
        return f"{base} Taper"
    return base


def _estimate_recorded_stage_count(
    stages: list[BrewStageSummary],
    recorded_pts: list[tuple[float, float]],
    *,
    curve_complete: bool,
    simulated: bool,
) -> int:
    if not stages:
        return 0
    if curve_complete or simulated:
        return len(stages)
    if not recorded_pts:
        return 0
    max_water = max(v for _, v in recorded_pts)
    if max_water <= 1.0:
        return 0
    completed = sum(1 for st in stages if max_water >= float(st.cumulative_ml) - 2.0)
    if completed == 0 and max_water >= 5.0:
        return 1
    return min(completed, max(0, len(stages) - 1))


def build_brew_summary(
    record: BrewRecord,
    *,
    bean: Bean | None = None,
    telemetry_events: list[dict[str, Any]] | None = None,
    card_copy: str | None = None,
    lang: Language = "zh",
) -> BrewSummary:
    """Build semantic `BrewSummary` from a `BrewRecord`, optional `Bean`, and telemetry."""
    recipe = Recipe.model_validate(record.recipe_snapshot)
    planned_pts, planned_stages = build_planned_curve_and_stages(recipe, lang=lang)
    telem = telemetry_events if telemetry_events is not None else []
    recorded_pts, curve_complete, pour_dur_s, bloom_times_s = extract_recorded_curve(telem)
    stages = _align_stages_to_telemetry(planned_stages, recorded_pts, bloom_times_s)

    # Preserve previously extracted curve & stages if raw telemetry JSONL was pruned for storage hygiene
    if not recorded_pts and record.summary is not None and record.summary.curve_points:
        recorded_pts = list(record.summary.curve_points)
        curve_complete = record.summary.curve_complete
        pour_dur_s = record.summary.actual_duration_s
        if record.summary.stages and len(record.summary.stages) == len(planned_stages):
            stages = list(record.summary.stages)

    hot_water_only = not recipe.grinder.enabled
    grind_size = int(recipe.grinder.size) if recipe.grinder.enabled and recipe.grinder.size else 0
    bean_name = bean.name if bean is not None else recipe.localized_name(lang)
    meta_items = _build_bean_meta_items(
        bean, record.days_off_roast, lang, hot_water_only=hot_water_only
    )
    bean_meta = " · ".join(meta_items)
    process = bean.process if bean is not None else None
    roast_level: RoastLevel = bean.roast_level if bean is not None else "unknown"
    tasting_notes = list(bean.tasting_notes) if bean is not None else []

    method_name = recipe.localized_method_name(lang) or _derive_truthful_method_name(
        stages, ice_g=recipe.ice_g, lang=lang
    )

    eff_copy = (
        card_copy or record.card_copy or (record.summary.card_copy if record.summary else None)
    )
    if eff_copy is None and not hot_water_only:
        eff_copy = _fallback_flavor_copy(bean, lang)
    if hot_water_only:
        eff_copy = None

    actual_water = record.execution.reported_water_ml
    if actual_water is None and recorded_pts:
        actual_water = recorded_pts[-1][1]

    actual_duration_s: float | None = None
    if curve_complete and pour_dur_s is not None and pour_dur_s > 0:
        actual_duration_s = pour_dur_s
    elif record.execution.simulated and planned_pts:
        actual_duration_s = planned_pts[-1][0]

    if record.execution.simulated and planned_pts:
        if not recorded_pts or recorded_pts[-1][0] < 1.0:
            recorded_pts = list(planned_pts)
        actual_duration_s = planned_pts[-1][0]

    recorded_stage_count = _estimate_recorded_stage_count(
        stages,
        recorded_pts,
        curve_complete=curve_complete,
        simulated=record.execution.simulated,
    )

    return BrewSummary(
        status=record.execution.status,
        start_mode=record.execution.start_mode,
        simulated=record.execution.simulated,
        hot_water_only=hot_water_only,
        bean_name=bean_name,
        bean_meta=bean_meta or None,
        bean_meta_items=meta_items,
        process=process,
        roast_level=roast_level,
        tasting_notes=tasting_notes,
        method_name=method_name,
        ratio=recipe.ratio,
        ice_g=recipe.ice_g,
        dose_g=recipe.dose_g,
        planned_water_ml=recipe.total_pour_water_ml,
        actual_water_ml=round(actual_water, 1) if actual_water is not None else None,
        grind_size=grind_size,
        estimated_duration_s=recipe.estimated_pour_time_s,
        estimated_total_s=recipe.estimated_brew_time_s,
        actual_duration_s=actual_duration_s,
        watch_end_reason=record.execution.watch_end_reason,
        curve_points=recorded_pts,
        planned_curve_points=planned_pts,
        curve_complete=curve_complete,
        recorded_stage_count=recorded_stage_count,
        stages=stages,
        card_copy=eff_copy,
        card_svg_path=record.summary.card_svg_path if record.summary else None,
        card_png_path=record.summary.card_png_path if record.summary else None,
        updated_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# Formatting helpers for SVG & text cards
# ---------------------------------------------------------------------------
def _resolve_visual_state(summary: BrewSummary) -> CardVisualState:
    if summary.simulated:
        return "sim"
    if summary.hot_water_only:
        return "water" if summary.curve_complete else "partial"
    if not summary.curve_complete:
        return "partial"
    return "done"


def _format_duration_display(seconds: float | None, lang: Language) -> str:
    if seconds is None or seconds <= 0:
        return "—"
    total_s = round(seconds)
    mins, secs = divmod(total_s, 60)
    if lang == "zh":
        if mins > 0:
            return f"{mins} 分 {secs:02d} 秒"
        return f"{secs} 秒"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def _format_duration_mmss(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return "—"
    total_s = round(seconds)
    mins, secs = divmod(total_s, 60)
    return f"{mins}:{secs:02d}"


def _format_ratio(ratio: float | None) -> str | None:
    if ratio is None or ratio <= 0:
        return None
    if abs(ratio - round(ratio)) < 1e-6:
        return f"1:{round(ratio)}"
    return f"1:{ratio:.1f}"


def _format_single_temp(temp: int | Literal["RT", "BP"], lang: Language) -> str:
    if temp == "RT":
        return "常温" if lang == "zh" else "RT"
    if temp == "BP":
        return "沸水" if lang == "zh" else "BP"
    return f"{temp}°C"


def _format_temperature_summary(stages: list[BrewStageSummary], lang: Language) -> str:
    temps = [st.temperature for st in stages if st.temperature is not None]
    if not temps:
        return "—"
    if len(set(temps)) == 1:
        return _format_single_temp(temps[0], lang)
    if all(isinstance(t_v, int) for t_v in temps):
        nums = [int(t_v) for t_v in temps]
        mono_desc = all(nums[i] >= nums[i + 1] for i in range(len(nums) - 1))
        mono_asc = all(nums[i] <= nums[i + 1] for i in range(len(nums) - 1))
        if mono_desc or mono_asc:
            return f"{nums[0]}–{nums[-1]}°C"
        return f"{min(nums)}–{max(nums)}°C"
    return f"{_format_single_temp(temps[0], lang)}–{_format_single_temp(temps[-1], lang)}"


# ---------------------------------------------------------------------------
# SVG Renderer (1080x1080 v6)
# ---------------------------------------------------------------------------
def render_brew_card_svg(
    summary: BrewSummary,
    *,
    created_at: datetime | None = None,
    lang: Language = "zh",
) -> str:
    """Render a standalone 1080x1080 1:1 specialty-coffee Brew Result Card SVG (v6)."""
    state = _resolve_visual_state(summary)
    use_neutral = state in ("sim", "water") or summary.hot_water_only
    h, s, l_val = compute_coffee_hsl(
        process=summary.process,
        roast_level=summary.roast_level,
        tasting_notes=summary.tasting_notes,
        neutral=use_neutral,
    )
    is_dark = l_val < 24.0
    if not is_dark and not use_neutral:
        s += 8.0
    while contrast_ratio(SOFT, _hsl_to_hex(h, s, l_val)) < 5.2 and l_val > 8.0:
        l_val -= 0.5

    bg = _hsl_to_hex(h, s, l_val)
    n_stages = max(1, len(summary.stages))
    rings = [
        _hsl_to_hex(h - 3.0, s, l_val + (8.0 if is_dark else -12.0) * (1.0 - i / n_stages))
        for i in range(n_stages)
    ]
    line_color = _hsl_to_hex(h + 8.0, min(70.0, s + 4.0), l_val + (18.0 if is_dark else 14.0))

    bean_title = (
        summary.bean_name or ("今日手冲" if lang == "zh" else "Today's Pour-Over")
    ).strip()
    seed = (sum(ord(c) for c in bean_title) % 628) / 100.0

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CARD_WIDTH}" height="{CARD_HEIGHT}" '
        f'viewBox="0 0 {CARD_WIDTH} {CARD_HEIGHT}">',
        f'<defs><clipPath id="top"><rect width="{CARD_WIDTH}" height="{SPLIT_Y:.0f}"/></clipPath></defs>',
        f'<rect width="{CARD_WIDTH}" height="{CARD_HEIGHT}" fill="{PAPER}"/>',
        f'<rect width="{CARD_WIDTH}" height="{SPLIT_Y:.0f}" fill="{bg}"/>',
        *_render_dripper_bed(summary.stages, rings, line_color, seed),
    ]

    # 1. Top Coffee Block: Bean Name (T1=72, maxw=600 -> ends <= 672, zero overlap with rings)
    name_lines = _split_bean_name(bean_title, max_width=600.0)
    name_y = 136.0 if len(name_lines) >= 3 else 148.0
    name_step = 82.0 if len(name_lines) >= 3 else 88.0
    for idx, line in enumerate(name_lines):
        if idx:
            name_y += name_step
        parts.append(_svg_text(MARGIN_X, name_y, line, T1, fill=WHITE, bold=True))

    # Origin / Process / Days off roast directly below Bean Name (T3=28)
    meta_items = list(summary.bean_meta_items)
    if not meta_items and summary.bean_meta:
        meta_items = [seg.strip() for seg in summary.bean_meta.split("·") if seg.strip()]
    if summary.hot_water_only:
        meta_items = [m for m in meta_items if "养豆" not in m and "off roast" not in m.lower()]
    if meta_items:
        meta_y = name_y + (52.0 if len(name_lines) >= 3 else 60.0)
        parts.extend(
            _svg_row(
                MARGIN_X,
                meta_y,
                meta_items,
                T3,
                fill=SOFT,
                gap=28.0,
                max_right=MARGIN_X + 600.0,
            )
        )

    # 2. Flavor sentence (or honest non-brew state statement) anchored near bottom of color zone (T2=36)
    rec_count = (
        summary.recorded_stage_count
        if summary.recorded_stage_count is not None
        else _estimate_recorded_stage_count(
            summary.stages,
            summary.curve_points,
            curve_complete=summary.curve_complete,
            simulated=summary.simulated,
        )
    )
    partial_note: str | None = None
    if state == "sim":
        flavor_line: str | None = (
            "模拟演示，不是真实冲煮。" if lang == "zh" else "Simulated run — not an actual brew."
        )
    elif state == "water":
        flavor_line = (
            "热水试运行，没有放咖啡粉。"
            if lang == "zh"
            else "Hot-water test run — no coffee ground."
        )
    elif state == "partial":
        if summary.hot_water_only:
            flavor_line = (
                "热水试运行，曲线未录完。"
                if lang == "zh"
                else "Hot-water run — telemetry incomplete."
            )
        else:
            if summary.watch_end_reason == "host_restarted":
                max_recorded_ml = (
                    max((v for _, v in summary.curve_points), default=0.0)
                    if summary.curve_points
                    else 0.0
                )
                if rec_count == 0 and max_recorded_ml <= 0.5:
                    partial_note = (
                        "电脑重启，注水过程未记录"
                        if lang == "zh"
                        else "Host restarted — pouring not recorded"
                    )
                else:
                    partial_note = (
                        "电脑重启，后半段未记录"
                        if lang == "zh"
                        else "Host restarted — remaining telemetry not recorded"
                    )
            elif 0 < rec_count < len(summary.stages):
                partial_note = (
                    f"曲线未录完，仅记录到前 {rec_count} 段"
                    if lang == "zh"
                    else f"Telemetry incomplete — recorded {rec_count} of {len(summary.stages)} pours"
                )
            else:
                partial_note = "曲线未录完" if lang == "zh" else "Telemetry incomplete"
            # Preserve expected flavor preview when available instead of erasing it
            flavor_line = summary.card_copy or f"{partial_note}{'。' if lang == 'zh' else '.'}"
            if not summary.card_copy:
                partial_note = None
    else:
        flavor_line = summary.card_copy

    flavor_max_lines = 3 if (len(name_lines) <= 2 and partial_note is None) else 2
    if flavor_line:
        flavor_max_w = 588.0 if flavor_max_lines == 3 else 600.0
        flavor_lines = _wrap_prose(
            flavor_line, T2, max_width=flavor_max_w, max_lines=flavor_max_lines
        )
        top_flavor_y = SPLIT_Y - 64.0 - (len(flavor_lines) - 1) * 54.0
        if partial_note:
            parts.append(_svg_text(MARGIN_X, top_flavor_y - 52.0, partial_note, T3, fill=SOFT))
        for i, fl in enumerate(flavor_lines):
            fy = top_flavor_y + i * 54.0
            parts.append(_svg_text(MARGIN_X, fy, fl, T2, fill=WHITE, bold=False))

    # 3. Bottom Cream Block (592..1080) with balanced optical spacing:
    #    Method y=672 (top margin 52px) | Bar y=712..736 | Volumes y=778
    #    Metrics y=882/924 (upper gap 72px == lower gap 73px!) | Footer y=1024 (bottom margin 56px)
    method_label = summary.method_name or _derive_truthful_method_name(
        summary.stages, ice_g=summary.ice_g, lang=lang
    )
    ratio_str = _format_ratio(summary.ratio)
    dur_str = (
        _format_duration_display(summary.actual_duration_s, lang)
        if state in ("done", "water", "sim")
        else "—"
    )
    side_items: list[str] = []
    if ratio_str and not re.search(r"1:\d", method_label):
        side_items.append(ratio_str)
    side_items.append(dur_str)

    side_width = sum(_text_width_px(it, T2) for it in side_items) + 32.0 * len(side_items)
    max_method_w = max(180.0, (CARD_WIDTH - 2.0 * MARGIN_X) - side_width)
    method_display = _ellipsize(method_label, T2, max_method_w)
    parts.append(_svg_text(MARGIN_X, 672.0, method_display, T2, fill=INK, bold=True))
    parts.extend(
        _svg_row(
            MARGIN_X + _text_width_px(method_display, T2, bold=True) + 32.0,
            672.0,
            side_items,
            T2,
            fill=SUB,
            gap=32.0,
            max_right=CARD_WIDTH - MARGIN_X,
        )
    )

    # Time-true Pour Rhythm Bar (width = pour duration, hairline = bloom/pause dwell)
    bar_width = CARD_WIDTH - 2.0 * MARGIN_X
    stages = summary.stages or [
        BrewStageSummary(
            label="Pour",
            start_s=0.0,
            end_s=30.0,
            target_ml=summary.planned_water_ml,
            cumulative_ml=summary.planned_water_ml,
        )
    ]
    pour_durs: list[float] = []
    pause_durs: list[float] = []
    for idx, st in enumerate(stages):
        dur = st.end_s - st.start_s
        if dur <= 0.5:
            dur = st.target_ml / max(0.5, st.flow_ml_s)
        pour_durs.append(max(1.0, dur))
        if idx + 1 < len(stages):
            gap_s = stages[idx + 1].start_s - st.end_s
            pause_durs.append(max(0.0, gap_s if gap_s >= 0.0 else float(st.pause_s)))
        else:
            pause_durs.append(0.0)

    pour_timeline_s = max(1.0, sum(pour_durs) + sum(pause_durs[:-1]))
    # Include real post-pour drawdown tail on completed brews so hairline extends to 40512 enjoy
    if (
        state in ("done", "water")
        and summary.actual_duration_s is not None
        and summary.actual_duration_s > pour_timeline_s + 2.0
    ):
        total_bar_s = min(pour_timeline_s * 1.45, summary.actual_duration_s)
    else:
        total_bar_s = pour_timeline_s
    scale_x = bar_width / total_bar_s

    parts.append(
        f'<rect x="{MARGIN_X:.1f}" y="723.0" width="{bar_width:.1f}" height="2.0" '
        f'fill="{bg}" fill-opacity="0.35"/>'
    )

    bar_positions: list[tuple[float, str]] = []
    cur_x = MARGIN_X
    for idx, (st, d_s, p_s) in enumerate(zip(stages, pour_durs, pause_durs, strict=True)):
        bw = max(6.0, d_s * scale_x)
        # Keep bar strictly inside right rail
        if cur_x + bw > CARD_WIDTH - MARGIN_X:
            bw = max(4.0, (CARD_WIDTH - MARGIN_X) - cur_x)
        is_recorded = (state != "partial") or (idx < rec_count)
        if is_recorded:
            parts.append(
                f'<rect x="{cur_x:.1f}" y="712.0" width="{bw:.1f}" height="24.0" fill="{bg}"/>'
            )
        else:
            parts.append(
                f'<rect x="{cur_x + 1.0:.1f}" y="713.0" width="{max(4.0, bw - 2.0):.1f}" '
                f'height="22.0" fill="{PAPER}" stroke="{bg}" stroke-width="2"/>'
            )
        bar_positions.append((cur_x, f"{st.target_ml} mL"))
        cur_x += (d_s + p_s) * scale_x

    # Pour volume labels (right-margin clamped; if >5 pours or colliding, show first & last only)
    clamped_labels: list[tuple[float, str]] = [
        (min(bx, CARD_WIDTH - MARGIN_X - _text_width_px(lbl, T3)), lbl) for bx, lbl in bar_positions
    ]
    collides = len(clamped_labels) > 5 or any(
        clamped_labels[i][0]
        < clamped_labels[i - 1][0] + _text_width_px(clamped_labels[i - 1][1], T3) + 12.0
        for i in range(1, len(clamped_labels))
    )
    shown_labels = (
        [clamped_labels[0], clamped_labels[-1]]
        if (collides and len(clamped_labels) > 2)
        else clamped_labels
    )
    for lx, lbl in shown_labels:
        parts.append(_svg_text(lx, 778.0, lbl, T3, fill=SUB))

    # 4. Core 4 metrics on strict 4-column grid (T2=36 bold + T3=28 label)
    use_actual_water = (
        summary.curve_complete
        and summary.actual_water_ml is not None
        and summary.actual_water_ml > 0
    )
    water_num = (
        round(summary.actual_water_ml)
        if (use_actual_water and summary.actual_water_ml is not None)
        else summary.planned_water_ml
    )
    water_label = (
        ("水量" if lang == "zh" else "Water")
        if (use_actual_water or state == "sim")
        else ("计划水量" if lang == "zh" else "Planned")
    )
    if summary.ice_g and summary.ice_g > 0:
        water_label = (
            f"{water_label} + {summary.ice_g} g 冰"
            if lang == "zh"
            else f"{water_label} +{summary.ice_g}g ice"
        )
    temp_val = _format_temperature_summary(summary.stages, lang)
    dose_val = "—" if summary.hot_water_only else f"{summary.dose_g} g"
    grind_val = (
        "—" if (summary.hot_water_only or summary.grind_size <= 0) else str(summary.grind_size)
    )

    stats: list[tuple[str, str]] = [
        (dose_val, "咖啡粉" if lang == "zh" else "Dose"),
        (f"{water_num} mL", water_label),
        (temp_val, "水温" if lang == "zh" else "Temp"),
        (grind_val, "研磨度" if lang == "zh" else "Grind"),
    ]
    for col_x, (val, lab) in zip(COLS, stats, strict=True):
        parts.append(_svg_text(col_x, 882.0, val, T2, fill=INK, bold=True))
        parts.append(_svg_text(col_x, 924.0, lab, T3, fill=SUB))

    # 5. Quiet footer (machine demoted to least prominent metadata)
    dt = created_at or summary.updated_at or datetime.now(UTC)
    date_str = dt.astimezone().strftime("%Y.%m.%d") if dt.tzinfo else dt.strftime("%Y.%m.%d")
    parts.extend(_svg_row(MARGIN_X, 1024.0, [date_str, "xBloom Studio"], T3, fill=SUB, gap=28.0))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def render_brew_card_embed_html(
    summary: BrewSummary,
    *,
    created_at: datetime | None = None,
    lang: Language = "zh",
    max_width_px: int = 400,
) -> str:
    """Wrap the 1:1 SVG Brew Result Card in a compact, self-contained HTML embed for inline chat display.

    Uses zero external resources (CSP-safe), transparent body background, and caps width at
    <=400px so the 1:1 card fits comfortably inline (<450px height) on both mobile and desktop.
    """
    svg_markup = render_brew_card_svg(summary, created_at=created_at, lang=lang).strip()
    title = escape(summary.bean_name or ("手冲结果卡" if lang == "zh" else "Brew Result Card"))
    return (
        "<!DOCTYPE html>\n"
        '<html lang="' + ("zh-CN" if lang == "zh" else "en") + '">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"  <title>{title}</title>\n"
        "  <style>\n"
        "    html, body { margin: 0; padding: 0; background: transparent; overflow: hidden; }\n"
        "    .card-wrap { width: 100%; max-width: " + str(max_width_px) + "px; padding: 4px 0; }\n"
        "    .card-wrap svg { display: block; width: 100%; height: auto; aspect-ratio: 1 / 1; border-radius: 16px; border: 1px solid rgba(128, 128, 128, 0.16); box-sizing: border-box; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <div class="card-wrap">\n'
        f"    {svg_markup}\n"
        "  </div>\n"
        "</body>\n"
        "</html>\n"
    )


# ---------------------------------------------------------------------------
# Plain-text card & PNG export
# ---------------------------------------------------------------------------
def render_brew_card_text(
    summary: BrewSummary,
    *,
    created_at: datetime | None = None,
    lang: Language = "zh",
) -> str:
    """Concise mobile-friendly plain-text summary (used in chat, aborted brews, and fallback)."""
    dt = created_at or summary.updated_at or datetime.now(UTC)
    date_str = dt.astimezone().strftime("%Y.%m.%d") if dt.tzinfo else dt.strftime("%Y.%m.%d")
    title = summary.bean_name or ("今日手冲" if lang == "zh" else "Today's Pour-Over")

    if summary.status in ("aborted", "failed"):
        if lang == "zh":
            status_txt = "已中止" if summary.status == "aborted" else "异常结束"
            return f"☕ {title} · 本次冲煮{status_txt}（未生成完成分享卡）"
        return f"☕ {title} · Brew {summary.status} (no completion card generated)"

    badges: list[str] = []
    if summary.simulated:
        badges.append("模拟演示" if lang == "zh" else "Simulated")
    elif summary.hot_water_only:
        badges.append("热水试运行" if lang == "zh" else "Hot Water")
    if not summary.curve_complete and not summary.simulated:
        badges.append("曲线未录完" if lang == "zh" else "Incomplete Curve")

    badge_str = f" [{' · '.join(badges)}]" if badges else ""
    water_disp = (
        f"{round(summary.actual_water_ml)}mL"
        if (summary.curve_complete and summary.actual_water_ml)
        else f"{summary.planned_water_ml}mL"
    )
    dur_disp = (
        _format_duration_mmss(summary.actual_duration_s)
        if (summary.curve_complete or summary.simulated)
        else "—"
    )
    grind_disp = (
        "—" if (summary.hot_water_only or summary.grind_size <= 0) else str(summary.grind_size)
    )

    lines = [f"☕ {title}{badge_str}"]
    if summary.bean_meta:
        lines.append(summary.bean_meta)
    if summary.method_name:
        ratio_txt = _format_ratio(summary.ratio)
        if ratio_txt and not re.search(r"1:\d", summary.method_name):
            lines.append(f"{summary.method_name} · {ratio_txt}")
        else:
            lines.append(summary.method_name)
    if summary.card_copy and not summary.hot_water_only:
        prefix = "预计风味：" if lang == "zh" else "Expected: "
        lines.append(f"{prefix}{summary.card_copy}")
    dose_disp = "—" if summary.hot_water_only else f"{summary.dose_g}g"
    if lang == "zh":
        lines.append(
            f"{dose_disp}粉 · {water_disp}水 · 时长 {dur_disp} · 研磨 {grind_disp} ({date_str})"
        )
    else:
        lines.append(f"{dose_disp} · {water_disp} · {dur_disp} · grind {grind_disp} ({date_str})")
    return "\n".join(lines)


def _verify_png_dimensions(
    png_path: Path, expected_w: int = CARD_WIDTH, expected_h: int = CARD_HEIGHT
) -> bool:
    """Inspect PNG IHDR chunk without Pillow to confirm exact 1080x1080 output."""
    try:
        header = png_path.read_bytes()[:24]
        if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        w, h = struct.unpack(">II", header[16:24])
        return w == expected_w and h == expected_h
    except OSError:
        return False


def _has_cjk_system_fonts() -> bool:
    if sys.platform == "darwin":
        return True
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return False
    try:
        res = subprocess.run(
            [fc_list, ":lang=zh"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return bool(res.stdout.strip())
    except Exception:
        return False


def export_svg_to_png(svg_path: Path, png_path: Path) -> tuple[Path | None, str | None, list[str]]:
    """Export SVG to 1080x1080 PNG using: resvg-py -> rsvg-convert -> macOS sips -> SVG fallback.

    Never invokes ``qlmanage`` (crops card bottom). Returns ``(png_path, backend, warnings)``.
    """
    warnings: list[str] = []
    if not _has_cjk_system_fonts():
        warnings.append(
            "No CJK system fonts detected (fc-list :lang=zh empty); PNG rendering may show missing glyphs."
        )

    png_path.parent.mkdir(parents=True, exist_ok=True)
    svg_text = svg_path.read_text(encoding="utf-8")

    # 1. Optional resvg_py
    try:
        import resvg_py  # type: ignore[import-not-found]

        png_bytes = resvg_py.svg_to_bytes(svg_string=svg_text)
        png_path.write_bytes(png_bytes)
        if _verify_png_dimensions(png_path):
            return png_path, "resvg-py", warnings
        with contextlib.suppress(OSError):
            png_path.unlink()
    except ImportError:
        pass
    except Exception as exc:
        warnings.append(f"resvg-py PNG export failed: {exc}")

    # 2. Optional rsvg-convert
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        try:
            proc = subprocess.run(
                [
                    rsvg,
                    "-w",
                    str(CARD_WIDTH),
                    "-h",
                    str(CARD_HEIGHT),
                    "-o",
                    str(png_path),
                    str(svg_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and _verify_png_dimensions(png_path):
                return png_path, "rsvg-convert", warnings
            with contextlib.suppress(OSError):
                png_path.unlink()
        except Exception as exc:
            warnings.append(f"rsvg-convert PNG export failed: {exc}")

    # 3. macOS built-in sips (verified exact 1080x1080 with PingFang SC)
    if sys.platform == "darwin":
        sips = shutil.which("sips")
        if sips:
            try:
                proc = subprocess.run(
                    [sips, "-s", "format", "png", str(svg_path), "--out", str(png_path)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0 and _verify_png_dimensions(png_path):
                    return png_path, "sips", warnings
                with contextlib.suppress(OSError):
                    png_path.unlink()
            except Exception as exc:
                warnings.append(f"sips PNG export failed: {exc}")

    return None, None, warnings


def generate_brew_card(
    record: BrewRecord,
    *,
    svg_path: Path,
    png_path: Path | None = None,
    bean: Bean | None = None,
    telemetry_events: list[dict[str, Any]] | None = None,
    card_copy: str | None = None,
    export_png: bool = True,
    keep_svg: bool = False,
    lang: Language = "zh",
) -> dict[str, Any]:
    """Build BrewSummary and render shareable 1:1 PNG (or SVG fallback) + plain-text card.

    When PNG export succeeds and ``keep_svg=False`` (default), removes the intermediate ``.svg``
    file so ``cards/`` never stores duplicate PNG + SVG copies. Aborted or failed brews return
    ``card_generated=False`` and a text-only explanation.
    """
    summary = build_brew_summary(
        record,
        bean=bean,
        telemetry_events=telemetry_events,
        card_copy=card_copy,
        lang=lang,
    )
    text_card = render_brew_card_text(summary, created_at=record.created_at, lang=lang)

    if summary.status in ("aborted", "failed"):
        return {
            "summary": summary,
            "text_card": text_card,
            "card_generated": False,
            "skipped_reason": f"brew_{summary.status}",
            "svg_path": None,
            "png_path": None,
            "png_backend": None,
            "warnings": [],
        }

    svg_text = render_brew_card_svg(summary, created_at=record.created_at, lang=lang)
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(svg_text, encoding="utf-8")

    exported_png: Path | None = None
    png_backend: str | None = None
    warnings: list[str] = []
    if telemetry_events:
        _, _, _, bloom_times = extract_recorded_curve(telemetry_events)
        if bloom_times and summary.stages and len(bloom_times) != len(summary.stages):
            warnings.append(
                f"40510 pour-start count ({len(bloom_times)}) differed from recipe pours "
                f"({len(summary.stages)}); used planned stage intervals for pour bar."
            )
    if export_png and png_path is not None:
        exported_png, png_backend, png_warnings = export_svg_to_png(svg_path, png_path)
        warnings.extend(png_warnings)

    final_svg_path: Path | None = svg_path
    if exported_png is not None:
        summary.card_png_path = str(exported_png)
        if not keep_svg:
            with contextlib.suppress(OSError):
                svg_path.unlink()
            final_svg_path = None
    summary.card_svg_path = str(final_svg_path) if final_svg_path is not None else None

    return {
        "summary": summary,
        "text_card": text_card,
        "card_generated": True,
        "share_recommended": _resolve_visual_state(summary) == "done",
        "skipped_reason": None,
        "svg_path": str(final_svg_path) if final_svg_path is not None else None,
        "png_path": str(exported_png) if exported_png is not None else None,
        "png_backend": png_backend,
        "warnings": warnings,
    }
