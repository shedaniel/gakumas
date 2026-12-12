"""Paired offline search pilot on the reconstructed December 12 Legend final."""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import io
import json
import math
import random
from pathlib import Path
from statistics import correlation, mean, median, stdev
import time

from produce_deck_review import DATA, reconstruct

from gk.exam import _rust, produce_pick, search, sim
from gk.exam.stage import observed_turn_type

MODEL = DATA / "models/q_v2.npz"


def capture():
    trace = next((DATA / "road/traces").glob("*Agitato*1797067443.jsonl"))
    stage = json.loads((DATA / "produce/reviews/20261212-175135.stage.json").read_text())
    with contextlib.redirect_stdout(io.StringIO()):
        stage["deck"] = reconstruct(trace, stage)
    for row in map(json.loads, trace.read_text().splitlines()):
        if row["t"] > stage["saved"] and row.get("play"):
            i = row["turn"] - 1
            stage["turns"][i] = observed_turn_type(stage["turns"][i], row["type"], row["mult"], stage["mults"])
    assert stage["turns"] == "vi vi vi vo da vo da vi da vo da vi".split()
    assert stage["mults"] == {"vo": 11.3, "da": 9.24, "vi": 19.85}
    assert len(stage["deck"]) == 25 and stage["stamina"] == 45
    items = stage["rules"]["items"]
    assert len(items) == 5 and all(x[0]["do"] == "unknown" for x in items[-2:])
    effects = produce_pick.challenge_triggers(
        ["はつぼし手鏡（紫）", "初星名刺ケース（橙）"], {"school_end": 3, "every3": 5})["exam_effects"]
    items[-2:] = [[dict(do="stage_start", then=effects)]]
    return stage


def initial(stage, seed):
    cards, drinks = sim.load_cards(), sim.load_drinks()
    rng = random.Random(seed)
    s = sim.new_state([cards[n] for n in stage["deck"]], [stage["mults"][t] for t in stage["turns"]],
                      45, rng, lib=cards, start=False, drinks=[drinks[n] for n in stage["drinks"]])
    sim.add_stage(s, stage["rules"]["events"], stage["rules"]["items"], stage["turns"])
    sim.begin(s, rng)
    assert s.focus == 13 and s.pct["score_boost"][0][0] == 15 and len(s.drinks) == 3
    return s


def run(state, seed, n, utility, timing=None, chooser=None):
    # Clone the same opening and game RNG. Search sees an independently shuffled unknown pile.
    s = state.copy()
    s._exam = state._exam.clone_exam(seed)
    assert s.hand == state.hand and s.deck == state.deck
    if utility:
        sim.set_battle_utility(s, produce_pick.battle_utility_for_week(
            18, is_lesson=False, stamina=45, max_stamina=45))
    actions = 0
    steps, late = [], []
    while not s.done:
        if actions >= 100:
            raise ValueError("non-terminating playout")
        view = s.copy()
        sim.shuffle_pile(view, random.Random(f"hide:{seed}:{actions}"))
        tic = time.monotonic()
        ranked = search.evaluate(view, 1., random.Random(f"search:{seed}:{actions}"), max_rollouts=n,
                                 objective="mean", workers=1, solver="race", policy_path=MODEL)
        action = search.best(ranked)
        forced = ranked.choices.get(action, ())
        if chooser is not None:
            action, forced = chooser(ranked, action, forced)
        if timing is not None:
            timing.append((s.turn, len(ranked), time.monotonic() - tic))
        if s.turn >= 10:
            hits = []
            terminal = []
            for candidate in sim.legal_actions(s):
                if candidate < 0:
                    continue
                test = s._exam.clone_exam()
                test.apply(candidate)
                if test.score > s.score:
                    hits.append((test.score-s.score, candidate))
                if s.turn == 12:
                    outcome = s._exam.clone_exam()
                    outcome.step(candidate)
                    if outcome.done:
                        terminal.append((outcome.score, candidate))
            best = max((gain for gain, _ in hits), default=0)
            chosen = next((gain for gain, a in hits if a == action), 0)
            late.append(dict(turn=s.turn, best=best, chosen=chosen, plays=s.plays_left, score=s.score,
                             hand=[s.cards[i].name for i in s.hand],
                             terminal=max((sc for sc, a in terminal if a != action), default=None),
                             card=s.cards[action].name if action >= 0 else "drink" if action < -1 else "skip"))
        start = s.turn
        s.forced = forced
        s._flush()
        s._exam.step(action)
        s._invalidate()
        s.forced = ()
        actions += 1
        if start >= 10:
            late[-1].update(crossed=s.turn != start or s.done, gain=s.score - late[-1]["score"])
        if s.turn != start or s.done:
            steps.append(s.score)
    return dict(score=s.score, actions=actions, steps=steps, late=late)


def stats(values):
    m = mean(values)
    margin = 1.96*stdev(values)/math.sqrt(len(values))
    return round(m), (round(m-margin), round(m+margin))


def read_reports(paths):
    """Reconcile overlapping budget runs only when every shared arm repeated exactly."""
    rows = {}
    for path in paths:
        for line in Path(path).read_text().splitlines():
            entry = json.loads(line)
            row = rows.setdefault(entry["seed"], {})
            for key, value in entry.items():
                if key in row and row[key] != value:
                    raise ValueError(f"conflicting {key} results for seed {entry['seed']}")
                row[key] = value
    if len(rows) < 2 or any("proxy" not in r or "live" not in r for r in rows.values()):
        raise ValueError("need at least two complete paired results")
    return [rows[k] for k in sorted(rows)]


