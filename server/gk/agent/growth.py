"""Verify a complete displayed Produce growth row before passing it to the Rust planner."""
from __future__ import annotations

import re
from collections.abc import Mapping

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
    if ("4.開始確認" in labels and norm(info.character_name) in labels
            and norm(info.card_name) in labels and any(s.startswith("プロデュース開始") for s in labels)):
        source = "step4_confirm"
    elif ("P手帳" in labels and any("審査基準" in s or "審查基準" in s for s in labels)
          and any("中間まで" in s or "最終まで" in s for s in labels)):
        source = "week_schedule"
    else:
        return None
    rates = {}
    value_row = []
    right = 0.0
    for key, (e, text) in zip(AXES, percentages, strict=True):
        match = re.fullmatch(r"(\d{1,2}\.\d)%", text)
        x, y, width, height = e.box
        if not match or x < right or width <= 0 or height <= 0:
            return None
        # Require a unique number immediately above each percentage. Exclude cap labels.
        anchors = [a for s, a in texts if re.fullmatch(r"\d{2,4}(?:/3000)?", s)
                   and 0 < int(s.split("/")[0]) <= 3000 and x <= a.centre[0] <= x+width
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
