#!/usr/bin/env python3
"""How much does the deck matter on a road stage? Play saved stage configs with deck / P item / multiplier
variants on paired seeds and print each variant's mean final score against the saved deck.

    server/.venv/bin/python tools/exam/memory_spread.py [--stages GLOB] [--solver greedy|race|plan]
        [--budget 0.1 | --rollouts N] [--seeds 64] [--swaps 6] [--jobs 4] [--out f.json] [--data DIR]

Variants of each stage (docs/research/memory-sets.md):
  base            the saved config
  -<card>         one copy of that card removed (its marginal value)
  -item<i>        P item i removed (the last item is the stage's own; the others come with the Main memory)
  mult×0.8 …      all three type multipliers scaled (a weaker / stronger memory set's parameters)
  swap<k>#<j>     k random cards replaced by random センス/フリー cards not in the deck (another memory's cards)

`greedy` plays every decision with the rollout policy (`search.playout`, real draws, no search): about a
millisecond a decision. `race` / `plan` use `search.evaluate` with `--budget` seconds a decision and a hidden
draw order, as bench.py does. Seeds are paired: variant v and base play from the same `build(config, seed)`
rng, so the draws match until the decks differ.
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import json
import math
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
from gk.exam.rulelang import stage_source  # noqa: E402
from gk.exam.stage import build, catalogue  # noqa: E402


def load_stages(data: Path, pattern: str) -> dict[str, dict]:
    out = {}
    for p in sorted((data / "road" / "stages").glob("*.json")):
        if any(fnmatch.fnmatch(p.stem, g) for g in pattern.split(",")):
            out[p.stem] = ensure_compiled(json.loads(p.read_text()))
    return out


def resealed(c: dict) -> dict:
    c["rules"]["source"] = stage_source(c)
    return c


def drop_card(config: dict, name: str) -> dict:
    c = copy.deepcopy(config)
    c["deck"].remove(name)
    return c


def drop_item(config: dict, i: int) -> dict:
    c = copy.deepcopy(config)
    for lst in (c["items"], c["rules"]["items"], c["rules"].get("item_text") or []):
        if i < len(lst):
            del lst[i]
    return resealed(c)


def scale_mults(config: dict, f: float) -> dict:
    c = copy.deepcopy(config)
    m = c.get("mults") or {}
    if not m:  # stages saved before the multipliers were read: per-turn values in `turns`? keep as is
        return c
    c["mults"] = {k: (round(v * f, 4) if isinstance(v, (int, float)) else v) for k, v in m.items()}
    return resealed(c)


def pool(config: dict) -> list[str]:
    lib, _ = catalogue()
    have = set(config["deck"])
    return sorted(n for n, c in lib.items() if c.plan in ("センス", "フリー") and c.card_type != "trouble"
                  and n not in have and c.upgraded)


def swap(config: dict, k: int, rng: random.Random, names: list[str]) -> dict:
    c = copy.deepcopy(config)
    out = rng.sample(range(len(c["deck"])), k)
    for i in out:
        c["deck"][i] = rng.choice(names)
    return c


def variants(config: dict, swaps: int) -> dict[str, dict]:
    v = {"base": config}
    for name in dict.fromkeys(config["deck"]):
        v[f"-{name}"] = drop_card(config, name)
    for i in range(len(config.get("items") or [])):
        v[f"-item{i}"] = drop_item(config, i)
    if config.get("mults"):
        for f in (0.8, 0.9, 1.1, 1.2):
            v[f"mult×{f}"] = scale_mults(config, f)
    names = pool(config)
    rng = random.Random("swap:" + str(config.get("stage")))
    for k in (3, 6):
        for j in range(swaps):
            v[f"swap{k}#{j}"] = swap(config, k, rng, names)
    return v


def play(job: tuple) -> tuple:
    key, var, config, seed, solver, budget, rollouts = job
    t0 = time.perf_counter()
    s, rng = build(config, seed)
    if solver == "greedy":
        score = search.playout(s, rng, search.weights_for(s))
    else:
        hidden = random.Random(f"hide:{seed}")
        k = 0
        while not s.done:
            acts = sim.legal_actions(s)
            if len(acts) == 1:
                a = acts[0]
            else:
                view = s.copy()
                hidden.shuffle(view.deck)
                a = search.best(search.evaluate(view, budget, random.Random(f"{solver}:{seed}:{k}"), solver=solver,
                                                max_rollouts=rollouts, workers=1))
                k += 1
            sim.step(s, a, rng)
        score = s.score
    return key, var, seed, score, time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="氷渡香名江-1[6-9],氷渡香名江-20")
    ap.add_argument("--solver", default="greedy")
    ap.add_argument("--budget", type=float, default=0.1)
    ap.add_argument("--rollouts", type=int, help="rollouts a decision instead of --budget (load-independent)")
    ap.add_argument("--seeds", type=int, default=64)
    ap.add_argument("--swaps", type=int, default=6)
    ap.add_argument("--only", default="", help="comma list of variant-name prefixes to keep (base always kept)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out")
    ap.add_argument("--data", default=os.environ.get("GK_DATA", str(Path(__file__).resolve().parents[2] / "data")))
    a = ap.parse_args()
    stages = load_stages(Path(a.data), a.stages)
    keep = [p for p in a.only.split(",") if p]
    jobs, meta = [], {}
    for key, config in stages.items():
        vs = variants(config, a.swaps)
        if keep:
            vs = {n: c for n, c in vs.items() if n == "base" or any(n.startswith(p) for p in keep)}
        meta[key] = {"rivals": config.get("rivals") or [], "deck": {n: c["deck"] for n, c in vs.items()}}
        for n, c in vs.items():
            for seed in range(a.seeds):
                jobs.append((key, n, c, seed, a.solver, a.budget, a.rollouts))
    res: dict = {}
    t0 = time.time()
    with ProcessPoolExecutor(a.jobs) as ex:
        for key, var, seed, score, dt in ex.map(play, jobs, chunksize=4):
            res.setdefault(key, {}).setdefault(var, {})[seed] = (score, dt)
    print(f"{len(jobs)} games in {time.time() - t0:.0f} s, solver {a.solver}"
          + (f" {a.budget} s" if a.solver != "greedy" else ""))
    for key, vs in res.items():
        base = vs["base"]
        rv = meta[key]["rivals"]
        first = max((r["max"] for r in rv if r.get("place") == 1), default=None)
        third = max((r["max"] for r in rv if r.get("place") == 3), default=None)
        bm = statistics.mean(x[0] for x in base.values())
        print(f"\n{key}: base mean {bm:,.0f}  (1st {first:,} / 3rd {third:,})" if first else f"\n{key}: base {bm:,.0f}")
        rows = []
        for var, d in vs.items():
            sc = [d[s][0] for s in sorted(d)]
            diff = [d[s][0] - base[s][0] for s in sorted(d)]
            m = statistics.mean(sc)
            se = statistics.stdev(diff) / math.sqrt(len(diff)) if len(diff) > 1 else 0
            p1 = sum(x > first for x in sc) / len(sc) if first else float("nan")
            p3 = sum(x > third for x in sc) / len(sc) if third else float("nan")
            rows.append((m / bm, var, m, statistics.mean(diff), se, p1, p3, statistics.mean(d[s][1] for s in d)))
        for ratio, var, m, dm, se, p1, p3, dt in sorted(rows, reverse=True):
            print(f"  {var:<22} {ratio:6.3f}  mean {m:>10,.0f}  Δ {dm:>+10,.0f} ± {se:>7,.0f}"
                  f"  P1st {p1:4.2f}  P3rd {p3:4.2f}  {dt:5.2f} s/game")
    if a.out:
        Path(a.out).write_text(json.dumps({"args": vars(a), "meta": meta, "results": res}, ensure_ascii=False))


if __name__ == "__main__":
    main()
