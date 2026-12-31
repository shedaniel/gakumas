"""Farm-mode argument checks and transport to the portable decision engine."""
import json

from gk.exam import _rust


def settings(args, saved=None):
    """Use explicitly supplied arguments, before Run fills in defaults."""
    mode = args.get("mode", "normal" if saved is None else saved.get("run_mode", "normal"))
    if mode not in ("normal", "farm"):
        raise ValueError("invalid produce-play mode")
    if saved is not None and mode != saved.get("run_mode", "normal"):
        raise ValueError("mode conflicts with saved campaign")
    supplied = args.get("farm_policy", "")
    stored = saved.get("farm_policy") if saved is not None else None
    if mode == "normal":
        if supplied or stored is not None:
            raise ValueError("farm_policy requires mode=farm")
        return mode, None
    if saved is not None and not isinstance(stored, dict):
        raise ValueError("missing saved farm_policy")
    if not supplied and stored is None:
        raise ValueError("mode=farm requires farm_policy")
    validate = _rust.load().farm_validate_policy
    policy = validate(supplied or json.dumps(stored))
    if stored is not None and supplied and policy != validate(json.dumps(stored)):
        raise ValueError("farm_policy conflicts with saved campaign")
    return mode, policy


def memory_mode(state, requested):
    if getattr(state, "run_mode", "normal") == "farm":
        return "finish"
    return requested


def decide(state, kind, choices):
    if getattr(state, "run_mode", "normal") != "farm":
        return None
    snapshot = dict(week=state.week, acquired=state.acquired_cards, deck=state.deck,
                    pass_estimate=state.pass_estimate, stamina=state.stamina, p_points=state.p_points)
    decision = _rust.load().farm_decide(kind, json.dumps(state.farm_policy), json.dumps(snapshot),
                                        json.dumps(choices))
    if decision["kind"] == "defer":
        return None
    return dict(skipped=True, farm_rule=decision["rule"], choices=choices,
                best_index=decision["index"], ranked=[])


def refresh(state, row):
    """A grade-constrained run needs both a measured pass rate and grade evidence."""
    if getattr(state, "run_mode", "normal") != "farm":
        return
    count, passes = row.get("seeds_evaluated"), row.get("passes")
    floor = state.farm_policy.get("min_final_grade")
    state.pass_estimate = None
    if (count and passes is not None and 0 <= passes <= count
            and (floor is None or row.get("mean_grade", -1) >= floor)):
        state.pass_estimate = passes / count
