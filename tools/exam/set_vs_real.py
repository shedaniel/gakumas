#!/usr/bin/env python3
"""A memory set's predicted score next to what the game gave it: the set ranker's race (memsets.py) on the set's
battle config, in variants, against the finals the road agent saw for that stage.

    GK_DATA=… server/.venv/bin/python tools/exam/set_vs_real.py --idol 氷渡香名江 --stage 24 [--set KEY]
        [--seeds 16] [--rollouts 32,256] [--jobs 6]

The set (default: the ranker's ステージ総合力 top, `baseline` in the newest data/road/memsets/<idol>-<stage>-*.json)
is built as the ranker builds it (tools/exam/memsets.py: master bases, the catalogue, the computed stage %), then
played by `memsets._race` (the real search, `--rollouts` a decision) on `--seeds` seeds, in these variants:

  ranked       the config the ranker played: its turn types drawn per seed from the 審査基準 counts
  +items       with every stage P item master data has for the stage (road.json before masterdata.py's PITEM fix
               kept only the first: stage 24's 「ターンスキップ時、次のターン、スキルカードを引く」 was missing)
  real turns   +items on each real battle's turn types (from its trace's rows; the battles of this stage whose
               hands fit the set's deck), seeds split over them

The real finals are the stage file's `rivals_seen` ("ours", the result screen) and, for traces without one, the
engine's free-running replay of the trace (traces.run, which ends on the game's exact final when the model is
right). Prints mean / p10 / p50 / p90 per variant and rollouts. GK_DATA picks the data directory.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools" / "exam"))

import memsets as tm  # noqa: E402  (tools/exam/memsets.py: bases)
from divergence import _master_stage_items, memset_config  # noqa: E402
from gk.exam import master, memsets, stagepct  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402
from gk.exam.traces import config_for, read_rows, run  # noqa: E402


def summary(xs: list[float]) -> str:
    q = statistics.quantiles(xs, n=10) if len(xs) > 1 else [xs[0]] * 9
    return (f"mean {statistics.mean(xs):>9,.0f}  p10 {q[0]:>9,.0f}  p50 {statistics.median(xs):>9,.0f}  "
            f"p90 {q[8]:>9,.0f}  (n {len(xs)})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(ROOT / "data"))
    ap.add_argument("--idol", required=True)
    ap.add_argument("--stage", type=int, required=True)
    ap.add_argument("--set", help="the set key (Main + Sub + …); default the ranker's baseline")
    ap.add_argument("--seeds", type=int, default=16)
    ap.add_argument("--rollouts", default="32")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--variants", default="ranked,+items,real turns")
    a = ap.parse_args()
    data = Path(a.data)
    os.environ["GK_DATA"] = str(data)

    ranked = sorted((data / "road" / "memsets").glob(f"{a.idol}-{a.stage}-*.json"))
    res = json.loads(ranked[-1].read_text()) if ranked else {}
    base = res.get("baseline")
    key = a.set or (base.get("key") if isinstance(base, dict) else base)
    if not key:
        sys.exit("no --set and no ranker result with a baseline")
    cat = memsets.load_catalogue(data / "road" / "memories" / f"{a.idol}.json")
    mems = memsets.memories(cat)
    road = master.load_road(data / "master" / "road.json")
    s = memsets.parse_set_key(key)
    bases, _ = tm.bases(road, a.idol, a.stage, {mems[s.main].plan}, 1)
    table, _ = stagepct.resolve(road, a.idol, a.stage, memsets.pct_samples(cat, None, a.stage))
    cfg = memsets.set_config(mems, s, bases, memsets.StatModel.fit(mems), cat.get("basics"), table=table)
    schedule = bases[mems[s.main].plan]["estimate"]["schedule"]
    all_items = _master_stage_items(data, schedule, a.stage)
    main_items = cfg["items"][:len(mems[s.main].items)]
    plus = {**{k: v for k, v in cfg.items() if k != "rules"}, "items": main_items + all_items}
    plus = compile_stage(plus)
    print(f"{a.idol} stage {a.stage}, set {key}")
    print(f"  mults {cfg['mults']}, 体力 {cfg['stamina']}, schedule {schedule}")
    print(f"  ranked items: {len(cfg['items'])}; master stage items: {[' '.join(x) for x in all_items]}")

    # the real battles of this set
    seen = []   # result screens: the stage file's, and the unknown-stage file's (an -x- trace's battle)
    for f in (data / "road" / "stages" / f"{a.idol}-{a.stage}.json", data / "road" / "stages" / f"{a.idol}-x.json"):
        if f.is_file():
            seen += json.loads(f.read_text()).get("rivals_seen") or []
    real = []
    for p in sorted((data / "road" / "traces").glob(f"{a.idol}-*.jsonl")):
        rows = read_rows(p)
        if not rows or rows[0]["turn"] != 1:
            continue
        mcfg, why = memset_config(p, rows, data)
        if mcfg is None or memsets.parse_set_key(why) != s:
            continue
        after = [x for x in seen if 0 < x["t"] - rows[-1]["t"] < 900]   # the first result after its last play
        got = min(after, key=lambda x: x["t"])["ours"] if after else None
        own, _ = config_for(p, rows, data / "road" / "stages")
        rcfg = compile_stage({k: v for k, v in (own or mcfg).items() if k != "rules"})
        eng = run(rows, rcfg)[-1]["engine"] if (rows[-1].get("turns_left") or 99) <= 1 else None
        real.append((p.name, got, eng, mcfg["turns"]))
    print("  real battles:")
    for name, got, eng, _ in real:
        print(f"    {name}: result screen {got if got is not None else '-'}, engine replay of its plays "
              f"{eng if eng is not None else '- (trace stops early)'}")
    finals = [g if g is not None else e for _, g, e, _ in real if (g if g is not None else e) is not None]
    if finals:
        print(f"    mean of the real finals: {statistics.mean(finals):,.0f}")

    runner = memsets.Runner(a.jobs)
    try:
        for ro in (int(x) for x in a.rollouts.split(",")):
            for v in a.variants.split(","):
                if v == "ranked":
                    work = [(cfg, i, ro, "race", "mean") for i in range(a.seeds)]
                elif v == "+items":
                    work = [(plus, i, ro, "race", "mean") for i in range(a.seeds)]
                elif v == "real turns":
                    turned = [{**plus, "turns": t, "type_counts": None} for *_, t in real if "?" not in t]
                    if not turned:
                        continue
                    work = [(turned[i % len(turned)], i, ro, "race", "mean") for i in range(a.seeds)]
                else:
                    continue
                print(f"  {v:<11} rollouts {ro:>4}: {summary(runner.race(work))}", flush=True)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
