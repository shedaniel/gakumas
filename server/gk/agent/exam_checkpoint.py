"""Verify linked Produce exam actions. Only a strict draw replay can replace a pile scan."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from gk.agent import pile_scan
from gk.config import runs_dir
from gk.exam import resolve, sim, traces


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def keys(names):
    return [resolve.card_key(n) for n in names]


def opening(cfg, spec):
    report = cfg["deck_read"]
    zones = report["zones"]
    sizes = {z: len(zones[z]) for z in pile_scan.ZONES}
    deck = [n for z in pile_scan.ZONES for n in zones[z]]
    require(cfg["from_turn"] == 1 and report["opening"] and report["turn_at_scan"] == 1
            and report["source"] == "piles" and report["complete"] and report["stop"] == "repeat"
            and report["counts"] == report["observed"] == sizes
            and report["observed_count"] == report["tab_count"] == len(deck)
            and deck == cfg["deck"] and Counter(keys(deck)) == Counter(keys(spec["deck"])),
            "unverified opening inventory")
    require(isinstance(cfg["items"], list) and isinstance(cfg["custom"], dict)
            and not cfg["rules"]["partial"] and cfg["reference"]["kind"] == spec["kind"]
            and len(cfg["turns"]) == spec["turns"] and not cfg.get("is_lesson"),
            "incomplete or different stage rules")
    records = [(r["name"], r["record"], r["slot"]) for r in cfg.get("custom_instances", {}).values()]
    receipts = [(name, r["variant"], r["slot"]) for name, r in spec.get("custom_receipts", {}).items()]
    require(len(records) == len(receipts) and all(r in receipts for r in records),
            "changed training receipts")
    challenge = cfg.get("challenge") or {}
    require(challenge.get("items", []) == spec.get("challenge_items", [])
            and challenge.get("counts", {}) == spec.get("challenge_triggers", {}),
            "different Challenge effects")


def validate_hud(before, hud, cfg, verified):
    kind, schedule, left = verified
    now = len(cfg["turns"]) - left + 1
    require(1 < now <= len(cfg["turns"]) and kind == cfg["reference"]["kind"]
            and schedule.get("current") in (None, now) and hud["turns_left"] == left,
            "exam turn not verified")
    for read in (before, hud):
        require(read and read.get("skip") and not read.get("select") and read.get("exact_slots")
                and read.get("hand") and not read.get("lesson_dial") and not read.get("hand_partial"),
                "incomplete current hand")
    require(all(before.get(k) is not None and before[k] == hud.get(k)
                for k in ("hp", "score", "genki", "turns_left", "type", "mult"))
            and cfg["turns"][now-1] == hud["type"]
            and round(cfg["mults"][hud["type"]] * 100) == hud["mult"]
            and all(cfg["turns"][now+k-1] == v for k, v in schedule["later"].items())
            and all(round(cfg["mults"][k] * 100) == v for k, v in schedule["pct"].items()),
            "current exam observations disagree")
    def slots(read):
        return [(resolve.card_key(n), round(x/12)) for n, x in read["hand"]]
    require(slots(before) == slots(hud), "current hand changed")
    return now


def verify_history(cfg, rows, marks, now, hud, live_drinks):
    """Replay only actions grounded in the current draw pool, never the tolerant mirror's repairs."""
    require(rows and rows[0]["turn"] == 1 and keys(rows[0]["hand"]) == keys(cfg["deck_read"]["zones"]["手札"])
            and all(m["kind"] == "resume" and m["replayed"] == m["at"]
                    and m.get("config") in ("snapshot", "state_snapshot")
                    and not m.get("note") for m in marks), "missing, superseded or finished trace")
    remaining = list(cfg["drinks"])
    for row in rows:
        require(1 <= row["turn"] <= now and row["turn"] + row["turns_left"] == len(cfg["turns"])+1
                and row["hand_count"] == len(row["hand"]) and row["hand_partial"] is False
                and row.get("prev_landed") is not False and not row.get("misplay") and not row.get("choices"),
                "incomplete or conflicting play")
        if row["play"].startswith("drink:"):
            slots = row["drink_slots"]
            index = row["drink_slot"]
            require([n for n in slots if n] == remaining and 0 <= index < len(slots)
                    and slots[index] == row["play"].removeprefix("drink:"), "unverified drink spend")
            remaining = [n for i, n in enumerate(slots) if i != index and n]
        elif row["play"] != "SKIP":
            require(row.get("lifts") and row["lifts"][-1][-1] == "ok", "unverified card play")
    require(remaining == live_drinks, "current drink inventory disagrees")
    s, changed_turn = _replay_actions(cfg, rows, now, strict_draws=True)
    require(not s.done and s.turn == now and not s.held and not s.turn_over
            and (s.stamina, s.genki, s.score) == (hud["hp"], hud["genki"], hud["score"])
            and [d.name for d in s.drinks if d] == remaining, "replayed exam totals disagree")
    hand = keys(n for n, _ in hud["hand"])
    require(len(s.hand) == len(hand), "replayed hand size disagrees")
    # A new turn draws an unknown permutation. Condition on its exact fresh
    # hand, without borrowing from removed/discard or inventing extra copies.
    visible = keys(s.cards[i].name for i in s.hand)
    pool = Counter(visible + keys(s.cards[i].name for i in s.deck))
    require(not Counter(hand) - pool and (changed_turn or visible == hand), "hand outside replayed draw pool")
    all_ids = [*s.hand, *s.deck, *s.discard, *s.removed]
    require(sorted(all_ids) == list(range(len(s.cards))), "unresolved zone partition")
    return {"手札": len(hand), "山札": len(s.deck), "捨札": len(s.discard), "除外": len(s.removed)}


