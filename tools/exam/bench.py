#!/usr/bin/env python3
"""Benchmark exam solvers: play whole stage battles from saved stage configs, many seeds, per solver.

    server/.venv/bin/python tools/exam/bench.py [--solvers ucb,mcts] [--budget 0.5] [--seeds 16]
        [--stages GLOB] [--jobs N] [--workers 1] [--out results.json] [--data DIR]

Each game is `stage.build(config, seed)` (the emulator's turn 1, the same draws for every solver until
their plays differ) played to the end: at every decision with more than one legal action the solver
gets a copy of the state whose draw pile is reshuffled by a hidden rng (the real game's order is unknown;
the pile contents are known) and `budget` seconds; the action is checked legal and played on the real
state. Games run in `--jobs` processes (default: CPUs − 1), each solver on one core unless `--workers`.

Prints, per stage and solver: mean / median / p10 final score and the mean paired difference to the
first solver (same stage and seed) ± its standard error, then the overall mean ratio to the first
solver and the think time per decision (mean, max). `--out` keeps every game's result as JSON.
GK_DATA picks the data directory when --data is not given.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import multiprocessing as mp
import os
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.stage import build  # noqa: E402


def load_stages(data: Path, pattern: str) -> dict[str, dict]:
    out = {}
    for p in sorted((data / "road" / "stages").glob("*.json")):
        if fnmatch.fnmatch(p.stem, pattern):
            out[p.stem] = ensure_compiled(json.loads(p.read_text()))
    return out


TARGETS: dict[str, float] = {}   # --targets: stage key → score
CHOICE_BUDGET = 0.0


def target_of(key: str, config: dict) -> float | None:
    """The score to reach on a stage: --targets, else the config's target, else master data's (reference)."""
    return TARGETS.get(key) or config.get("target") or (config.get("reference") or {}).get("target")


def play(job: tuple, trace: bool = False) -> dict:
    key, config, seed, solver, budget, workers = job[:6]
    rollouts = job[6] if len(job) > 6 else None
    s, rng = build(config, seed)
    hidden = random.Random(f"hide:{seed}")
    times = []
    cpu = 0.0
    preds = []   # (fraction of turns left, predicted final of the chosen action)
    k = 0
    while not s.done:
        acts = sim.legal_actions(s)
        forced = ()
        if len(acts) == 1:
            a = acts[0]
        else:
            view = s.copy()
            hidden.shuffle(view.deck)
            t0 = time.perf_counter()
            c0 = time.process_time()
            name, _, objective = solver.partition("#")[0].partition("@")
            goal = target_of(key, config) if objective == "target" else None
            stats = search.evaluate(view, 600.0 if rollouts else budget, random.Random(f"{solver}:{seed}:{k}"),
                                    max_rollouts=rollouts, solver=name, workers=workers, target=goal,
                                    objective=objective or None)
            a = search.best(stats)
            forced = stats.choices.get(a, ())
            if CHOICE_BUDGET and forced:
                rows = search.evaluate_choices(view, a, CHOICE_BUDGET, random.Random(f"{solver}:{seed}:{k}:c"),
                                               workers=workers, target=goal, objective=objective or None)
                forced = rows[0][0] if rows else forced
            times.append(time.perf_counter() - t0)
            cpu += time.process_time() - c0
            preds.append(((s.max_turns - s.turn + 1) / s.max_turns, stats[a][0]))
            if trace:
                print(describe(s, stats, a))
            if a not in acts and not (a in s.hand and sim.playable(s, a)):
                raise RuntimeError(f"{solver} chose illegal {a} at {s.summary()}")
            k += 1
        s.forced = forced
        sim.step(s, a, rng)
        s.forced = ()
    return {"stage": key, "seed": seed, "solver": solver, "score": s.score, "target": target_of(key, config),
            "decisions": len(times),
            "think": sum(times), "think_max": max(times, default=0.0), "cpu": cpu, "preds": preds}


BUCKETS = ((0.75, 1.01, "≥75%"), (0.5, 0.75, "50–75%"), (0.25, 0.5, "25–50%"), (0.0, 0.25, "<25%"))


def calibration(results: list[dict], solvers: list[str]) -> str:
    """Predicted final (the chosen action's mean) − actual final, as % of the actual, by turns left."""
    lines = [f"{'calibration':12s} " + " ".join(f"{b[2]:>17s}" for b in BUCKETS) + "   (bias % / RMSE % of final)"]
    for sv in solvers:
        cells = []
        for lo, hi, _ in BUCKETS:
            errs = [(p - r["score"]) / r["score"] * 100 for r in results if r["solver"] == sv and r["score"]
                    for f, p in r.get("preds", ()) if lo <= f < hi]
            if errs:
                cells.append(f"{statistics.mean(errs):+7.1f} / {math.sqrt(statistics.mean(e * e for e in errs)):5.1f}")
            else:
                cells.append(" " * 15)
        fs = fit_factors(results, sv)
        lines.append(f"{sv:12s} " + " ".join(f"{c:>17s}" for c in cells)
                     + ("   factors " + " ".join(f"{x:.3f}" for x in fs) if fs else ""))
    return "\n".join(lines)


def distribution(results: list[dict], solvers: list[str]) -> str:
    """Per stage and solver: mean, p10, p90, max final and P(final ≥ the stage's target), to see what each
    objective trades (the target is the stage config's, from master data: an offline check only)."""
    lines = [f"{'stage':16s} {'solver':18s} {'mean':>8s} {'p10':>8s} {'p90':>8s} {'max':>8s} {'P≥T':>6s}"]
    agg: dict[str, list] = {sv: [] for sv in solvers}
    for st in sorted({r["stage"] for r in results}, key=lambda k: (len(k), k)):
        for sv in solvers:
            g = [r for r in results if r["stage"] == st and r["solver"] == sv]
            if not g:
                continue
            sc = [r["score"] for r in g]
            tg = g[0].get("target")
            p = sum(x >= tg for x in sc) / len(sc) if tg else float("nan")
            agg[sv].append(p)
            lines.append(f"{st:16s} {sv:18s} {statistics.mean(sc):8.0f} {pct(sc, 0.1):8.0f} {pct(sc, 0.9):8.0f} "
                         f"{max(sc):8.0f} {p:6.2f}")
    lines.append("mean P≥T: " + ", ".join(f"{sv} {statistics.mean([x for x in v if x == x] or [float('nan')]):.3f}"
                                         for sv, v in agg.items()))
    return "\n".join(lines)


def fit_factors(results: list[dict], solver: str) -> list[float] | None:
    """Per bucket 1 / mean(predicted / final): the factors of search.CALIBRATION."""
    out = []
    for lo, hi, _ in BUCKETS:
        xs = [p / r["score"] for r in results if r["solver"] == solver and r["score"]
              for f, p in r.get("preds", ()) if lo <= f < hi]
        if not xs:
            return None
        out.append(1 / statistics.mean(xs))
    return out


def play_retry(job: tuple) -> dict:
    """play(), again up to twice when a data file was read mid-write (other processes rewrite the rule DB)."""
    for k in range(3):
        try:
            return play(job)
        except (ValueError, OSError):
            if k == 2:
                raise
            time.sleep(1.0)
    raise AssertionError


def describe(s: sim.State, stats: dict, a: int) -> str:
    """One decision: turn, type and multiplier, the next turns' types, resources, and the ranked plays."""
    name = lambda x: "SKIP" if x == sim.REST else s.cards[x].name  # noqa: E731
    nxt = " ".join(f"{sim.turn_type(s, t) or '?'}{s.mults[t - 1]:g}"
                   for t in range(s.turn + 1, min(s.max_turns, s.turn + 3) + 1))
    ranked = sorted(stats, key=lambda x: -stats[x][0])
    return (f"T{s.turn} {sim.turn_type(s) or '?'}×{s.mults[s.turn - 1]:g} (next {nxt}) score {s.score} 体力 {s.stamina} "
            f"元気 {s.genki} 集中 {s.focus} 好調 {s.good} 絶好調 {s.perfect} 好印象 {s.impression} → {name(a)}   "
            + ", ".join(f"{name(x)} {stats[x][0]:.0f}" for x in ranked))


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(math.floor(q * (len(xs) - 1) + 0.5))))]


