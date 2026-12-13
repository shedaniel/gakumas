"""Replay observed weekly transitions. Do not invent rewards between observations."""
from collections import Counter

from gk.agent import produce
from gk.agent.scene import View
from gk.exam import produce_master, produce_pick


def delta(a, b):
    result = {}
    for key in ("stamina", "p_points"):
        if type(a.get(key)) is int and type(b.get(key)) is int and a[key] != b[key]:
            result[key] = b[key] - a[key]
    for key in ("vo", "da", "vi"):
        x,y = (s.get("stats", {}).get(key) for s in (a,b))
        if type(x) is int and type(y) is int and x != y:
            result[key] = y-x
    for key in ("deck", "items", "drinks"):
        if isinstance(a.get(key),list) and isinstance(b.get(key),list):
            x,y = Counter(a[key]),Counter(b[key])
            if x != y:
                result[key] = dict(added=dict(y-x), removed=dict(x-y))
    return result


def rerank(snapshot, scene, event):
    """Re-evaluate an ordinary observed schedule from its preceding checkpoint only."""
    if not snapshot or not scene:
        return None
    state = produce.ProduceState.from_dict(snapshot)
    view = View.parse(scene)
    ws = produce.parse_week_status(view,total_weeks=state.total_weeks,midterm_week=state.midterm_week)
    if (not ws.options or ws.week != event["week"] or ws.exam_option()
            or ws.week in (state.midterm_week+1, state.total_weeks-1)
            or any(o.el.state in ("dim","disabled","selected") for o in ws.options)):
        return None
    state.update_from_week(ws)
    rec = produce_pick.recommend_week_action(
        ws.to_status_dict(state),ws.to_pick_options(),
        consult_threshold=produce.LEGEND_CONSULT_THRESHOLD,
        stamina_floor_ratio=produce.LEGEND_STAMINA_FLOOR_RATIO,
        oikomi_floor_ratio=produce.LEGEND_OIKOMI_FLOOR_RATIO)
    return dict(kind=rec.kind,stat=rec.stat,sp=bool(rec.action.get("sp")))


