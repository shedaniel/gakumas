"""Guard the one W17 venue selection across desktop frames."""
from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from gk.agent.scene import View, norm
from gk.exam import _rust, master, produce_master, rulelang

if TYPE_CHECKING:
    from gk.agent.produce import ProduceState, WeekStatus

VENUES = {"consult", "special_guidance"}
LABELS = {"相談": "consult", "特別指導": "special_guidance", "休む": "rest"}


def corroborated_stats(view, st, ws):
    """A missed parsed column must still show its exact prior value above the correct growth rate."""
    from gk.agent import growth

    if ws.stats == st.stats:
        return True
    if not st.terminal_version or not growth.validated(st.growth_reading, st.idol):
        return False
    rates = sorted([e for e in view.elements if "%" in e.text], key=lambda e: e.centre[0])
    if len(rates) != 3:
        return False
    for key, rate in zip(growth.AXES, rates):
        if norm(rate.text) != str(st.growth_reading["growth_pct"][key]) + "%":
            return False
        if ws.stats.get(key) is not None:
            if ws.stats[key] != st.stats[key]:
                return False
            continue
        hits = [e for e in view.all("text") if norm(e.text).isdigit()
                and rate.box[0] <= e.centre[0] <= rate.box[0]+rate.box[2]
                and 0 < rate.centre[1]-e.centre[1] < 3*e.box[3]]
        if len(hits) != 1 or norm(hits[0].text) != str(st.stats.get(key)):
            return False
    return True