def report(results: list[dict], solvers: list[str]) -> str:
    by = {}
    for r in results:
        by.setdefault((r["stage"], r["solver"]), {})[r["seed"]] = r
    stages = sorted({r["stage"] for r in results}, key=lambda k: (len(k), k))
    base = solvers[0]
    lines = [f"{'stage':16s} {'solver':10s} {'n':>3s} {'mean':>8s} {'median':>8s} {'p10':>8s} {'Δ vs ' + base:>18s}"]
    ratios = {s: [] for s in solvers}
    for st in stages:
        b = by.get((st, base), {})
        bmean = statistics.mean(r["score"] for r in b.values()) if b else None
        for sv in solvers:
            g = by.get((st, sv), {})
            if not g:
                continue
            sc = [r["score"] for r in g.values()]
            d = [g[x]["score"] - b[x]["score"] for x in g if x in b]
            dtxt = ""
            if sv != base and len(d) > 1:
                dtxt = f"{statistics.mean(d):+8.0f} ±{statistics.stdev(d) / math.sqrt(len(d)):6.0f}"
            if bmean:
                ratios[sv].append(statistics.mean(sc) / bmean)
            lines.append(f"{st:16s} {sv:10s} {len(sc):3d} {statistics.mean(sc):8.0f} {statistics.median(sc):8.0f} "
                         f"{pct(sc, 0.1):8.0f} {dtxt:>18s}")
    lines.append("")
    lines.append(f"{'solver':10s} {'mean ratio':>10s} {'think/dec':>10s} {'max':>6s} {'games':>6s} {'CPU/dec':>8s}")
    for sv in solvers:
        rs = [r for r in results if r["solver"] == sv]
        dec = sum(r["decisions"] for r in rs)
        think = sum(r["think"] for r in rs) / dec if dec else 0.0
        mx = max((r["think_max"] for r in rs), default=0.0)
        ratio = statistics.mean(ratios[sv]) if ratios[sv] else float("nan")
        cpu = sum(r.get("cpu", 0.0) for r in rs) / dec if dec else 0.0
        lines.append(f"{sv:10s} {ratio:10.4f} {think:9.3f}s {mx:5.2f}s {len(rs):6d} {cpu:7.3f}s")
    lines.append("")
    lines.append(calibration(results, solvers))
    if any("@" in sv for sv in solvers):
        lines += ["", distribution(results, solvers)]
    return "\n".join(lines)