def wilson(hits, n):
    z = 1.96
    p = hits / n
    den = 1 + z*z/n
    mid = (p+z*z/(2*n))/den
    half = z*math.sqrt((p*(1-p)+z*z/(4*n))/n)/den
    return [round(100*q, 1) for q in (mid-half, mid+half)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=24)
    parser.add_argument("--seed", type=int, default=12280000)
    parser.add_argument("--rollouts", type=int, default=128)
    parser.add_argument("--strong", type=int, help="optional larger search budget on the identical openings")
    parser.add_argument("--timing", action="store_true", help="measure search cost separately per budget")
    parser.add_argument("--raw", action="store_true", help="also compare race maximising raw score")
    parser.add_argument("--seconds", type=int, default=180, help="soft stop after the current complete pair")
    parser.add_argument("--output", help="write a new JSONL trace")
    parser.add_argument("--reports", nargs="+", help="analyse existing JSONL runs with shared openings")
    args = parser.parse_args()
    if args.reports:
        return summarize(read_reports(args.reports))
    if args.pairs < 2 or args.rollouts < 1:
        parser.error("need >=2 pairs and positive rollout budget")
    model = _rust.resolve_policy_model(MODEL)
    assert model is not None
    stage = capture()
    rows = []
    start = time.monotonic()
    timings = {}
    elapsed = Counter()

    def arm(state, seed, n, utility):
        label = (n, utility)
        start = time.monotonic()
        result = run(state, seed, n, utility, timings.setdefault(label, []) if args.timing else None)
        elapsed[label] += time.monotonic() - start
        return result

    with open(args.output, "x") if args.output else contextlib.nullcontext() as output:
        for idx in range(args.pairs):
            seed = args.seed + idx
            state = initial(stage, seed)
            game_seed = seed ^ 0xAD170
            proxy, tr = state._exam.playout(seed=game_seed, model=model, collect_trace=True)
            assert len(tr) == len(stage["turns"]) and tr[-1] == proxy
            row = dict(seed=seed, proxy=dict(score=proxy, steps=tr),
                       live=arm(state, game_seed, args.rollouts, True))
            if args.raw:
                row["raw"] = arm(state, game_seed, args.rollouts, False)
            if args.strong:
                row["strong"] = arm(state, game_seed, args.strong, True)
            if output:
                print(json.dumps(row, ensure_ascii=False), file=output, flush=True)
            rows.append(row)
            if len(rows) >= 2 and time.monotonic()-start > args.seconds:
                break
    print("pairs", len(rows), "seed", args.seed, "rollouts", args.rollouts, "seconds", round(time.monotonic()-start, 2))
    for label, records in timings.items():
        active = [dt for _, count, dt in records if count > 1]
        print("timing", label, "s/final", round(elapsed[label]/len(rows), 4),
              "s/move", round(elapsed[label]/len(records), 4), "decisions", len(active), "of", len(records),
              "median searched", round(median(active), 4), "mean searched", round(mean(active), 4),
              "p95 searched", round(sorted(active)[math.ceil(.95*len(active))-1], 4))
    summarize(rows)


def summarize(rows):
    for key in ("proxy", "live", "raw", "strong"):
        if not all(key in r for r in rows):
            continue
        scores = [r[key]["score"] for r in rows]
        diff = [r[key]["score"] - r["proxy"]["score"] for r in rows]
        print(key, "mean", round(mean(scores)), "vs proxy", stats(diff), "wins", sum(v>0 for v in diff),
              "SS, SS+, SSS, SSS+", [sum(s>=threshold for s in scores) for threshold in (182267,272134,387597,1078000)])
        print("mean by T9/T11/T12", [round(mean(r[key]["steps"][t-1] for r in rows)) for t in (9,11,12)])
        hits = sum(s >= 272134 for s in scores)
        print("pairs", len(rows), "max", max(scores), "SS+ 95% Wilson %", wilson(hits, len(rows)),
              "T12 gain <= recorded", sum(r[key]["score"] - r[key]["steps"][10] <= 16297 for r in rows))
        if key != "proxy":
            if stdev(scores) and stdev(r["proxy"]["score"] for r in rows):
                print("raw score correlation with proxy", round(correlation(
                    scores, [r["proxy"]["score"] for r in rows]), 3))
            gaps = [max(((step["terminal"] or 0) - r[key]["score"] for step in r[key]["late"]
                        if step["turn"] == 12), default=0) for r in rows]
            print("terminal alternatives beating actual T12", sum(v > 0 for v in gaps),
                  "max missed", max(0, max(gaps)))
            for t in (10,11,12):
                moves = [step for r in rows for step in r[key]["late"] if step["turn"] == t]
                first = [next(s for s in r[key]["late"] if s["turn"] == t) for r in rows]
                print(key, t, "first action no immediately scoring card", sum(not step["best"] for step in first))
                last = [s for s in moves if s["crossed"] and s["best"]]
                print(key, t, "last play higher immediate available", sum(s["chosen"]<s["best"] for s in last),
                      "/",len(last), "cards", Counter(s["card"] for s in moves).most_common(4))
    for arm in ("strong", "raw"):
        subset = [r for r in rows if arm in r]
        if len(subset) < 2:
            continue
        if len(subset) != len(rows):
            print(arm, "subset of", len(subset), "paired deals")
        print(arm, "minus live", stats([r[arm]["score"] - r["live"]["score"] for r in subset]))
        for target in (272134, 387597):
            improved = sum(r[arm]["score"] >= target > r["live"]["score"] for r in subset)
            lost = sum(r[arm]["score"] < target <= r["live"]["score"] for r in subset)
            print(target, "added", improved, "lost", lost)


if __name__ == "__main__":
    main()