def indexed_forecast(st, rest_available, deals):
    """Use the terminal evaluator's per-copy receipts and paired grade samples."""
    import math
    import statistics
    from gk.agent import terminal

    kinds = ["save", "consult", "special_guidance"]
    choices = [{"kind": "save"}, {"kind": "activity", "name": "consult"},
               {"kind": "activity", "name": "training"}]
    if rest_available:
        recovery = produce_master.load_hajime_legend()["scenario"]["settings"]["refresh_stamina_recovery_permil"]
        if recovery <= 0:
            raise ValueError("unknown rest recovery")
        kinds.append("rest")
        choices.append({"kind": "event", "hp": st.max_stamina * recovery // 1000})
    count = max(64, deals)
    report = terminal.evaluate(st, choices, count)
    rows = report["ranked"]
    if (sorted(r["index"] for r in rows) != list(range(len(kinds))) or
            any(len(r["grades"]) != count for r in rows)):
        raise ValueError("incomplete venue comparison")
    # The unchanged reference is a measurement, not a selectable venue.
    ranked = sorted((row for row in rows if row["index"] != 0),
                    key=lambda row: -sum(row["grades"]))
    winner, *others = ranked
    margins = []
    for row in others:
        differences = [a-b for a,b in zip(winner["grades"], row["grades"], strict=True)]
        margins.append((statistics.mean(differences), statistics.stdev(differences) / math.sqrt(count)))
    return {"winner": kinds[winner["index"]],
            "margin": margins[0][0], "margin_se": margins[0][1], "deals": count,
            "ranked": [dict(row, kind=kinds[row["index"]]) for row in rows],
            "seeds": report["seeds"]}


def forecast(st: ProduceState, rest_available: bool, deals: int, *, seed: int = 12180000) -> dict:
    if problem := produce_master.stale(produce_master.load_hajime_legend()):
        raise ValueError(problem)
    if st.terminal_version:
        return indexed_forecast(st, rest_available, deals)
    model = _rust.resolve_policy_model(None, all_plans=True)
    if model is None:
        raise ValueError("missing rollout model")
    obs = {
        "idol": st.idol, "stats": st.stats, "stamina": st.stamina, "max_stamina": st.max_stamina,
        "p_points": st.p_points, "deck": st.deck, "drinks": st.drinks, "items": st.items,
        "challenge_items": st.challenge_items(), "challenge_triggers": st.challenge_triggers,
        "custom_picks": {k: record.get("pick_counts") for k, record in st.custom_cards.items()},
        "upgrade_count": st.consult_upgrade_count, "delete_count": st.consult_delete_count,
        "rest_available": rest_available,
    }
    return _rust.load().produce_final_visit(
        str(master.master_dir()), str(rulelang.rules_dir()), json.dumps(obs, ensure_ascii=False),
        deals=deals, seed=seed, model=model,
    )


def plan(v: View, st: ProduceState, ws: WeekStatus, report: dict[str, Any], deals: int) -> None:
    """Bind a forecast only to today's visible tile. Never reselect on a settling frame."""
    def hold(reason: str) -> None:
        report["recommendation"] = {"kind": "wait_visit", "reason": reason}

    if ws.week != 17 or st.week != 17 or ws.phase != "final":
        return hold("unverified final visit week")
    if st.final_visit_confirmed:
        return hold("waiting for confirmed visit to open")

    if not hasattr(_rust.load(), "produce_final_visit"):
        return hold("W17 requires updated gk-py")

    tiles = {}
    for opt in ws.options:
        x, y, w, h = opt.box
        if (opt.kind != LABELS.get(norm(opt.el.text).replace("别", "別"))
                or opt.kind in tiles or not (0 <= x < x + w <= 1 and 0 <= y < y + h <= 1)):
            return hold("ambiguous final visit labels")
        for other in tiles.values():
            a, b, c, d = other.box
            if x < a + c and a < x + w and y < b + d and b < y + h:
                return hold("overlapping schedule targets")
        tiles[opt.kind] = opt
    active = {k: o for k, o in tiles.items() if o.el.state != "dim"}
    if not st.rests_left() or (ws.stamina is not None and ws.stamina == ws.max_stamina):
        active.pop("rest", None)
    badges = [e for e in v.elements if norm(e.text) in ("SELECT", "SELEC", "選択中")]
    selected = {k for k, o in tiles.items() if o.el.state == "selected"}
    if badges:
        badge = badges[0]
        matches = {k for k, o in active.items() if o.box[0] <= badge.centre[0] <= o.box[0] + o.box[2]
                   and 0 <= badge.centre[1] - o.point[1] <= 4 * max(o.box[3], badge.box[3])}
        if len(badges) != 1 or badge.state == "dim" or len(matches) != 1 or (selected and selected != matches):
            return hold("unverified schedule badge")
        selected = matches

    if st.final_visit_pick or selected:
        if not st.final_visit_pick or selected != {st.final_visit_pick} or st.final_visit_pick not in active:
            return hold("waiting for matching venue selection")
        opt = active[st.final_visit_pick]
        st.final_visit_confirmed = True
        st.note_rest(opt.kind)
        reason = f"confirm schedule action ({opt.label}, 2nd tap)"
        report["recommendation"] = {"kind": "confirm_selected", "action": opt.to_pick_dict(), "reason": reason}
    else:
        if not VENUES.issubset(tiles) or not (VENUES & active.keys()):
            return hold("missing final visit anchor")
        if len(active) == 1:
            opt = next(iter(active.values()))
            reason = "only enabled schedule tile"
            report["recommendation"] = {"kind": opt.kind, "action": opt.to_pick_dict(), "reason": reason}
        else:
            if (not VENUES.issubset(active) or ws.p_points is None or ws.stamina is None
                    or ws.max_stamina is None or not corroborated_stats(v, st, ws) or st.stats_suspect):
                return hold("incomplete final visit evidence")
            try:
                result = forecast(st, "rest" in active, deals)
            except (ValueError, TypeError, AttributeError, OSError, RuntimeError) as exc:
                return hold(f"final visit forecast unavailable ({exc})")
            winner = result["winner"]
            if winner not in active or os.getenv("GK_W17_FORECAST") != "1":
                hold("uncertain final visit" if winner is None else "final visit forecast only")
                report["recommendation"].update(result)
                return
            opt = active[winner]
            reason = f"paired final evaluation lead {result['margin']:+.1f} ± {result['margin_se']:.1f} SE"
            report["recommendation"] = {**result, "kind": winner, "action": opt.to_pick_dict(), "reason": reason}
        st.final_visit_pick = opt.kind
    report["planned_tap"] = {"label": opt.el.text, "point": list(opt.el.centre), "reason": reason}
