"""Bind a post-midterm activity to the currently observed schedule controls."""
from gk.agent import growth, weekly
from gk.agent.scene import norm
from gk.exam import produce_master, produce_pick

KINDS = {"outing", "allowance", "rest"}


def recognize(state, ws):
    """Only the activity menu after a passing midterm can correct the stale week."""
    mid = state.midterm_week
    kinds = {o.kind for o in ws.options}
    if (state.difficulty != "legend" or state.week not in (mid, mid + 1)
            or not weekly._valid_result(state.midterm_result)
            or ws.week not in (None, mid, mid + 1)
            or not kinds <= KINDS
            or not (kinds or state.activity_selection)
            or set((produce_master.week_schedule(mid + 1) or {}).get("steps", [])) != {"activity", "allowance"}):
        return False
    ws.week = mid + 1
    ws.phase = "final"
    ws.weeks_remaining = ws.weeks_to_exam = state.total_weeks - ws.week
    ws.next_is_exam = ws.next_is_oikomi = False
    return True


def plan(state, ws, view, result, *, deals=32, **settings):
    """Rank once on the complete menu. Wait for the chosen control to reappear."""
    intent = state.activity_selection

    def wait(reason):
        result["recommendation"] = {"kind": "wait_activity", "reason": reason,
                                    "activity": intent and intent["kind"],
                                    "ranked": intent["ranked"] if intent else []}

    tiles = {o.kind: o for o in ws.options}
    if len(tiles) != len(ws.options):
        return wait("ambiguous activity controls")
    active = {k: o for k, o in tiles.items() if o.el.state not in ("dim", "disabled")
              and (k != "rest" or state.rests_left() > 0)}
    badges = [e for e in view.elements if norm(e.text) in ("SELECT", "SELEC", "選択中")]
    selected = {k for k, o in active.items() if o.el.state == "selected"}
    for badge in badges:
        aligned = {k for k, o in active.items() if o.box[0] <= badge.centre[0] <= o.box[0] + o.box[2]
                   and o.el.centre[1] <= badge.centre[1]}
        if len(aligned) != 1:
            return wait("waiting for selected activity label")
        selected.update(aligned)
    if intent:
        kind = intent["kind"]
        opt = active.get(kind)
        if (intent["confirmed"] or view.ts <= intent["ts"] or not opt or norm(opt.label) != intent["label"]
                or selected - {kind} or len(badges) > 1):
            return wait("waiting for the chosen activity on a fresh schedule")
        rec = {"kind": "confirm_selected", "activity": kind, "ranked": intent["ranked"],
               "reason": "confirm previously chosen activity", "action": opt.to_pick_dict()}
    else:
        expected = {"outing", "allowance"}
        cur_hp = ws.stamina if ws.stamina is not None else state.stamina
        max_hp = ws.max_stamina if ws.max_stamina is not None else state.max_stamina
        full_stamina = cur_hp is not None and max_hp is not None and cur_hp >= max_hp
        if state.rests_left() > 0 and not full_stamina:
            expected.add("rest")
        if not expected <= tiles.keys() or not active:
            return wait("waiting for complete post-midterm menu")
        status = ws.to_status_dict(state)
        status["stats"] = dict(state.stats)
        if state.terminal_version:
            if growth.incomplete_schedule_hud(view, state, ws):
                return wait("incomplete week_schedule HUD")
            from gk.agent import terminal
            try:
                choice, result["parsed"]["terminal"] = terminal.activity(
                    state, [o.to_pick_dict() for o in active.values()], deals)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                return wait(f"campaign activity unavailable: {exc}")
        else:
            choice = produce_pick.recommend_week_action(status, [o.to_pick_dict() for o in active.values()], **settings)
        opt = active.get(choice.kind)
        if not opt or selected - {choice.kind} or len(badges) > 1:
            return wait("selection disagrees with calculated activity")
        rec = {"kind": "confirm_selected" if selected else choice.kind, "activity": choice.kind,
               "reason": choice.reason, "score": choice.score, "action": opt.to_pick_dict(),
               "ranked": [dict(kind=r.kind, stat=r.stat, sp=r.sp, score=r.score, reason=r.reason)
                          for r in choice.ranked]}
    result["recommendation"] = rec
    result["planned_tap"] = {"label": opt.label, "point": list(opt.point), "reason": rec["reason"]}


def sent(state, rec, ts):
    """Only a dispatched selection can bind the next observation."""
    state.activity_selection = dict(kind=rec["activity"], label=norm(rec["action"]["label"]),
                                    ranked=rec["ranked"], ts=ts, confirmed=rec["kind"] == "confirm_selected")