def _replay_actions(cfg, rows, now, *, strict_draws):
    checked = deepcopy(rows)
    traces.clean(checked, traces._hp_ceiling(checked, cfg))
    require(checked == rows, "invalid historical HP or score")
    events = traces.run(rows, cfg, follow=True, upto=len(rows), strict_draws=strict_draws)
    plays = [e for e in events if e["at"] == "play"]
    require(len(plays) == len(rows) and all(e["ok"] and e["card"] == rows[i]["play"]
            and e["ended"] == ((rows[i+1]["turn"] if i+1 < len(rows) else now) == e["turn"]+1)
            for i, e in enumerate(plays)), "unresolved action or turn transition")
    s, rng = events[-1]["state"], events[-1]["rng"]
    changed_turn = s.turn < now
    if changed_turn:
        sim.end_turn(s, rng)
    return s, changed_turn


def _linked_trace(data: Path, current, scope, source, idol, spec):
    origin, segments = scope
    require(origin and source and segments and segments[-1] == source and current["idol"] == idol
            and current.get("stage") is None and current["stage_key"] == "produce-" + spec["kind"]
            and Path(current["trace"]).name == current["trace"] and current["trace"].endswith(".jsonl"),
            "mismatched exam checkpoint")
    path = data / "road" / "traces" / current["trace"]
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    require(cfg["idol"] == idol and cfg["stage_key"] == current["stage_key"], "wrong exam snapshot")
    windows = []
    for segment in reversed(segments):
        require(Path(segment).name == segment, "invalid segment id")
        run = json.loads((runs_dir(data) / (segment + ".json")).read_text())
        prior = run["last_battle_spec"]
        require(run["run_id"] == segment and run["campaign_origin"] == origin and run["idol"] == idol
                and not run["dry_run"] and run["status"] in ("failed", "stopped")
                and run["history"][-1]["screen"] == "lesson_or_exam"
                and all(prior.get(k) == spec.get(k) for k in ("kind", "week", "battle_config_id",
                         "audition_difficulty_id", "plan", "items")), "unlinked exam segment")
        windows.append((run["started_at"], run["updated_at"]))
        if run["started_at"] <= cfg["saved"] <= run["updated_at"]:
            break
    require(windows[-1][0] <= cfg["saved"] <= windows[-1][1]
            and any(a <= current["t"] <= b for a, b in windows), "unlinked trace origin")
    rows, marks = traces.read_file(path)
    raw = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    stamps = [cfg["saved"], *(r["t"] for r in raw)]
    require(len(raw) == len(rows) + len(marks) and all(row["turn_agent"] == row["turn"] for row in rows)
            and all(any(a <= event["t"] <= b for a, b in windows) for event in raw)
            and all(a < b for a, b in zip(stamps, stamps[1:])),
            "incomplete or out-of-order trace")
    return path, cfg, rows, marks


def _bonus_mults_compatible(cfg_mults: dict, spec_mults: dict) -> bool:
    """Whether recorded Turn-1 exam multipliers match the pre-exam estimate closely enough
    (allowing small in-game stat/growth rounding, while rejecting wrong exam or scale)."""
    if not isinstance(cfg_mults, dict) or not isinstance(spec_mults, dict):
        return False
    if set(cfg_mults) != set(spec_mults) or not cfg_mults:
        return False
    return all(
        isinstance(cfg_mults[k], (int, float)) and not isinstance(cfg_mults[k], bool)
        and isinstance(spec_mults[k], (int, float)) and not isinstance(spec_mults[k], bool)
        and spec_mults[k] > 0
        and abs(cfg_mults[k] - spec_mults[k]) <= max(0.5, 0.05 * spec_mults[k])
        for k in spec_mults
    )


