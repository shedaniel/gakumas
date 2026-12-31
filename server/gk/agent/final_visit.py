"""Guard the one W17 venue selection across desktop frames."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gk.agent.growth import corroborated_stats
from gk.agent.scene import View, norm
from gk.config import runs_dir
from gk.exam import _rust, master, produce_master, rulelang

if TYPE_CHECKING:
    from gk.agent.produce import ProduceState, WeekStatus

VENUES = {"consult", "special_guidance"}
LABELS = {"相談": "consult", "特別指導": "special_guidance", "休む": "rest"}
_W17_BASE_DEALS = 64
_W17_ADAPTIVE_MAX_DEALS = 128
_W17_ADAPTIVE_Z = 1.28
_W17_ADAPTIVE_EVPI_EVAL = 20.0


def _active_supports_for_state(st: ProduceState) -> list[Any]:
    setup = getattr(st, "terminal_setup", None)
    if not isinstance(setup, dict) and getattr(st, "campaign_origin", None):
        try:
            from gk.agent import terminal

            setup = terminal.setup_for(st)
        except Exception:
            setup = None
    if not isinstance(setup, dict):
        return []
    supports = [s for s in (setup.get("supports") or ()) if s is not None]
    rental = setup.get("rental_support")
    if rental is not None:
        supports.append(rental)
    return supports


def is_noop_pre_exam_rest(
    st: ProduceState,
    *,
    week: int | None = None,
    stamina: int | None = None,
    max_stamina: int | None = None,
) -> bool:
    """Schedule-driven check for whether resting is a no-op before the next exam."""
    eff_week = st.week if week is None else week
    eff_stamina = st.stamina if stamina is None else stamina
    eff_max_stamina = st.max_stamina if max_stamina is None else max_stamina
    if eff_week is None or eff_stamina is None or eff_max_stamina is None or eff_max_stamina <= 0:
        return False
    has_trigger = produce_master.has_rest_trigger(
        supports=_active_supports_for_state(st),
        items=getattr(st, "items", ()) or (),
    )
    return produce_master.is_noop_pre_exam_rest(
        eff_week,
        eff_stamina,
        eff_max_stamina,
        has_rest_trigger=has_trigger,
    )


def indexed_forecast(st, rest_available, deals):
    """Use the terminal evaluator's per-copy receipts and paired grade samples."""
    import math
    import statistics
    from gk.agent import farm, terminal

    kinds = ["save", "consult", "special_guidance"]
    choices = [{"kind": "save"}, {"kind": "activity", "name": "consult"},
               {"kind": "activity", "name": "training"}]
    if rest_available and not is_noop_pre_exam_rest(st):
        recovery = produce_master.load_hajime_legend()["scenario"]["settings"]["refresh_stamina_recovery_permil"]
        if recovery <= 0:
            raise ValueError("unknown rest recovery")
        kinds.append("rest")
        choices.append({"kind": "event", "hp": st.max_stamina * recovery // 1000})
    count = max(_W17_BASE_DEALS, int(deals)) if getattr(st, "terminal_version", 0) > 0 else max(64, int(deals))
    with terminal.effort_floor("balanced"), terminal._adaptive_refinement(
        choices,
        count,
        max_deals=_W17_ADAPTIVE_MAX_DEALS,
        z=_W17_ADAPTIVE_Z,
        evpi_eval=_W17_ADAPTIVE_EVPI_EVAL,
    ):
        report = terminal.evaluate(st, choices, count)
    rows = report["ranked"]
    if (sorted(r["index"] for r in rows) != list(range(len(kinds))) or
            any(len(r.get("grades") or ()) < 2 for r in rows) or
            any(not math.isfinite(float(g)) for r in rows for g in r["grades"]) or
            any("mean_grade" in r and not math.isfinite(float(r["mean_grade"])) for r in rows)):
        raise ValueError("incomplete venue comparison")
    # The unchanged reference is a measurement, not a selectable venue.
    ranked = sorted(
        (row for row in rows if row["index"] != 0),
        key=lambda row: (
            bool(row.get("eliminated")),
            -len(row["grades"]),
            -float(row["mean_grade"] if "mean_grade" in row else statistics.mean(row["grades"])),
        ),
    )
    winner, *others = ranked
    if winner.get("eliminated"):
        raise ValueError("incomplete venue comparison")
    farm.refresh(st, winner)
    margins = []
    for row in others:
        paired = min(len(winner["grades"]), len(row["grades"]))
        differences = [a - b for a, b in zip(winner["grades"][:paired], row["grades"][:paired], strict=True)]
        margins.append((statistics.mean(differences), statistics.stdev(differences) / math.sqrt(paired)))
    return {"winner": kinds[winner["index"]],
            "margin": margins[0][0], "margin_se": margins[0][1], "deals": len(winner["grades"]),
            "ranked": [dict(row, kind=kinds[row["index"]]) for row in rows],
            "seeds": report["seeds"][:len(winner["grades"])]}


def forecast(st: ProduceState, rest_available: bool, deals: int, *, seed: int = 12180000) -> dict:
    if problem := produce_master.stale(produce_master.load_hajime_legend()):
        raise ValueError(problem)
    if st.terminal_version:
        return indexed_forecast(st, rest_available, deals)
    model = _rust.resolve_policy_model(None, all_plans=True)
    if model is None:
        raise ValueError("missing rollout model")
    from gk.agent.terminal import custom_slots

    obs = {
        "custom_slots": custom_slots(st),
        # The previous extension still requires the name-keyed field.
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


def _recover_prior_pick(st: ProduceState) -> str | None:
    """Restore a single unconfirmed W17 first-tap pick from the paused run chain."""
    if not st.campaign_parent or st.final_visit_confirmed:
        return None
    data = st.run_data_dir or master.master_dir().parent
    seen: set[str] = set()
    for src in (st.campaign_parent, *reversed(st.campaign_sources)):
        if not src or src in seen or Path(src).name != src:
            continue
        seen.add(src)
        path = runs_dir(data) / f"{src}.json"
        if not path.is_file():
            continue
        raw = json.loads(path.read_text())
        if (raw.get("idol") != st.idol or raw.get("dry_run")
                or (raw.get("campaign_origin") or raw.get("run_id")) != st.campaign_origin):
            continue
        for h in reversed(raw.get("history") or ()):
            tap = h.get("planned_tap")
            if not tap:
                continue
            rec = h.get("recommendation") or {}
            kind = rec.get("kind")
            if (h.get("week") == st.week and h.get("screen") == "week_schedule"
                    and not h.get("dry_run") and kind in (VENUES | {"rest"})
                    and (rec.get("action") or {}).get("kind") == kind
                    and LABELS.get(norm(tap.get("label") or "").replace("别", "別")) == kind):
                return kind
            return None
    return None


def plan(v: View, st: ProduceState, ws: WeekStatus, report: dict[str, Any], deals: int) -> None:
    """Bind a forecast only to today's visible tile. Never reselect on a settling frame."""
    def hold(reason: str) -> None:
        report["recommendation"] = {"kind": "wait_visit", "reason": reason}

    if ws.week != st.week or st.week != st.total_weeks - 1 or ws.phase != "final":
        return hold("unverified final visit week")
    if st.final_visit_confirmed:
        return hold("waiting for confirmed visit to open")

    required_fn = "produce_terminal" if getattr(st, "terminal_version", 0) else "produce_final_visit"
    if not hasattr(_rust.load(), required_fn):
        return hold("final visit requires updated gk-py")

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
    elif (VENUES & active.keys()) and is_noop_pre_exam_rest(
        st,
        week=ws.week,
        stamina=ws.stamina,
        max_stamina=ws.max_stamina,
    ):
        active.pop("rest", None)
    badges = []
    for e in v.elements:
        if norm(e.text) not in ("SELECT", "SELEC", "SELEC1", "選択中"):
            continue
        if not any(abs(e.centre[0] - b.centre[0]) <= 0.04 and abs(e.centre[1] - b.centre[1]) <= 0.04 for b in badges):
            badges.append(e)
    selected = {k for k, o in tiles.items() if o.el.state == "selected"}
    if badges:
        badge = badges[0]
        matches = {
            k for k, o in active.items()
            if (
                (o.box[0] < badge.box[0] + badge.box[2] and badge.box[0] < o.box[0] + o.box[2])
                or abs(badge.centre[0] - o.point[0]) <= max(o.box[2], badge.box[2]) / 2 + 0.02
            )
            and 0 <= badge.centre[1] - o.point[1] <= max(0.14, 4 * max(o.box[3], badge.box[3]))
        }
        if len(badges) != 1 or len(matches) != 1 or (selected and selected != matches):
            return hold("unverified schedule badge")
        selected = matches

    if selected and len(selected) == 1 and not st.final_visit_pick and not st.final_visit_confirmed:
        st.final_visit_pick = _recover_prior_pick(st)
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
