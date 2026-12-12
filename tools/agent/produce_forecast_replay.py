"""Offline W14 card replay. No transport, game input, future totals or inferred W10 score."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import produce
from gk.config import CONFIG
from gk.exam import produce_pick


def archived(data: Path):
    runs = data / "produce/runs"
    before, = runs.glob("20261212-163243-*Agitato*.json")
    current, = runs.glob("20261212-164107-*Agitato*.json")
    trace, = (data / "road/traces").glob("*-produce-lesson-1797093340.jsonl")
    state = produce.ProduceState.from_dict(json.loads(before.read_text()))
    # Read only the decision row from the later segment. Its end-of-run inventory,
    # later actions and updated stats were not yet available at the decision.
    event = next(e for e in map(json.loads, current.with_suffix(".jsonl").read_text().splitlines())
                 if e.get("step") == 9 and e.get("screen") == "card_pick")
    battle = json.loads(trace.read_text().splitlines()[-1])
    assert battle["kind"] == "final" and battle["t"] < event["ts"]
    assert battle["stamina"] == event["stamina"] and state.stats == event["stats"]
    assert state.deck == event["offer_deck"] and state.week == event["week"] == 14
    assert state.midterm_result == {"midterm_score": 36833, "midterm_rank": 1}
    state.drinks = battle["remaining_drinks"]
    state.stamina = event["stamina"]
    assert state.max_stamina == event["max_stamina"]
    state.p_points = event["p_points"]
    candidates = sorted(row["candidate"] for row in event["recommendation"]["ranked"])
    assert len(candidates) == 3 and all(candidates)
    return state, event, candidates


def replay(data: Path, deals: int, repetitions: int):
    state, event, candidates = archived(data)
    cfg = state.to_state_cfg()
    baseline = dict(cfg)
    baseline.pop("forecast")
    timings = {False: [], True: []}

    def run(enabled):
        start = time.process_time()
        rows = produce_pick.rank_card_picks(cfg if enabled else baseline, candidates,
                                           deals=deals, workers=1, allow_skip=False)
        result = [produce._pick_eval_dict(row) for row in rows]
        timings[enabled].append(1000 * (time.process_time() - start))
        return result

    # Warm both paths, then alternate order. Keep the reroll pool out of the
    # measurement so both cases use exactly the same three offered decks.
    control, ranked = run(False), run(True)
    assert [{k: v for k, v in row.items() if k != "produce_forecast"} for row in ranked] == control
    assert all(row["produce_forecast"]["n"] >= 8 for row in ranked)
    for i in range(repetitions):
        for enabled in (bool(i % 2), not bool(i % 2)):
            assert run(enabled) == (ranked if enabled else control)
    if repetitions:
        for enabled, values in timings.items():
            print(f"forecast={enabled} median CPU ms ({repetitions} warm calls) {median(values[1:]):.3f}")
    row = ranked[0]
    result = {k: event[k] for k in ("step", "ts", "week", "screen", "stats", "stamina", "max_stamina", "p_points")}
    result.update(dry_run=True, recommendation=dict(action="select_card", pick=row["candidate"],
                  mean_score=row["mean_score"], delta_vs_base=row["delta_vs_base"],
                  win_rate_vs_base=row["win_rate_vs_base"], ranked=ranked))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--deals", type=int, default=16)
    parser.add_argument("--repetitions", type=int, default=0)
    args = parser.parse_args()
    payload = json.dumps(replay(CONFIG.data, args.deals, args.repetitions), indent=2, ensure_ascii=False)
    print(payload)
    if args.out:
        with args.out.open("x") as output:
            print(payload, file=output)