def sims(solver: str, default: int | None) -> int | None:
    """Rollouts a decision for this solver: "name#N" gives N, else --rollouts (None: the time budget)."""
    _, _, n = solver.partition("#")
    return int(n) if n else default


def split_solvers(text: str) -> list[str]:
    """--solvers: names split on ";" when there is one (a name's overrides use commas), else on ","."""
    return [x for x in text.split(";" if ";" in text else ",") if x]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--solvers", default="ucb," + search.DEFAULT,
                    help='comma separated; with overrides that use commas, separate with ";" instead. '
                         '"name@objective" searches for that objective (mean, target: the config\'s target, upside, safe)')
    ap.add_argument("--budget", type=float, default=0.5)
    ap.add_argument("--rollouts", type=int, help="a fixed number of rollouts a decision (max_rollouts) instead of "
                    "the time budget: equal simulations, independent of the box's load; a solver named "
                    "\"name#N\" gets N")
    ap.add_argument("--seeds", type=int, default=16)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--stages", default="*")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--workers", type=int, default=1, help="processes per solver call (search.evaluate workers)")
    ap.add_argument("--data", type=Path, default=None)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--targets", type=Path, help='JSON {stage key: score} for "@target" and P≥T')
    ap.add_argument("--trace", action="store_true", help="play one game per stage and solver, printing every decision")
    ap.add_argument("--choice-budget", type=float, default=0.0,
                    help="seconds per answer to race a play's choice points before playing it (the road agent's "
                         "decide_choice); 0: the play search's own best answer")
    ap.add_argument("--report", type=Path, nargs="+", help="print the tables of saved --out files (merged) and exit")
    a = ap.parse_args()
    if a.report:
        res = [r for p in a.report for r in json.loads(p.read_text())["results"]]
        print(report(res, list(dict.fromkeys(split_solvers(a.solvers) + [r["solver"] for r in res]))))
        return
    from gk.config import CONFIG
    data = a.data or CONFIG.data
    global CHOICE_BUDGET
    CHOICE_BUDGET = a.choice_budget
    if a.targets:
        TARGETS.update(json.loads(a.targets.read_text()))
    stages = load_stages(data, a.stages)
    solvers = split_solvers(a.solvers)
    if a.trace:
        for k, c in stages.items():
            for sv in solvers:
                print(f"== {k} seed {a.seed0} {sv}")
                print("final", play((k, c, a.seed0, sv, a.budget, a.workers), trace=True)["score"])
        return
    jobs = [(k, c, a.seed0 + i, sv, a.budget, a.workers, sims(sv, a.rollouts)) for k, c in stages.items()
            for i in range(a.seeds) for sv in solvers]
    jobs.sort(key=lambda j: -len(j[1]["turns"]))   # long games first, for a tidy finish
    t0 = time.time()
    results = []
    with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
        for i, r in enumerate(pool.map(play_retry, jobs), 1):
            results.append(r)
            if i % max(1, len(jobs) // 10) == 0:
                print(f"{i}/{len(jobs)} games, {time.time() - t0:.0f}s", file=sys.stderr, flush=True)
    print(f"budget {a.budget}s, {a.seeds} seeds from {a.seed0}, {len(stages)} stages, workers {a.workers}")
    print(report(results, solvers))
    if a.out:
        a.out.write_text(json.dumps({"budget": a.budget, "workers": a.workers, "results": results}, indent=1))


if __name__ == "__main__":
    main()
