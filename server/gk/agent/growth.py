"""Verify a complete displayed Produce growth row before passing it to the Rust planner."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from gk.agent import ocr_norm
from gk.agent.scene import El, View, norm
from gk.exam import produce_master

AXES = ("vo", "da", "vi")


def validated(read: object, idol: str) -> dict | None:
    """Only use totals from this exact idol card. Old and incomplete snapshots retain the Rust default."""
    if not isinstance(read, Mapping) or read.get("source") not in ("step4_confirm", "week_schedule"):
        return None
    info = produce_master.idol_plan(idol) if idol else None
    if not info or idol not in (info.id, info.full_name) or read.get("idol_id") != info.id:
        return None
    values = read.get("growth_pct")
    if not isinstance(values, Mapping) or set(values) != set(AXES):
        return None
    for key, pct in values.items():
        if type(pct) not in (int, float) or not info.growth_rate_permil[key] / 10 <= pct < 100:
            return None
    return {"source": read["source"], "idol_id": info.id, "growth_pct": dict(values)}


def corroborated_stats(view, st, ws):
    """A missed parsed column must still show its exact prior value above the correct growth rate."""
    if ws.stats == st.stats:
        return True
    if not st.terminal_version or not validated(st.growth_reading, st.idol):
        return False
    rates = sorted([e for e in view.elements if "%" in e.text], key=lambda e: e.centre[0])
    if len(rates) != 3:
        return False
    for key, rate in zip(AXES, rates):
        pct = ocr_norm.parse_pct_with_icon(rate.text)
        if pct is None or pct != st.growth_reading["growth_pct"][key]:
            return False
        if ws.stats.get(key) is not None:
            if ws.stats[key] != st.stats[key]:
                return False
            continue
        hits = [e for e in view.elements if e.kind in ("text", "icon") and norm(e.text).isdigit()
                and rate.box[0] - 0.02 <= e.centre[0] <= rate.box[0] + rate.box[2] + 0.02
                and 0 < rate.centre[1] - e.centre[1] < max(0.09, 3 * e.box[3])]
        if len(hits) != 1 or norm(hits[0].text) != str(st.stats.get(key)):
            return False
    return True


def incomplete_schedule_hud(view: View, state: Any, ws: Any) -> bool:
    """True when a terminal week_schedule lacks stamina/P-points or has uncorroborated stats."""
    if ws.p_points is None or ws.stamina is None or ws.max_stamina is None or state.stats_suspect:
        return True
    has_stats = any(v is not None for v in ws.stats.values()) or validated(state.growth_reading, state.idol) is not None
    return bool(has_stats and not corroborated_stats(view, state, ws))


def observation(v: View, idol: str) -> dict | None:
    """One aligned Vo/Da/Vi row under three stat values, on confirmation or on the weekly map only."""
    texts = [(norm(e.text or ""), e) for e in v.elements if e.kind in ("text", "button", "icon")]
    percentages = sorted(((e, s) for s, e in texts if "%" in s), key=lambda p: p[0].centre[0])
    if len(percentages) != 3 or v.dialog:
        return None
    info = produce_master.idol_plan(idol) if idol else None
    if not info or idol not in (info.id, info.full_name):
        return None
    labels = {s for s, _ in texts}
    card_label = norm(info.card_name)
    if ("4.開始確認" in labels and norm(info.character_name) in labels
            and (card_label in labels or f"[{card_label}]" in labels)
            and any(s.startswith("プロデュース開始") for s in labels)):
        source = "step4_confirm"
    elif ("P手帳" in labels and any("審査基準" in ocr_norm.fold_jp_ocr(s) for s in labels)
          and any("中間まで" in s or "最終まで" in s for s in labels)):
        source = "week_schedule"
    else:
        return None
    cap = produce_master.load_hajime_legend()["scenario"]["stat_cap"]
    rates = {}
    value_row = []
    right = 0.0
    for key, (e, text) in zip(AXES, percentages, strict=True):
        pct = ocr_norm.parse_pct_with_icon(text)
        x, y, width, height = e.box
        if pct is None or x < right or width <= 0 or height <= 0:
            return None
        # Require a unique number immediately above each percentage. Exclude cap labels.
        anchors = [a for s, a in texts if re.fullmatch(rf"\d{{2,4}}(?:/{cap})?", s)
                   and 0 < int(s.split("/")[0]) <= cap and x <= a.centre[0] <= x+width
                   and 0 < e.centre[1]-a.centre[1] < (1.75 if source == "step4_confirm" else 3.0) * max(height, a.box[3])]
        if len(anchors) != 1:
            return None
        value_row.append(anchors[0])
        right = x + width
        rates[key] = pct
    # Icon detections include more of the background than tightly boxed text.
    # Require a common horizontal line through all three boxes in each row.
    for row in (value_row, [e for e, _ in percentages]):
        if max(a.box[1] for a in row) >= min(a.box[1] + a.box[3] for a in row):
            return None
    return validated(dict(source=source, idol_id=info.id, growth_pct=rates), idol)


def _stat_row_anchors(view: View) -> tuple[list[El], int, list[El]]:
    """Return sorted growth-rate anchors, scenario stat cap, and cap-label elements."""
    rates = sorted(
        [e for e in view.elements if ocr_norm.parse_pct_with_icon(e.text) is not None],
        key=lambda e: e.centre[0],
    )
    cap = produce_master.load_hajime_legend()["scenario"]["stat_cap"]
    caps = [
        e for e in view.all("text")
        if norm(e.text) in (str(cap), f"/{cap}")
        or (len(norm(e.text)) == len(str(cap)) + 1 and norm(e.text).endswith(str(cap)))
    ]
    return rates, cap, caps


def _is_merged_stat_box(el: El, *, rx0: float, rx1: float, top_y: float, cap: int) -> bool:
    """True when `el` is a wide out-of-cap digit box overlapping a stat column above the cap row."""
    t = norm(el.text)
    return (
        t.isdigit()
        and int(t) > cap
        and top_y - 0.14 <= el.centre[1] < top_y + 0.01
        and el.box[0] < rx1
        and el.box[0] + el.box[2] > rx0
    )


def _crop_majority(values: list[int]) -> int | None:
    """Require three agreeing crops and a strict majority of all readable variants."""
    from collections import Counter

    if len(values) < 3:
        return None
    value, count = Counter(values).most_common(1)[0]
    return value if count >= 3 and count > len(values) / 2 else None


def _edge_fragment(value: int, fragment: int) -> bool:
    return str(value).startswith(str(fragment)) or str(value).endswith(str(fragment))


def _corroborated_lower_stat(
    view: View,
    *,
    rate: El,
    top_y: float,
    cap: int,
    cur: int,
    parsed_val: int | None,
    values: list[int],
) -> int | None:
    """Verify a downward stat correction against a stale single-frame upward misread.

    Requires >=3 independent multi-scale/mask crops (>50% majority, zero reads of `cur`),
    non-prefix/non-suffix of `cur`, and full-frame OCR corroboration either via an individual
    `parsed_val` or a unique merged stat-row digit box containing the crop majority (and not `cur`).
    """
    cand = _crop_majority(values)
    if cand is None or cur in values or not 0 < cand < cur:
        return None
    if _edge_fragment(cur, cand):
        return None
    if parsed_val is not None:
        return cand if cand == parsed_val else None
    if len(str(cand)) < max(2, len(str(cur)) - 1):
        return None
    rx0, rx1 = rate.box[0] - 0.02, rate.box[0] + rate.box[2] + 0.05
    merged = [
        norm(e.text)
        for e in view.elements
        if _is_merged_stat_box(e, rx0=rx0, rx1=rx1, top_y=top_y, cap=cap)
    ]
    if len(merged) != 1 or str(cand) not in merged[0] or str(cur) in merged[0]:
        return None
    return cand


def _detect_stat_icon(
    frame: Any,
    col_idx: int,
    *,
    cx: float,
    top: float,
    gap: float,
) -> tuple[int, int] | None:
    """Locate the colored circular stat icon (`Vo` pink / `Da` blue / `Vi` yellow) left of a stat column.

    Returns `(left_x, right_x)` in frame pixels, purely derived from the `rates`/`caps` anchor geometry,
    or `None` when the frame has no matching icon blob (e.g. occluded icon or synthetic test frame).
    """
    if getattr(frame, "ndim", 0) != 3 or getattr(frame, "shape", (0, 0, 0))[2] < 3:
        return None
    import cv2
    import numpy as np

    if not isinstance(frame, np.ndarray):
        return None
    height, width = frame.shape[:2]
    sx0 = max(0, round(cx - 0.65 * gap))
    sx1 = min(width, round(cx - 0.02 * gap))
    sy0 = max(0, round(top - 0.30 * gap))
    sy1 = min(height, round(top + 0.02 * gap))
    if sx1 <= sx0 or sy1 <= sy0:
        return None
    strip = frame[sy0:sy1, sx0:sx1]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    if col_idx == 0:
        hue_mask = (hue >= 150) | (hue <= 10)
    elif col_idx == 1:
        hue_mask = (hue >= 95) & (hue <= 125)
    else:
        hue_mask = (hue >= 12) & (hue <= 35)
    mask = (hue_mask & (sat >= 120) & (val >= 150)).astype(np.uint8)
    num, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    best: tuple[int, int, int] | None = None
    for idx in range(1, num):
        x, _, bw, bh, area = (int(v) for v in stats[idx])
        if (
            0.14 * gap <= bw <= 0.38 * gap
            and 0.14 * gap <= bh <= 0.38 * gap
            and 0.65 <= bw / bh <= 1.55
            and area >= 0.025 * gap * gap
            and area >= 0.25 * bw * bh
        ):
            right = sx0 + x + bw
            if cx - 0.40 * gap <= right + 1 <= cx + 0.05 * gap:
                cand = (area, sx0 + x, right)
                if best is None or cand[0] > best[0]:
                    best = cand
    return (best[1], best[2]) if best is not None else None


def _stat_crop_box(
    frame: Any,
    col_idx: int,
    *,
    xs: list[float],
    top: float,
    gap: float,
    icons: list[tuple[int, int] | None],
) -> tuple[int, int, int, int]:
    """Build an anchor-derived `(x, y, w, h)` stat-value crop, excluding circular stat icons when detected."""
    height, width = frame.shape[:2]
    y0 = max(0, round(top - gap * 0.30))
    ch = min(height - y0, round(0.31 * gap))
    icon = icons[col_idx]
    if icon is not None:
        x0 = min(width - 1, icon[1] + 1)
        x1 = min(x0 + round(0.76 * gap), round(xs[col_idx] + gap * 0.54))
        if col_idx + 1 < len(icons) and icons[col_idx + 1] is not None:
            x1 = min(x1, icons[col_idx + 1][0] - 2)
        x1 = min(width, max(x0 + round(0.25 * gap), x1))
        return (int(x0), int(y0), int(x1 - x0), int(ch))
    x0 = max(0, round(xs[col_idx] - gap * 0.26))
    cw = min(width - x0, round(0.74 * gap))
    return (int(x0), int(y0), int(cw), int(ch))


def _consensus_stat(values: list[int], *, cur: int | None, monotonic: bool) -> int | None:
    """Select a corroborated stat reading from multi-scale local crops without inventing digits."""
    from collections import Counter

    candidates = [v for v in values if not monotonic or v >= cur]
    preferred = [v for v in candidates if cur is None or v >= cur]
    for pool in (preferred, candidates) if not monotonic else (preferred,):
        if len(pool) >= 2 and len(set(pool)) == 1:
            return pool[0]
        if pool:
            val, count = Counter(pool).most_common(1)[0]
            if count >= 3:
                return val
    return None


async def missing_map_stats(run, view, state):
    """Reread missing or suspect weekly values above aligned caps and growth percentages."""
    from statistics import median
    from gk.agent import produce, road

    if (view.dialog or not hasattr(run, "frame") or not view.find("P手帳")
            or not produce._is_week_schedule_view(view)):
        return {}
    rates, cap, caps = _stat_row_anchors(view)
    if len(rates) != 3 or len(caps) not in (1, 2, 3):
        return {}
    if max(e.box[1] for e in rates) >= min(e.box[1] + e.box[3] for e in rates):
        return {}
    parsed_rates = {k: ocr_norm.parse_pct_with_icon(e.text) for e, k in zip(rates, AXES)}
    verified = validated(state.growth_reading, state.idol)
    if verified is not None:
        if any(parsed_rates[k] != verified["growth_pct"][k] for k in AXES):
            return {}
    else:
        info = produce_master.idol_plan(state.idol) if state.idol else None
        if not info or validated({"source": "week_schedule", "idol_id": info.id, "growth_pct": parsed_rates}, state.idol) is None:
            return {}
    parsed = produce.parse_week_status(view)
    jumps = {i for i, key in enumerate(AXES) if parsed.stats.get(key) is not None
             and state._stat_filter.exceeds_jump_limit(key, parsed.stats[key])}
    reread = [i for i, key in enumerate(AXES) if i in jumps or parsed.stats.get(key) is None
              or parsed.stats[key] < (state.stats.get(key) or 0)]
    has_week_banner = parsed.week is not None or any(
        any(tok in norm(e.text) for tok in ("中間まで", "最終まで")) for e in view.elements
    )
    if not reread or not has_week_banner:
        return {}
    frame = await run.frame()
    if frame is None or getattr(frame, "ndim", 0) < 2:
        return {}
    height, width = frame.shape[:2]
    xs = [e.centre[0] * width for e in rates]
    gap = (xs[2] - xs[0]) / 2
    top = median(e.box[1] * height for e in caps)
    rate_bottom = median((e.box[1] + e.box[3]) * height for e in rates)
    top_y = min(e.box[1] for e in caps)
    if (gap <= 0 or abs(xs[1] - xs[0] - gap) > gap * .15 or top < gap * .3
            or not (gap * .25 <= rate_bottom - top <= gap * .65)
            or any(abs(e.box[1] * height - top) > gap * .08 for e in caps)
            or any(min(abs(e.centre[0]*width - x) for x in xs) > gap * .25 for e in caps)):
        return {}
    icons = [_detect_stat_icon(frame, idx, cx=xs[idx], top=top, gap=gap) for idx in range(3)]
    regions = {}
    for i in reread:
        x0, y0, cw, ch = _stat_crop_box(frame, i, xs=xs, top=top, gap=gap, icons=icons)
        for scale in (2, 3, 4):
            for mask in (0, 1):
                regions[f"{i}-{scale}-{mask}"] = (x0, y0, cw, ch, scale, mask)
    raw = await road.ocr_regions(run, frame, regions)
    result = {}
    for i in reread:
        values = []
        for key, row in raw.items():
            if not key.startswith(f"{i}-"):
                continue
            nums = [
                int(t) for item in row
                if re.fullmatch(r"\d{2,4}", t := norm(item["text"])) and 0 < int(t) <= cap
            ]
            if len(nums) == 1:
                values.append(nums[0])
        cur = state.stats.get(AXES[i])
        parsed_val = parsed.stats.get(AXES[i])
        if i in jumps:
            # Never infer a digit deletion from the delta alone. A separate
            # reading of the number must agree except for one extra edge digit.
            cand = _crop_majority(values)
            if (cand is not None and cur <= cand and len(str(parsed_val)) == len(str(cand)) + 1
                    and _edge_fragment(parsed_val, cand)
                    and not state._stat_filter.exceeds_jump_limit(AXES[i], cand)):
                result[AXES[i]] = cand
            continue
        monotonic = cur is not None and (getattr(state, "week", 0) or 0) > 1
        chosen = _consensus_stat(values, cur=cur, monotonic=monotonic)
        if chosen is not None:
            if not state._stat_filter.exceeds_jump_limit(AXES[i], chosen):
                result[AXES[i]] = chosen
        elif monotonic and (
            lower := _corroborated_lower_stat(
                view,
                rate=rates[i],
                top_y=top_y,
                cap=cap,
                cur=cur,
                parsed_val=parsed_val,
                values=values,
            )
        ) is not None:
            result[AXES[i]] = lower
    return result


def apply_map_stats(view: View, recovered: Mapping[str, int]) -> View:
    """Replace clipped or misread stat-column entries with verified multi-scale reads."""
    if not recovered:
        return view
    rates, cap, caps = _stat_row_anchors(view)
    if len(rates) != 3 or not caps:
        return view
    top = min(e.box[1] for e in caps)
    drop: set[int] = set()
    extra: list[El] = []
    for i, key in enumerate(AXES):
        if key not in recovered:
            continue
        rate = rates[i]
        rx0, rx1 = rate.box[0] - 0.02, rate.box[0] + rate.box[2] + 0.05
        has_val = False
        has_cap = False
        for idx, e in enumerate(view.elements):
            if not (top - 0.14 <= e.centre[1] <= top + 0.04):
                continue
            in_col = rx0 <= e.centre[0] <= rx1
            t = norm(e.text)
            if not in_col:
                if _is_merged_stat_box(e, rx0=rx0, rx1=rx1, top_y=top, cap=cap):
                    drop.add(idx)
                continue
            if t.isdigit() and e.centre[1] < top + 0.01:
                if int(t) == recovered[key]:
                    has_val = True
                else:
                    drop.add(idx)
            elif t == f"/{cap}":
                has_cap = True
            elif t == str(cap) or (len(t) == len(str(cap)) + 1 and t.endswith(str(cap)) and t != f"/{cap}"):
                drop.add(idx)
        cx = rate.centre[0]
        if not has_val:
            extra.append(El("text", (cx - 0.04, top - 0.032, 0.08, 0.03), str(recovered[key])))
        if not has_cap:
            extra.append(El("text", (cx - 0.045, top, 0.09, 0.024), f"/{cap}"))
    if not drop and not extra:
        return view
    kept = [e for idx, e in enumerate(view.elements) if idx not in drop]
    return View([*kept, *extra], view.ts)