@dataclass(frozen=True)
class BonusExam:
    current: dict
    spec: dict
    snapshot: dict
    genki: int
    mults: dict[str, float] | None = None

    def mismatch_reason(self, hud) -> str | None:
        state = self.snapshot["state"]
        if not hud.get("skip"):
            return "skip missing"
        if hud.get("select"):
            return "card selected"
        if hud.get("hand_partial"):
            return "partial hand"
        if hud.get("genki_conflict"):
            return "genki conflict"
        if hud.get("genki") != self.genki:
            return f"genki {hud.get('genki')} != {self.genki}"
        expected_left = state["max_turns"] - state["turn"] + 1
        if hud.get("turns_left") != expected_left:
            return f"turns_left {hud.get('turns_left')} != {expected_left}"
        if state["stamina"] != hud.get("hp"):
            return f"hp {hud.get('hp')} != {state['stamina']}"
        if state["score"] != hud.get("score"):
            return f"score {hud.get('score')} != {state['score']}"
        expected_type = state["turn_types"][state["turn"] - 1]
        if expected_type != hud.get("type"):
            return f"type {hud.get('type')!r} != {expected_type!r}"
        expected_hand = keys(state["card_names"][i] for i in state["hand"])
        got_hand = keys(n for n, _ in hud.get("hand") or ())
        if expected_hand != got_hand:
            return f"hand {got_hand} != {expected_hand}"
        return None

    def matches_hud(self, hud) -> bool:
        return self.mismatch_reason(hud) is None


def verify_bonus(data, current, scope, source, idol, spec, schedule, before, hud):
    """Prove an extended schedule and shield without granting any inventory shortcut."""
    path, cfg, rows, marks = _linked_trace(data, current, scope, source, idol, spec)
    left = hud["turns_left"]
    now = schedule["current"]
    total = now + left - 1
    base = spec["turns"]
    require(cfg["from_turn"] == 1 and not cfg.get("is_lesson") and len(cfg["turns"]) == base
            and cfg["pass_rank"] == spec["rank_threshold"]
            and _bonus_mults_compatible(cfg["mults"], spec["mults"])
            and rows and rows[0]["turn"] == 1 and not traces.final_mark(marks)
            and all(1 <= row["turn"] <= now and row["turns_left"] in (
                max(1, base - row["turn"] + 1), total - row["turn"] + 1) for row in rows),
            "inconsistent bonus exam trace")
    snapshot = json.loads(traces.state_snapshot_path(path).read_text())
    state = snapshot["state"]
    last = rows[-1]
    require(snapshot["version"] == 1 and snapshot["last_row_t"] == last["t"]
            and state["turn_types"][:base] == cfg["turns"]
            and (last["turn"] != now or all(state[k] == v for k, v in last["sim_after"].items()))
            and snapshot["turn"] == state["turn"] == now and state["max_turns"] == total > base
            and not state["is_lesson"] and not state["done"] and not state["turn_over"]
            and state["plays_left"] > 0 and not state["held"]
            and snapshot["turns_left"] in (max(1, base - now + 1), left)
            and sorted(state["hand"] + state["deck"] + state["discard"] + state["removed"])
            == list(range(len(state["card_names"]))),
            "stale bonus exam snapshot")
    validate_hud(before, hud, dict(cfg, turns=state["turn_types"]), (spec["kind"], schedule, left))
    def replay_matches(sim_state) -> bool:
        return (not sim_state.done and not sim_state.turn_over
                and sim_state.turn == now and sim_state.max_turns == total
                and sim_state.turn_types == state["turn_types"]
                and sim_state.mults == state["mults"]
                and sim_state.plays_left == state["plays_left"])

    # Old narrow shield crops can have contaminated many consecutive turns.
    # Replay from the opening without feeding any of those values back in.
    actions = [dict(row, hud=dict(row["hud"], genki=None)) for row in rows]
    replay, _ = _replay_actions(cfg, actions, now, strict_draws=False)
    confirmed_genki = replay.genki
    # When the saved snapshot already matches the live HUD and sits within a tight
    # real-game rounding band of the no-genki replay, confirm via full-HUD replay.
    if (confirmed_genki != hud.get("genki")
            and state["genki"] == hud.get("genki")
            and abs(state["genki"] - replay.genki) <= max(10, round(0.05 * replay.genki))):
        replay_live, _ = _replay_actions(cfg, rows, now, strict_draws=False)
        if replay_matches(replay_live) and replay_live.genki == state["genki"]:
            confirmed_genki = replay_live.genki
    bonus = BonusExam(current, spec, snapshot, confirmed_genki, dict(cfg["mults"]))
    require(replay_matches(replay) and bonus.matches_hud(hud),
            "bonus exam replay disagrees with schedule or shield")
    return bonus


def recover(data: Path, current, scope, source, idol, spec, verified, before, hud, live_drinks):
    path, cfg, rows, marks = _linked_trace(data, current, scope, source, idol, spec)
    opening(cfg, spec)
    now = validate_hud(before, hud, cfg, verified)
    counts = verify_history(cfg, rows, marks, now, hud, live_drinks)
    # Keep the original rules/deck as the input for resume_from_trace. These
    # are opening zones only, not a new scan or a Produce inventory receipt.
    cfg["deck_read"].update(complete=False, resume={"trace": path.name, "actions": len(rows),
                             "replayed_counts": counts, "draw_order": "unknown", "drinks": live_drinks})
    return cfg
