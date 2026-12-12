"""Verify a Legend final stat observation separately from a forecast or result."""
from __future__ import annotations

import re

from gk.agent.scene import View, norm
from gk.exam import produce_master

AXES = ("vo", "da", "vi")


def opening(scene, idol):
    """The three pre-exam stat rows, validated against the exact idol curve."""
    view = View.parse(dict(scene, ts=scene.get("ts", 0)))
    text = [norm(e.text) for e in view.elements]
    if not (set(text) & {"審査基準", "審查基準"}) or "合格条件" not in text or "3位以上" not in text:
        raise ValueError("missing assessment headings")
    ys = [e.centre[1] for e in view.elements if norm(e.text) == "3位以上"]
    if len(ys) != 1:
        raise ValueError("uncertain rank heading")
    columns = {}
    for pattern, key in ((r"(\d{3,4})", "stat"), (r"(\d{3,4})%", "pct")):
        cells = sorted((e.centre[1], e.centre[0], int(m[1])) for e in view.elements
                       if e.centre[1] > ys[0] and (m := re.fullmatch(pattern, norm(e.text))))
        if key == "stat":
            # The small reference value belongs to the criterion bars, left
            # of all three aligned stat readings. Do not use it as an axis.
            groups = {tuple(row for row in cells if abs(row[1]-x) < .04) for _,x,_ in cells}
            candidates = [g for g in groups if len(g) == 3]
            if len(candidates) != 1:
                raise ValueError("ambiguous opening stat column")
            cells = candidates[0]
        if len(cells) != 3:
            raise ValueError(f"ambiguous opening {key} rows")
        columns[key] = cells
    values = columns["stat"]
    if max(r[1] for r in values) >= min(r[1] for r in columns["pct"]):
        raise ValueError("misaligned reading")
    stats = dict(zip(AXES, (r[2] for r in values), strict=True))
    if not all(0 < v <= 3000 for v in stats.values()):
        raise ValueError("invalid final stats")
    # A percent can be a large icon box covering adjacent rows. Check
    # the independent multiset, never infer any stat by inverting a curve.
    spec = produce_master.exam_spec("final", idol=idol)
    mult = spec.score_mults(*stats.values())
    pct = {k: round(v*100) for k, v in mult.items()}
    if sorted((3*n + 1)//2 for _, _, n in columns["pct"]) != sorted(pct.values()):
        raise ValueError("stat and percentage mismatch")
    return stats, pct


def reconcile(state, verified_exam):
    """On a verified resumed final require the same entry, lineage and fresh combat multipliers."""
    if (not verified_exam or verified_exam[0] != "final" or state.week != state.total_weeks
            or state.post_produce or state.dry_run or not state.campaign_origin):
        return None
    found = [r for r in state.weekly_forecasts if r.get("week") == state.total_weeks and r.get("entry_evidence")]
    if len(found) != 1:
        return None
    row, info = found[0], found[0]["entry_evidence"]
    if (not isinstance(info, dict) or row.get("source") != "live" or not isinstance(info.get("source"), str)
            or not all(type(info.get(k)) in (int,float) for k in ("captured","confirmed"))
            or not info["captured"] < info["confirmed"] < row["as_of"]
            or info.get("idol") != state.idol or info.get("origin") != state.campaign_origin
            or row.get("source_run") not in state.campaign_sources or row["as_of"] >= state.started_at
            or info.get("prior") != state.stats or info.get("kind") != "final"
            or state.midterm_result != info.get("midterm")):
        return None
    stats = info.get("observed") or {}
    if (not isinstance(stats, dict) or any(type(stats.get(k)) is not int or not state.stats[k] <= stats[k] <= 3000 for k in AXES)
            or stats != row.get("stats") or stats == state.stats):
        return None
    spec = produce_master.exam_spec("final", idol=state.idol)
    if spec is None:
        return None
    pct = {k: round(v*100) for k,v in spec.score_mults(*(stats[k] for k in AXES)).items()}
    if pct != info.get("combat_pct") or pct != verified_exam[1].get("pct"):
        return None
    state.stats = dict(stats)
    return dict(info)