def replay(runs, evidence, unknown, diverge):
    changes, actions, receipts = [], [], []
    weeks = set()
    previous = None
    pending = None
    tickets = 0
    for run in runs:
        key = run["run_id"]
        checkpoints = {}
        inputs = {}
        scenes = {}
        decisions = {}
        contexts = {}
        full = False
        for row in evidence[key]:
            kind = row["event"]
            if kind == "start":
                full = row.get("mode") == "full"
            if kind == "decision" and row.get("before_dispatch"):
                contexts[row["step"]] = row["before_dispatch"]
            if kind == "decision" and row.get("screen")=="week_schedule" and not row.get("omitted"):
                decisions[row["step"]] = row["scene_ts"]
            if kind == "scene":
                scenes[row["scene"]["ts"]] = row["scene"]["elements"]
            if kind == "input" and row.get("target"):
                inputs.setdefault(row["step"], []).append(row)
            if kind == "checkpoint":
                if row["run_id"] != key or row["snapshot"]["run_id"] != key:
                    raise ValueError("checkpoint run mismatch")
                step = row["step"]
                if not 0 <= step <= len(run["history"]):
                    raise ValueError("checkpoint outside history")
                if step:
                    latest = row.get("latest_event") or {}
                    if any(latest.get(k)!=run["history"][step-1].get(k) for k in ("step","screen","ts")):
                        raise ValueError("checkpoint and recorded step disagree")
                checkpoints[step] = row["snapshot"]
        if not full:
            unknown("no_full_checkpoints",run=key)
        if full and len(run["history"]) not in checkpoints:
            unknown("missing_end_checkpoint",run=key)
        if full and len(run["history"]) in checkpoints:
            end = checkpoints[len(run["history"])]
            if mismatch := delta(end,run):
                diverge("checkpoint_end_state",run=key,delta=mismatch)
        approved = Counter((a["label"], a.get("reason")) for a in run.get("guard_audit",())
                           if a["decision"]=="allow")
        for index,h in enumerate(run["history"],1):
            w = h["week"]
            weeks.add(w)
            loc = dict(run=key, step=h["step"], week=w, ts=h["ts"])
            if full and index not in checkpoints:
                unknown("missing_checkpoint",**loc)
            state = checkpoints.get(index,h)
            if previous is not None:
                if d := delta(previous,state):
                    changes.append(dict(**loc,delta=d,source="checkpoint" if index in checkpoints else "history"))
                if w < previous["week"]:
                    diverge("week_regression",previous=previous["week"],**loc)
                elif w > previous["week"] + 1:
                    unknown("week_gap",previous=previous["week"],**loc)
            previous = state
            tap = h.get("planned_tap")
            if not tap:
                continue
            rec = h.get("recommendation") or {}
            best = rec.get("best") or {}
            action = rec.get("action")
            code = (action.get("kind") if isinstance(action,dict) else action) or best.get("kind")
            pair = tap["label"],tap.get("reason")
            if code in ("retry_final","confirm_final_ticket"):
                retry = (tap["label"],"verified final retry")
                if any(a.get("decision")=="allow" and a.get("reason")==retry[1] and a.get("label")==retry[0]
                       and a.get("payment")==rec.get("payment") and a.get("run_id")==key
                       for a in run.get("guard_audit",())):
                    pair = retry
            guarded = approved[pair] > 0
            if guarded:
                approved[pair] -= 1
            sent = [r for r in inputs.get(index,()) if r["target"].get("text")==pair[0]]
            if len(sent)>1:
                diverge("repeated_input",**loc)
            if sent:
                for r in sent:
                    if r["target"] not in scenes.get(r["scene_ts"],[]) or r["scene_ts"] > r["sent_at"]:
                        diverge("input_scene_mismatch",**loc)
            elif full:
                unknown("unlinked_input",**loc)
            if not guarded:
                unknown("unverified_guard",**loc)
            actions.append(dict(**loc,screen=h["screen"],action=code,guarded=guarded,linked=bool(sent)))
            if not guarded or (full and not sent):
                continue
            if h["screen"]=="week_schedule" and isinstance(action,dict):
                if rec.get("ranked") and rec.get("kind")!="confirm_selected":
                    t = decisions.get(index)
                    try:
                        predicted = rerank(checkpoints.get(index-1),
                                           dict(ts=t,elements=scenes[t]) if t in scenes else None,h)
                    except (ValueError,TypeError,KeyError,RuntimeError):
                        predicted = None
                    if predicted is None:
                        unknown("no_ordinary_schedule_replay",**loc)
                    else:
                        actions[-1]["reranked"] = predicted
                        recorded = dict(kind=code,stat=action.get("stat"),sp=bool(action.get("sp")))
                        if predicted!=recorded:
                            diverge("schedule_choice_changed",expected=predicted,observed=recorded,**loc)
                slot = produce_master.week_schedule(w)
                step = {"lesson":"legend_lesson","class":"school","outing":"activity"}.get(code,code)
                if not slot or not step:
                    unknown("unresolved_schedule",**loc)
                elif step!="rest" and step not in slot["steps"]:
                    diverge("action_outside_week",action=code,steps=slot["steps"],**loc)
            if code == "confirm_final_ticket":
                tickets += 1
                receipts.append(dict(**loc,kind=code,payment=rec.get("payment")))
                if tickets>1:
                    diverge("multiple_retry_confirmations",**loc)
            if code == "confirm_card" and not rec.get("legend"):
                name = rec.get("pick")
                before = contexts.get(index,{}).get("deck") or h.get("offer_deck") or checkpoints.get(index-1,{}).get("deck")
                after = checkpoints.get(index,{}).get("deck")
                if name and before and after:
                    s = produce.ProduceState(run_id="replay",idol=run["idol"],plan=run.get("plan"),deck=list(before))
                    s.add_card(name)
                    difference = delta({"deck":s.deck},{"deck":after})
                    receipts.append(dict(**loc,kind="card",target=name,matched=not difference))
                    if difference:
                        diverge("card_checkpoint",target=name,delta=difference,**loc)
                else:
                    unknown("card_receipt_without_decks",**loc)
            if code == "confirm_exchange":
                link = next((e for e in run["history"][index:] if e.get("p_points") != h["p_points"]
                             or e.get("planned_tap")),None)
                cost = best.get("price")
                if link and type(cost) is int and link.get("p_points")!=h["p_points"]:
                    expected = h["p_points"]-cost
                    receipts.append(dict(**loc,kind=code,target=best.get("target"),expected=expected,
                                         observed=link["p_points"]))
                    if link["p_points"] != expected:
                        diverge("exchange_balance",expected=expected,observed=link["p_points"],**loc)
                else:
                    unknown("unobserved_exchange",**loc)
            if code == "confirm_customize":
                if pending:
                    unknown("training_confirmation_without_receipt",**pending["loc"])
                pending = dict(loc=loc,target=best.get("target"),cost=best.get("cost"),before=h["p_points"])
            if code == "ack_custom_receipt":
                if not pending or type(pending["cost"]) is not int:
                    unknown("orphan_training_receipt",**loc)
                    continue
                expected = pending["before"]-pending["cost"]
                receipts.append(dict(**loc,kind=code,target=best.get("target"),expected=expected,
                                     observed=best.get("balance"),confirmation=pending["loc"]))
                if (best.get("target")!=pending["target"] or best.get("cost")!=pending["cost"]
                        or best.get("balance")!=expected or h["p_points"]!=expected):
                    diverge("training_receipt",expected=expected,observed=best.get("balance"),**loc)
                pending = None
        if previous and (d := delta(previous,run)):
            changes.append(dict(run=key,week=run["week"],source="end",delta=d))
        previous = run
    if pending:
        unknown("training_confirmation_without_receipt",**pending["loc"])
    return dict(weeks=sorted(weeks),changes=changes,actions=actions,receipts=receipts)
