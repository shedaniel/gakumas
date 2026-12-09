#!/usr/bin/env python3
"""Rank an idol's memory sets for one アイドルへの道 stage by simulation, offline (gk.exam.memsets).

    GK_DATA=<data dir> nice -n 19 python3 tools/exam/memsets.py --idol 藤田ことね --stage 24 \
        [--catalogue FILE] [--subs 3] [--cross-plan] [--rank 1] [--seeds 200] [--n0 16] [--seed0 0]
        [--exhaustive 256] [--beam 8] [--pool 32] [--max-sets 2000] [--probe 64] [--finalists 3]
        [--race-seeds 32] [--race-block 8] [--race-z 2] [--rollouts 128] [--solver race]
        [--play-objective mean] [--beyond-limit 0.1] [--jobs 4] [--top 10] [--out result.json] [--configs DIR]
        [--fit-pct]
    … --rerank result.json --measured reads.json   re-rank a result's finalists with the agent's preview reads
        (reads.json: {"<Main> + <Sub> + …": {"vo_pct": 588, "da_pct": 3765, "vi_pct": 1318, "stamina": 54}})

Inputs: the catalogue (default $GK_DATA/road/memories/<idol>.json, docs/research/memory-catalogue.md) and the
master extract ($GK_DATA/master/road.json, tools/exam/masterdata.py). For each plan among the catalogue's
Mains, a base stage config is built the way road_estimate.py builds one: the plan's schedule family
(memsets.PLAN_FAMILY), the variant the idol's saved stages matched on stages ≤ 20, else the scouted one, else
0001; that schedule's events and stage P items; the turn count (road_estimate.TURNS_*); the turn-type counts
from the idol's 審査基準 as recognised from the scout (else 45/33/22, flagged); the rivals; and `target` = the
score that beats the rival at place `--rank`. This is the offline-study use of master data. Every set's stage %
is computed with the stage's exam config (gk.exam.stagepct.resolve: identified from the catalogue's and
--measured reads, else gakumas-bench's capture, else derived from the idol's ladder); without one, or with
--fit-pct, it is fitted from the catalogue reads.

Prints the top sets (keys, multipliers, 体力, the deck against the ステージ総合力 top set, greedy and race
mean / p10 / p90 / P(target)) and how stable the top is; `--out` writes the whole result as JSON.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools" / "exam"))

import road_estimate as re_  # noqa: E402
from gk.exam import master, memsets, stagepct  # noqa: E402


def data_dir() -> Path:
    return Path(os.environ.get("GK_DATA") or ROOT / "data")


def schedule_key(road: dict, idol: str, plan: str, stage: int, scout: dict | None) -> str | None:
    fam = memsets.PLAN_FAMILY.get(plan)
    if not fam:
        return None
    binding = master.idol_binding(data_dir() / "road" / "stages", idol)
    scouted = ((scout or {}).get("reference") or {}).get("schedule")
    tries = []
    if binding and binding.rsplit("-", 1)[0] == fam and stage <= 20:
        tries.append(binding)
    if scouted and scouted.rsplit("-", 1)[0] == fam:
        tries.append(scouted)
    tries += [f"{fam}-0001", f"{fam}-0002"]
    return next((k for k in tries if str(stage) in road["schedules"].get(k, {})), None)


def bases(road: dict, idol: str, stage: int, plans: set[str], rank: int) -> tuple[dict[str, dict], list[str]]:
    """plan → base stage config, and warnings."""
    warn = []
    scout_p = data_dir() / "road" / "scout" / f"{idol}.json"
    scout = json.loads(scout_p.read_text()) if scout_p.is_file() else None
    if scout and scout.get("turns") and scout.get("mults"):
        pattern, w = re_.criteria([t for t in scout["turns"] if t in re_.TYPES],
                                  {k: float(v) for k, v in scout["mults"].items()})
    else:
        pattern, w = "45/33/22", (0.45, 0.33, 0.22)
        warn.append("no scout: 審査基準 taken as 45/33/22")
    known = re_.known_turns(data_dir())
    out = {}
    for plan in sorted(plans):
        key = schedule_key(road, idol, plan, stage, scout)
        if not key:
            warn.append(f"{plan}: no master schedule for stage {stage}")
            continue
        T = re_.turn_count(key, stage, known)
        if not T:
            T = re_.turn_guess(key, stage, known)
            warn.append(f"{plan}: turn count guessed ({T})")
        rv = master.rivals(road, idol, key, stage)
        bar = next((r["max"] + 1 for r in rv if r["place"] == rank), None)
        out[plan] = {"idol": idol, "stage": stage, "turns": ["?"] * T,
                     "type_counts": list(re_.type_counts(T, pattern, tuple(w))),
                     "events": {str(t): x for t, x in master.schedule(road, key, stage).items()},
                     "items": re_.stage_items_of(road, key, stage), "extra_draw": 0, "rivals": rv, "target": bar,
                     "estimate": {"schedule": key, "turns": T, "criteria": pattern, "rank": rank}}
    return out, warn


def fmt(g: dict) -> str:
    if not g:
        return "-"
    p = f" P {g['p_target']:.2f}" if g.get("p_target") is not None else ""
    return f"{g['mean']:>9,.0f} (p10 {g['p10']:>9,.0f} p90 {g['p90']:>9,.0f}{p}, n {g['n']})"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--idol", required=True)
    ap.add_argument("--stage", type=int, required=True)
    ap.add_argument("--catalogue", type=Path)
    ap.add_argument("--subs", type=int, help="Sub slots (default: the catalogue's subs_by_stage, else 3)")
    ap.add_argument("--cross-plan", action="store_true", help="allow Subs from another plan's groups")
    ap.add_argument("--rank", type=int, default=1, help="the rank wanted: target = beat that place's max")
    ap.add_argument("--seeds", type=int, default=200)
    ap.add_argument("--n0", type=int, default=16)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--exhaustive", type=int, default=256)
    ap.add_argument("--beam", type=int, default=8)
    ap.add_argument("--pool", type=int, default=32)
    ap.add_argument("--max-sets", type=int, default=2000)
    ap.add_argument("--probe", type=int, default=64, help="random unplayed sets checked after the local search")
    ap.add_argument("--finalists", type=int, default=3)
    ap.add_argument("--race-seeds", type=int, default=32, help="most race games per finalist (0: no race)")
    ap.add_argument("--race-block", type=int, default=8)
    ap.add_argument("--race-z", type=float, default=2.0, help="stop racing once the top leads by this many SE")
    ap.add_argument("--rollouts", type=int, default=memsets.ROLLOUTS,
                    help="race depth: rollouts a decision for the finalists (default %(default)s)")
    ap.add_argument("--solver", default="race")
    ap.add_argument("--play-objective", default="mean")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--configs", type=Path, help="write the base stage configs here")
    ap.add_argument("--beyond-limit", type=float, default=0.1,
                    help="a set whose fitted %% lies this far past the samples is marked pct_unresolved")
    ap.add_argument("--rerank", type=Path, help="a saved result: rank its finalists again with --measured")
    ap.add_argument("--measured", type=Path, help="JSON: set key → the preview's {vo_pct, da_pct, vi_pct, stamina}")
    ap.add_argument("--fit-pct", action="store_true",
                    help="fit the %% from the catalogue reads instead of computing it from the stage's exam config")
    a = ap.parse_args()
    cat_p = a.catalogue or memsets.memories_dir() / f"{a.idol}.json"
    cat = memsets.load_catalogue(cat_p)
    road = master.load_road(data_dir() / "master" / "road.json")
    if not road:
        sys.exit("no master extract: run tools/exam/masterdata.py")
    mems = memsets.memories(cat)
    plans = {m.plan for m in mems.values() if memsets.can_main(m)}
    b, warn = bases(road, a.idol, a.stage, plans, a.rank)
    for w in warn:
        print("warning:", w)
    if a.configs:
        a.configs.mkdir(parents=True, exist_ok=True)
        for plan, c in b.items():
            (a.configs / f"{a.idol}-{a.stage}-{plan}.json").write_text(json.dumps(c, ensure_ascii=False, indent=1))
    subs = memsets.sub_slots(cat, a.stage, a.subs)
    if a.rerank and not a.measured:
        sys.exit("--rerank needs --measured")
    measured = json.loads(a.measured.read_text()) if a.measured else None
    table = None
    if not a.fit_pct:
        table, tw = stagepct.resolve(road, a.idol, a.stage, memsets.pct_samples(cat, measured, a.stage))
        warn += tw
        for w in tw:
            print("warning:", w)
    kw = {"subs": subs, "cross_plan": a.cross_plan, "seeds": a.seeds, "n0": a.n0, "seed0": a.seed0,
          "race_seeds": a.race_seeds, "race_block": a.race_block, "race_z": a.race_z, "rollouts": a.rollouts,
          "solver": a.solver, "play_objective": a.play_objective, "beyond_limit": a.beyond_limit, "jobs": a.jobs,
          "log": lambda *x: print(*x, flush=True), "stage_table": table, "fit_pct": a.fit_pct}
    if a.rerank:
        res = memsets.rerank(cat, b, json.loads(a.rerank.read_text()), measured, **kw)
    else:
        res = memsets.rank(cat, b, exhaustive=a.exhaustive, beam=a.beam, pool_size=a.pool, max_sets=a.max_sets,
                           probe=a.probe, finalists=a.finalists, **kw)
    res["bases"] = {p: c["estimate"] for p, c in b.items()}
    res["warnings"] = warn
    for what in ("memories_not_main", "memories_not_sub", "implausible_power", "unknown_sub_groups"):
        if res[what]:
            print(f"warning: {what}: {', '.join(res[what])}")
    print(f"\n{a.idol} stage {a.stage}: objective {res['objective']}, target {res['target']}")
    t = res.get("stage_table")
    print(f"stage %: {'exam config ' + t['config'] + ' (' + t['how'] + ': ' + t['basis'] + ')' if t else 'fitted'}")
    rows = [("baseline (ステージ総合力 top)", res["baseline"])] if res["baseline"] else []
    rows += [(f"#{i + 1}", r) for i, r in enumerate(res["sets"][:a.top])]
    for tag, r in rows:
        mult = " ".join(f"{k} {r['mults'][k] * 100:.0f}%" for k in memsets.TYPES)
        flag = "".join(f"  {k} {r['pct_source'][k]}" + (f" +{r['pct_beyond'][k]:.0%}" if r["pct_beyond"][k] else "")
                       for k in memsets.TYPES if r["pct_source"][k] not in ("read", "computed"))
        flag += "  % UNRESOLVED" if r["pct_unresolved"] else ""
        subs = ", ".join(r["subs"]) or "-"
        print(f"\n{tag}: Main {r['main']} + {subs}  [{r['plan']}]  {mult}  体力 {r['stamina']}{flag}")
        if r["deck_vs_power_top"]["in"] or r["deck_vs_power_top"]["out"]:
            print(f"  deck vs top: +{' +'.join(r['deck_vs_power_top']['in']) or ' -'}  "
                  f"-{' -'.join(r['deck_vs_power_top']['out']) or ' -'}")
        print(f"  greedy {fmt(r['greedy'])}")
        if r["greedy_held_out"]:
            print(f"  held   {fmt(r['greedy_held_out'])}")
        if r["race"]:
            print(f"  race   {fmt(r['race'])}")
        for n in r["notes"]:
            print(f"  note: {n}")
    print("\nfinalists (read their preview % and pass them to --rerank):",
          json.dumps(res["finalists"], ensure_ascii=False))
    print("stability:", json.dumps(res["stability"], ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
