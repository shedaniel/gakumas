#!/usr/bin/env python3
"""Our exam solver on gakumas-bench's problems (gakumas.wiki), scored as a share of the best-known score.

    GK_DATA=<data dir> server/.venv/bin/python tools/exam/gbench.py fetch [--sets idolroad,hif,nia,hajime]
    … gbench.py convert [--sets …] [--list]          which problems convert, and why the others do not
    … gbench.py run --set idolroad [--solvers race,ucb] [--budget 1] [--slots 0] [--status ok,approx] [--jobs 3]
    … gbench.py report [--sets …] [--worst 15]       the metric per set and category; writes results.json

`fetch` caches each set under $GK_DATA/gbench/ (server/gk/exam/gbench.py). `convert` maps each problem onto our
rule DB (cards and P items by name through the master extract) and prints ok / approx / no with the reasons.
`run` plays each convertible problem once per seed slot and solver with bench.py's `play` (the solver sees a
reshuffled copy of the draw pile, `budget` seconds a decision), on that slot's turn types and our own deck shuffle
(seed = slot, so the solvers are paired); every game is appended to $GK_DATA/gbench/runs/<set>-<solver>-<budget>.jsonl
and a rerun skips the games already there. `report` prints the geometric mean of score ÷ best-known (gakumas-bench's
vs-oracle ratio) per solver next to hiro-gakumas-hero's published run on the same problems and slots, by plan,
conversion status and stage, with the worst problems, and writes $GK_DATA/gbench/results.json for the console.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "server"))
sys.path.insert(0, str(HERE))

from gk.exam import gbench  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402


def sets_arg(s: str) -> list[str]:
    out = [x for x in s.split(",") if x]
    for x in out:
        if x not in gbench.SETS:
            raise SystemExit(f"unknown set {x} (one of {', '.join(gbench.SETS)})")
    return out


def need(set_name: str) -> dict:
    d = gbench.load(set_name)
    if d is None:
        raise SystemExit(f"{set_name} is not fetched: run `gbench.py fetch --sets {set_name}`")
    return d


# ───────────────────────────── convert ─────────────────────────────

def cmd_convert(a) -> None:
    for s in sets_arg(a.sets):
        d = need(s)
        st = collections.Counter()
        why = collections.Counter()
        rows = []
        for p in d["problems"]:
            c = gbench.convert(p, 0, d)
            st[c["status"]] += 1
            for r in c["reasons"]:
                why[(r in c["fatal"], r.split(":")[0] if not r.startswith("card not in") else r)] += 1
            rows.append((p, c))
        print(f"{s} ({d['title']}): {len(d['problems'])} problems — ok {st['ok']}, approx {st['approx']}, no {st['no']}")
        for (fatal, r), n in sorted(why.items(), key=lambda kv: (not kv[0][0], -kv[1])):
            print(f"   {n:5d}  {'NO ' if fatal else '   '}{r}")
        if a.list:
            for p, c in rows:
                if c["status"] == "no":
                    print(f"   no  {p['id']} {p.get('name')}: {'; '.join(c['reasons'])}")


# ───────────────────────────── run ─────────────────────────────

def runs_dir() -> Path:
    return gbench.root() / "runs"


def run_file(set_name: str, solver: str, budget: float) -> Path:
    return runs_dir() / f"{set_name}-{solver.replace(':', '_').replace('=', '-')}-{budget:g}.jsonl"


def read_runs(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _game(job: tuple) -> dict:
    import bench   # tools/exam/bench.py: one whole game, the solver on a reshuffled copy at each decision
    set_name, pid, slot, config, solver, budget = job
    t0 = time.time()
    try:
        r = bench.play((pid, config, slot, solver, budget, 1))
    except Exception as e:  # noqa: BLE001 — a game that breaks is recorded, not fatal to the run
        return {"set": set_name, "id": pid, "slot": slot, "solver": solver, "budget": budget, "error": repr(e)}
    return {"set": set_name, "id": pid, "slot": slot, "solver": solver, "budget": budget, "score": r["score"],
            "decisions": r["decisions"], "think": round(r["think"], 2), "think_max": round(r["think_max"], 3),
            "wall": round(time.time() - t0, 1), "status": config["gbench"]["status"], "at": int(time.time())}


def cmd_run(a) -> None:
    d = need(a.set)
    slots = [int(x) for x in a.slots.split(",")]
    allowed = set(a.status.split(","))
    only = set(a.only.split(",")) if a.only else None
    jobs = []
    for solver in a.solvers.split(","):
        path = run_file(a.set, solver, a.budget)
        done = {(r["id"], r["slot"]) for r in read_runs(path) if "score" in r}
        for p in d["problems"]:
            if only and p["id"] not in only:
                continue
            for slot in slots:
                if (p["id"], slot) in done:
                    continue
                c = gbench.convert(p, slot, d)
                if c["status"] not in allowed or c["config"] is None:
                    continue
                if gbench.best_known(d, p["id"]).get(slot) is None:
                    continue
                jobs.append((path, (a.set, p["id"], slot, ensure_compiled(c["config"]), solver, a.budget)))
    if a.limit:
        jobs = jobs[: a.limit]
    print(f"{len(jobs)} games ({a.set}, {a.solvers}, {a.budget:g} s, slots {a.slots}, {a.jobs} processes)", flush=True)
    runs_dir().mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with ProcessPoolExecutor(a.jobs) as ex:
        futs = {ex.submit(_game, job): path for path, job in jobs}
        for k, f in enumerate(as_completed(futs), 1):
            r = f.result()
            with open(futs[f], "a") as out:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
            bk = gbench.best_known(d, r["id"]).get(r["slot"])
            msg = r.get("error") or f"{r['score']:>9} / best {bk:>9} = {r['score'] / bk:.3f}"
            print(f"[{k}/{len(jobs)} {time.time() - t0:6.0f}s] {r['solver']} {r['id']} slot {r['slot']}: {msg}", flush=True)


# ───────────────────────────── report ─────────────────────────────

def band(stage: str | None) -> str:
    try:
        n = int(str(stage).rsplit(".", 1)[-1])
    except ValueError:
        return str(stage)
    return "tower ≤15" if n <= 15 else "tower 16–25" if n <= 25 else "tower 26–27"


def gaps(conv: dict) -> str:
    """Which kinds of conversion loss a problem has: customised cards, rules our parser misses, or neither."""
    rs = conv["reasons"]
    custom = any(r.startswith("customised") for r in rs)
    partial = any("partial" in r or "not simulated" in r or "not in our rule DB" in r for r in rs)
    return "custom+rules" if custom and partial else "custom" if custom else "rules" if partial else "none"


def miss_tags(conv: dict, plan: str, ratio: float | None, think: float | None) -> list[str]:
    """Why a problem may score low, from what the converter and the engine know (the hand analysis is in the docs)."""
    tags = []
    for r in conv["reasons"]:
        if r.startswith("customised"):
            tags.append("conversion: " + r)
        elif "not in our rule DB" in r or "not simulated" in r or "partial" in r:
            tags.append(("engine: " if "not simulated" in r or "partial" in r else "conversion: ") + r)
    if plan and plan != "センス":
        tags.append(f"solver: rollout weights are the untuned default for {plan}")
    return tags


def cmd_report(a) -> None:
    results: dict = {}
    for s in sets_arg(a.sets):
        d = gbench.load(s)
        if d is None:
            continue
        files = sorted(runs_dir().glob(f"{s}-*.jsonl"))
        games = [r for f in files for r in read_runs(f) if "score" in r]
        errors = [r for f in files for r in read_runs(f) if "error" in r]
        if not games:
            print(f"{s}: no games yet")
            continue
        probs = {p["id"]: p for p in d["problems"]}
        hiro = {pid: {int(k): v[0] for k, v in eps.items()} for pid, eps in ((d.get("hiro") or {}).get("episodes") or {}).items()}
        by = collections.defaultdict(dict)   # (solver, budget) → (id, slot) → score
        for r in games:
            by[(r["solver"], r["budget"])][(r["id"], r["slot"])] = r
        conv = {pid: gbench.convert(p, 0, d) for pid, p in probs.items()}
        print(f"\n== {s} ({d['title']}): best-known run {d['best_known']['run']}, hiro run {(d.get('hiro') or {}).get('run')}")
        for (solver, budget), got in sorted(by.items()):
            pairs = []
            for (pid, slot), r in got.items():
                bk = gbench.best_known(d, pid).get(slot)
                if bk:
                    pairs.append((pid, slot, r["score"], bk, r))
            hp = [(hiro[pid][slot], bk) for pid, slot, _, bk, _ in pairs if slot in hiro.get(pid, {})]
            mine_h = [(sc, bk) for pid, slot, sc, bk, _ in pairs if slot in hiro.get(pid, {})]
            think = [r["think"] / max(1, r["decisions"]) for *_, r in pairs]
            print(f"{solver} @ {budget:g} s: {len(pairs)} games on {len({p[0] for p in pairs})} problems — "
                  f"ratio {gbench.geo_ratio([(x[2], x[3]) for x in pairs]):.3f}; on hiro's {len(hp)} games: ours "
                  f"{gbench.geo_ratio(mine_h) or 0:.3f} vs hiro {gbench.geo_ratio(hp) or 0:.3f}; think {statistics.fmean(think):.2f} s/decision")
            for name, key in (("plan", lambda pid: conv[pid]["plan"]), ("status", lambda pid: conv[pid]["status"]),
                              ("stage", lambda pid: band((probs[pid].get("meta") or {}).get("stage"))),
                              ("mechanic", lambda pid: conv[pid]["mechanic"]), ("gaps", lambda pid: gaps(conv[pid]))):
                groups = collections.defaultdict(list)
                for x in pairs:
                    groups[key(x[0])].append(x)
                cells = []
                for g, xs in sorted(groups.items(), key=lambda kv: str(kv[0])):
                    h = [(hiro[pid][slot], bk) for pid, slot, _, bk, _ in xs if slot in hiro.get(pid, {})]
                    m = [(sc, bk) for pid, slot, sc, bk, _ in xs if slot in hiro.get(pid, {})]
                    cells.append(f"{g} {len(xs)}: {gbench.geo_ratio([(x[2], x[3]) for x in xs]):.3f}"
                                 + (f" (hiro {gbench.geo_ratio(h):.3f} / ours {gbench.geo_ratio(m):.3f})" if h else ""))
                print(f"   by {name}: " + "; ".join(cells))
            per = collections.defaultdict(list)
            for pid, slot, sc, bk, r in pairs:
                per[pid].append((sc, bk, slot, r))
            ranked = sorted(per.items(), key=lambda kv: gbench.geo_ratio([(x[0], x[1]) for x in kv[1]]) or 0)
            print(f"   worst {a.worst}:")
            for pid, xs in ranked[: a.worst]:
                rt = gbench.geo_ratio([(x[0], x[1]) for x in xs]) or 0
                h = [(hiro[pid][x[2]], x[1]) for x in xs if x[2] in hiro.get(pid, {})]
                print(f"     {rt:.3f} {pid} {probs[pid].get('name')} {conv[pid]['plan']} {conv[pid]['mechanic']}"
                      + (f" hiro {gbench.geo_ratio(h):.3f}" if h else "") + f" [{conv[pid]['status']}] "
                      + "; ".join(conv[pid]["reasons"])[:200])
            for pid, xs in per.items():
                e = results.setdefault(f"{s}/{pid}", {})
                rt = gbench.geo_ratio([(x[0], x[1]) for x in xs])
                think_d = statistics.fmean(x[3]["think"] / max(1, x[3]["decisions"]) for x in xs)
                e[solver if budget == 1 else f"{solver}@{budget:g}"] = {"budget": budget, "scores": {str(x[2]): x[0] for x in xs}, "ratio": rt,
                             "mean": statistics.fmean(x[0] for x in xs), "think": round(think_d, 3)}
                if solver == "race":
                    e["miss"] = miss_tags(conv[pid], conv[pid]["plan"], rt, think_d)
        if errors:
            print(f"   {len(errors)} games failed: " + "; ".join(f"{r['id']}/{r['slot']} {r['error'][:80]}" for r in errors[:5]))
    p = gbench.results_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    old = gbench.load_results() if p.is_file() else {}
    p.write_text(json.dumps({**old, **results}, ensure_ascii=False))
    print(f"\nwrote {p} ({len(results)} problems)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--sets", default=",".join(gbench.SETS))
    c = sub.add_parser("convert")
    c.add_argument("--sets", default=",".join(gbench.SETS))
    c.add_argument("--list", action="store_true", help="list each unconvertible problem with its reasons")
    r = sub.add_parser("run")
    r.add_argument("--set", required=True, choices=gbench.SETS)
    r.add_argument("--solvers", default="race")
    r.add_argument("--budget", type=float, default=1.0)
    r.add_argument("--slots", default="0", help="seed slots, comma-separated (hiro's published run used slot 0)")
    r.add_argument("--status", default="ok,approx")
    r.add_argument("--only", default="", help="problem ids, comma-separated")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--jobs", type=int, default=3)
    p = sub.add_parser("report")
    p.add_argument("--sets", default=",".join(gbench.SETS))
    p.add_argument("--worst", type=int, default=15)
    a = ap.parse_args()
    if a.cmd == "fetch":
        for s in sets_arg(a.sets):
            d = gbench.fetch(s)
            print(f"{s}: {len(d['problems'])} problems, best-known {(d['best_known'] or {}).get('run')}, "
                  f"hiro {(d['hiro'] or {}).get('run')} → {gbench.root() / (s + '.json')}")
    elif a.cmd == "convert":
        cmd_convert(a)
    elif a.cmd == "run":
        cmd_run(a)
    else:
        cmd_report(a)


if __name__ == "__main__":
    main()
