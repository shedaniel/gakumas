"""Compare a recorded battle with today's engine, before applying each HUD correction."""
from collections import Counter

from gk.exam import traces, sim
from gk.exam.effects import Draw


def conditioned_draw(rows, cfg, index):
    """Diagnostic only. Reorder one verified draw, keeping effects, RNG and all other moves intact."""
    old, current = rows[index-1:index+1]
    played = traces.played(old,current)
    if (old["turn"]!=current["turn"] or current.get("prev_landed") is not True
            or old.get("hand_partial") or current.get("hand_partial")
            or any(h.get("hand_count",len(h["hand"])) != len(h["hand"]) for h in (old,current))
            or played != old["play"] or old["hand"].count(played)!=1):
        return None
    retained = Counter(old["hand"])
    retained.subtract([played])
    new = Counter(current["hand"])
    candidates = list((new-retained).elements())
    if retained-new or len(candidates)!=1 or retained[candidates[0]]:
        return None
    wanted, = candidates
    applied = []
    result = {}

    def force(i,s,act,event):
        if (i!=index-1 or act is None or act<0 or s.known or s.repeat or not sim.playable(s,act)
                or [s.cards[j].name for j in s.hand]!=old["hand"]
                or [e.n for e in s.cards[act].effects if isinstance(e,Draw)] != [1]):
            return
        deck = list(s.deck)
        found = [j for j in deck if s.cards[j].name == wanted]
        if len(found)!=1 or deck[-1]==found[0]:
            return
        deck.remove(found[0])
        s.deck = [*deck,found[0]]
        applied.append(wanted)

    def check(i,s):
        if i == index and applied and Counter(s.cards[j].name for j in s.hand)==new:
            result.update(card=wanted,score=s.score,hp=s.stamina,genki=s.genki)
    try:
        traces.run(rows[:index+1], cfg, follow=True, before_sync=check, on_play=force,
                   upto=index, strict_draws=True)
    except ValueError:  # No counterfactual through a repaired or ambiguous draw.
        return None
    return result or None


