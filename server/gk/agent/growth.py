"""Verify a complete displayed Produce growth row before passing it to the Rust planner."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from gk.agent.scene import View, norm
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
        m = re.fullmatch(r"(?:[^\d\s])?(\d{1,2}\.\d)%", norm(rate.text))
        if not m or float(m[1]) != st.growth_reading["growth_pct"][key]:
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
    elif ("P手帳" in labels and any("審査基準" in s or "審查基準" in s for s in labels)
          and any("中間まで" in s or "最終まで" in s for s in labels)):
        source = "week_schedule"
    else:
        return None
    cap = produce_master.load_hajime_legend()["scenario"]["stat_cap"]
    rates = {}
    value_row = []
    right = 0.0
    for key, (e, text) in zip(AXES, percentages, strict=True):
        match = re.fullmatch(r"(?:[^\d\s])?(\d{1,2}\.\d)%", text)
        x, y, width, height = e.box
        if not match or x < right or width <= 0 or height <= 0:
            return None
        # Require a unique number immediately above each percentage. Exclude cap labels.
        anchors = [a for s, a in texts if re.fullmatch(rf"\d{{2,4}}(?:/{cap})?", s)
                   and 0 < int(s.split("/")[0]) <= cap and x <= a.centre[0] <= x+width
                   and 0 < e.centre[1]-a.centre[1] < (1.75 if source == "step4_confirm" else 3.0) * max(height, a.box[3])]
        if len(anchors) != 1:
            return None
        value_row.append(anchors[0])
        right = x + width
        rates[key] = float(match[1])
    # Icon detections include more of the background than tightly boxed text.
    # Require a common horizontal line through all three boxes in each row.
    for row in (value_row, [e for e, _ in percentages]):
        if max(a.box[1] for a in row) >= min(a.box[1] + a.box[3] for a in row):
            return None
    return validated(dict(source=source, idol_id=info.id, growth_pct=rates), idol)


async def missing_map_stats(run, view, state):
    """Read missing weekly values directly above aligned cap labels and growth percentages."""
    from statistics import median
    from gk.agent import produce, road

    if (view.dialog or not hasattr(run, "frame") or not view.find("行動を選択")
            or not view.find("P手帳") or not validated(state.growth_reading, state.idol)):
        return {}
    rates = sorted([e for e in view.elements if re.fullmatch(r"\d{1,2}\.\d%", norm(e.text))],
                   key=lambda e: e.centre[0])
    cap = produce_master.load_hajime_legend()["scenario"]["stat_cap"]
    caps = [e for e in view.all("text") if norm(e.text) in (str(cap), f"/{cap}")]
    if len(rates) != 3 or len(caps) not in (2, 3):
        return {}
    readings = state.growth_reading["growth_pct"]
    if any(float(norm(e.text)[:-1]) != readings[k] for e, k in zip(rates, AXES)):
        return {}
    parsed = produce.parse_week_status(view)
    absent = [i for i, key in enumerate(AXES) if parsed.stats.get(key) is None
              or parsed.stats[key] < (state.stats.get(key) or 0)]
    if not absent or not parsed.week:
        return {}
    frame = await run.frame()
    height, width = frame.shape[:2]
    xs = [e.centre[0] * width for e in rates]
    gap = (xs[2] - xs[0]) / 2
    top = median(e.box[1] * height for e in caps)
    if (gap <= 0 or abs(xs[1] - xs[0] - gap) > gap * .15 or top < gap * .3
            or any(abs(e.box[1] * height - top) > gap * .08 for e in caps)
            or any(min(abs(e.centre[0]*width - x) for x in xs) > gap * .25 for e in caps)):
        return {}
    regions = {f"{i}-{scale}-{mask}": (round(xs[i]-gap*.21), round(top-gap*.30),
               round(.69*gap), round(.31*gap), scale, mask)
               for i in absent for scale in (3, 4) for mask in (0, 1)}
    raw = await road.ocr_regions(run, frame, regions)
    result = {}
    for i in absent:
        values = [int(norm(row[0]["text"])) for key, row in raw.items() if key.startswith(f"{i}-")
                  and len(row) == 1 and re.fullmatch(r"\d{2,4}", norm(row[0]["text"]))
                  and 0 < int(norm(row[0]["text"])) <= cap]
        if len(values) >= 2 and len(set(values)) == 1:
            result[AXES[i]] = values[0]
    return result
