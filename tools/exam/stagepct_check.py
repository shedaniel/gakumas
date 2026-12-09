#!/usr/bin/env python3
"""Check gk.exam.stagepct against every stage % the agent has read, offline.

    GK_DATA=<data dir> server/.venv/bin/python tools/exam/stagepct_check.py [--idol NAME] [--all]

Needs the master extract with `exam_configs` (tools/exam/masterdata.py). For each catalogue
($GK_DATA/road/memories/<idol>.json) it computes every preview read (the Main alone, ref_main + one Sub) on the
catalogue's stage, every whole-set read saved by the road agent ($GK_DATA/road/memsets/<idol>-<stage>-*-reads.json,
stats as read) and the setup read of each saved stage ($GK_DATA/road/stages/<idol>-<N>.json `mults`). A saved
stage does not say which set was formed, so it counts as matched when some set of the catalogue (a Main and up to
3 of the first 8 Subs) gives exactly its %. It also checks that each `as_sub` stat is floor(`as_main` / 5).
Prints, per source, the exam config used (and how it was found) and the residuals (computed − read, in %);
--all prints every sample.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.exam import master, memsets, stagepct  # noqa: E402

T = memsets.TYPES


def data_dir() -> Path:
    return Path(os.environ.get("GK_DATA") or ROOT / "data")


def residuals(table, samples) -> list[tuple]:
    return [(st, got, tuple(c - g for c, g in zip(table.pct(st), got))) for st, got in samples]


def report(tag: str, table, rows: list[tuple], show: bool) -> int:
    bad = [r for r in rows if any(r[2])]
    hist = Counter(d for r in rows for d in r[2])
    t = table.describe()
    print(f"{tag}: {len(rows)} samples, {len(rows) - len(bad)} exact; residual counts {dict(sorted(hist.items()))}"
          f"  [{t['config']} {t['how']}: {t['basis']}]")
    for st, got, d in rows if show else bad:
        print(f"    stats {list(st)} read {list(got)}% residual {list(d)}")
    return len(bad)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--idol", action="append")
    ap.add_argument("--all", action="store_true", help="print every sample, not only the misses")
    a = ap.parse_args()
    road = master.load_road(data_dir() / "master" / "road.json")
    if not road or not road.get("exam_configs"):
        sys.exit("no exam_configs in the master extract: run tools/exam/masterdata.py")
    mdir = data_dir() / "road" / "memories"
    idols = a.idol or sorted(p.stem for p in mdir.glob("*.json"))
    misses = 0
    for idol in idols:
        cat = memsets.load_catalogue(mdir / f"{idol}.json")
        mems = memsets.memories(cat)
        samples = memsets.pct_samples(cat)
        share = [(k, x) for k, m in mems.items() if m.as_main and m.as_sub for x in T
                 if m.as_main.get(x) is not None and m.as_sub.get(x) is not None]
        off = [(k, x) for k, x in share if mems[k].as_sub[x] != stagepct.sub_share(mems[k].as_main[x])]
        print(f"\n{idol}: Sub share floor(stat / 5) holds on {len(share) - len(off)} of {len(share)} as_sub stats"
              + (f"; off: {off}" if off else ""))
        stage = cat.get("stage")
        if stage is not None and samples.get(stage):
            table, _ = stagepct.resolve(road, idol, stage, {})
            if table:
                misses += report(f"  catalogue stage {stage} (config found without these reads)", table,
                                 residuals(table, samples[stage]), a.all)
            ident, warn = stagepct.resolve(road, idol, stage, samples)
            for w in warn:
                print("  warning:", w)
            if ident and not table:
                misses += report(f"  catalogue stage {stage} (config identified from these reads)", ident,
                                 residuals(ident, samples[stage]), a.all)
            elif ident:
                print(f"  identified from the reads: {ident.config.key}"
                      + (" (the same)" if ident.config == table.config else " (DIFFERENT)"))
                misses += ident.config != table.config
        for f in sorted((data_dir() / "road" / "memsets").glob(f"{idol}-*-reads.json")):
            st = int(f.name.split("-")[1])
            reads = json.loads(f.read_text())
            rows = [(tuple(r[x] for x in T), tuple(r[f"{x}_pct"] for x in T)) for r in reads.values()
                    if all(r.get(x) is not None and r.get(f"{x}_pct") is not None for x in T)]
            table, warn = stagepct.resolve(road, idol, st, {k: v for k, v in samples.items() if k != st})
            if table and rows:
                misses += report(f"  {f.name}", table, residuals(table, rows), a.all)
        sets = []
        for k, m in mems.items():
            if not memsets.can_main(m):
                continue
            pool = [x for x in mems if x != k and memsets.can_sub(mems[x])][:8]
            for n in range(4):
                for subs in itertools.combinations(pool, n):
                    s = memsets.set_sums(mems, memsets.MemSet(k, tuple(subs)))
                    sets.append(tuple(s[x] for x in T))
        for f in sorted((data_dir() / "road" / "stages").glob(f"{idol}-*.json")):
            cfg = json.loads(f.read_text())
            mu, st = cfg.get("mults"), cfg.get("stage")
            if not mu or not isinstance(st, int):
                continue
            want = tuple(round(mu[x] * 100) for x in T)
            table, _ = stagepct.resolve(road, idol, st, {k: v for k, v in samples.items() if k != st})
            if not table:
                print(f"  stage {st}: no exam config")
                continue
            hit = next((s for s in sets if table.pct(s) == want), None)
            misses += hit is None
            print(f"  stage {st} setup read {list(want)}%: "
                  + (f"a catalogue set with stats {list(hit)} gives it" if hit else "NO catalogue set gives it")
                  + f"  [{table.config.key} {table.how}]")
    print(f"\n{misses} misses")
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