def replay(path, cfg, owner, unknown, diverge):
    rows, marks = traces.read_file(path)
    out = dict(file=path.name, moves=len(rows), observations=[], resumes=sum(
        mark["kind"] == "resume" for mark in marks))
    if not rows or not cfg:
        unknown("no_configuration_or_moves", file=path.name)
        return out
    cfg = traces.compiled(cfg)
    out.update(stage=cfg.get("stage_key"), first_ts=rows[0]["t"], partial_rules=cfg["rules"]["partial"])
    if out["partial_rules"]:
        unknown("incomplete_rules", file=path.name)
    if rows[0]["turn"] > 1:
        unknown("resumed_opening", file=path.name, turn=rows[0]["turn"])
    if not (cfg.get("deck_read") or {}).get("complete"):
        unknown("unverified_opening_deck", file=path.name)
    # Follow the actual recorded hand and choices. The first pass reanchors
    # after each observation. A second pass below leaves the resources alone.
    observations = out["observations"]
    prior_scores = []
    resumed = {mark["at"] for mark in marks if mark["kind"] == "resume"}

    def before(i, state):
        row = rows[i]
        raw = row["hud"]
        expected = dict(hp=state.stamina, genki=state.genki, score=state.score)
        observed = {k:raw.get(k) for k in expected}
        for name, (key, field) in traces.STATUS.items():
            status = (row.get("statuses") or {}).get(name)
            if status is not None and (value := traces.read_value(status, field)) is not None:
                expected[name] = traces.status_value(state, key)
                observed[name] = value
        unavailable = [k for k,v in observed.items() if v is None]
        reasons = []
        if i == 0 and row["turn"] > 1:
            reasons.append("first_observation_seeds_mirror")
        if i in resumed or (i and owner(row["t"]) != owner(rows[i-1]["t"])):
            reasons.append("interrupted")
        if i and row["turn"] not in (rows[i-1]["turn"], rows[i-1]["turn"]+1):
            reasons.append("turn_gap")
        if not 1 <= row["turn"] <= state.max_turns or (
                row.get("turns_left") and row["turn"] + row["turns_left"] - 1 < len(cfg["turns"])):
            reasons.append("conflicting_dial")
        if i and traces.played(rows[i-1],row) is None:
            reasons.append("unverified_play")
        if observed["score"] is not None:
            if prior_scores and observed["score"] < max(prior_scores):
                reasons.append("score_decrease")
            prior_scores.append(observed["score"])
        if observed["hp"] is not None and not 0 <= observed["hp"] <= state.max_stamina:
            reasons.append("hp_outside_replay_cap")
        if row.get("hand_partial"):
            reasons.append("partial_hand")
        accessible = Counter(state.cards[j].name for j in state.hand + state.deck)
        deficit = Counter(row["hand"]) - accessible
        if deficit:
            # Mirror may correct a temporary upgrade or pull a name from
            # another zone. Subsequent replay is conditional on that repair.
            unknown("draw_pool_repair", file=path.name, move=i+1, names=dict(deficit))
        diff = {k:expected[k]-v for k,v in observed.items() if v is not None and expected[k]!=v}
        observations.append(dict(move=i+1, run=owner(row["t"]), ts=row["t"], turn=row["turn"],
                                 prior_play=traces.played(rows[i-1],row) if i else None,
                                 intended=row["play"], expected=expected, observed=observed,
                                 simulated_hand=[state.cards[j].name for j in state.hand],
                                 observed_hand=row["hand"],
                                 missing=unavailable, unknown=reasons, delta=diff))

    events = traces.run(rows, cfg, follow=True, before_sync=before)
    plays = [e for e in events if e["at"]=="play"]
    for i,(ev,obs) in enumerate(zip(plays,observations,strict=True)):
        obs.update(applied=ev["card"], legal=ev["ok"], immediate_score=ev["engine"])
        loc = dict(file=path.name, move=i+1, turn=obs["turn"], ts=obs["ts"])
        if not ev["card"] or not ev["ok"]:
            unknown("play_not_resolved" if not ev["card"] else "replay_illegal", **loc)
            if i+1 < len(observations):
                observations[i+1]["unknown"].append("prior_action_unresolved")
        if obs["missing"]:
            unknown("hud_fields_missing", fields=obs["missing"], **loc)
        if obs["unknown"]:
            unknown("unverified_transition", reasons=obs["unknown"], **loc)
        elif obs["delta"]:
            kind = "before_hud_correction"
            if i and not observations[i-1]["unknown"] and rows[i-1]["turn"]==rows[i]["turn"] and Counter(obs["simulated_hand"])!=Counter(obs["observed_hand"]):
                try:
                    draw = conditioned_draw(rows, cfg, i)
                except (ValueError,IndexError,KeyError):
                    draw = None
                if draw:
                    obs["observed_draw"] = draw
                    if all(k in draw for k in obs["delta"]) and all(
                            v is None or k not in draw or v==draw[k] for k,v in obs["observed"].items()):
                        kind = "explained_by_observed_draw"
                else:
                    unknown("unresolved_hand_change", **loc)
            diverge(kind, prior_play=obs["prior_play"], delta=obs["delta"],
                    expected=obs["expected"], observed=obs["observed"],
                    observed_draw=obs.get("observed_draw"), **loc)
    end = traces.final_mark(marks)
    out["follow_end"] = events[-1]
    out["free_end"] = traces.run(rows, cfg)[-1]
    if not end:
        unknown("missing_final_mark",file=path.name)
    elif cfg.get("is_lesson"):
        # The controller's lesson result score may itself be the mirror.
        out["lesson_result"] = end.get("result")
        out["lesson_mirror"] = end.get("mirror")
    else:
        out["ranking"] = {k:end.get(k) for k in ("score","rank","rivals")}
        if type(end.get("score")) is not int:
            unknown("ranking_score_unread", file=path.name)
        elif events[-1]["done"] and not observations[-1]["unknown"] and events[-1]["engine"] != end["score"]:
            diverge("final_score",file=path.name, ts=end["t"], expected=events[-1]["engine"],observed=end["score"])
    return out
