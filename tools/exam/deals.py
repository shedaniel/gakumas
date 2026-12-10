#!/usr/bin/env python3
"""Rebuild the アイドルへの道 deal files (data/road/deals/<idol>-<stage>.json) from every road trace, and report
whether each deal really is fixed: tries of the same deal whose read draws disagree before the reshuffle. It also
predicts each try's reshuffles from the other tries of its deal (deals.predict_reshuffle) and scores them.

    server/.venv/bin/python tools/exam/deals.py [--data DIR] [--idol NAME] [--dry]

A trace counts when it has its .config.json snapshot (the deck read in battle) and starts at turn 1. The road
agent adds each battle itself when it ends (road.record_deal); this rebuilds them all, e.g. after a change to
gk.exam.deals. GK_DATA picks the data directory when --data is not given. docs/architecture.md, Fixed deals.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import deals  # noqa: E402
from gk.exam.traces import read_file, snapshot_path  # noqa: E402


def agree(a: list, b: list) -> tuple[int, int]:
    """(positions both read, positions where they differ) of two tries' draws."""
    both = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    return len(both), sum(x != y for x, y in both)


def lcs(a: list, b: list) -> int:
    """Longest common subsequence: draws predicted in order, so a card one read missed costs only itself."""
    dp = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b):
            prev, dp[j + 1] = dp[j + 1], prev + 1 if x == y else max(dp[j + 1], dp[j])
    return dp[-1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("GK_DATA", "data")))
    ap.add_argument("--idol")
    ap.add_argument("--dry", action="store_true", help="report only, write nothing")
    a = ap.parse_args()
    tdir, out = a.data / "road" / "traces", a.data / "road" / "deals"
    recs: dict[tuple[str, str], dict] = {}
    held = [[0, 0], [0, 0]]   # [other pile of the same size, the same pile]: [hits, draws]
    for p in sorted(tdir.glob("*.jsonl")):
        snap = snapshot_path(p)
        if not snap.is_file():
            continue
        config = json.loads(snap.read_text())
        idol, stage = config.get("idol"), config.get("stage")
        if not idol or stage is None or (a.idol and idol != a.idol):
            continue
        rows, marks = read_file(p)
        rec = recs.setdefault((idol, str(stage)), {"idol": idol, "stage": stage, "deals": {}})
        deals.add_trace(rec, p.name, rows, marks, config)
    for (idol, stage), rec in sorted(recs.items()):
        for key, d in rec["deals"].items():
            tries = d["tries"]
            first = [t["draws"][:3] for t in tries if len(t["draws"]) >= 3]
            pairs = [agree(x["draws"], y["draws"]) for i, x in enumerate(tries) for y in tries[i + 1:]]
            n, diff = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
            print(f"{idol}-{stage} {key[:60]}: {len(tries)} tries, order {len(d['order'])}/{len(d['deck'])}, "
                  f"openings {'same' if len({tuple(f) for f in first}) <= 1 else 'DIFFER'}, "
                  f"same-position draws read in both {n}, differing {diff} (a missed card shifts its turn), scores "
                  + " ".join(f"{deals.outcome(t):,.0f}" for t in tries))
            for i, t in enumerate(tries):   # held-out check of predict_reshuffle on the other tries
                others = tries[:i] + tries[i + 1:]
                for k, r in enumerate(t.get("reshuffles") or []):
                    same = any(len(x.get("reshuffles") or []) > k and x["reshuffles"][k]["src"] == r["src"]
                               for x in others)
                    pred = deals.predict_reshuffle(others, k, r["src"])
                    n = len(r["got"]) if pred else 0
                    if n:
                        hit = lcs(pred, r["got"])
                        held[same][0] += hit
                        held[same][1] += n
                        print(f"  reshuffle {k + 1} of {t['trace']} (pile {len(r['src'])}, "
                              f"{'same pile' if same else 'same size'}): {hit}/{n} draws predicted in order")
        if not a.dry:
            out.mkdir(parents=True, exist_ok=True)
            deals.path(out, idol, stage).write_text(json.dumps(rec, ensure_ascii=False, indent=1))

    for same, (hit, n) in reversed(list(enumerate(held))):
        if n:
            print(f"reshuffles predicted from another try's {'same pile' if same else 'pile of the same size'}: "
                  f"{hit}/{n} draws in order (longest common subsequence)")


if __name__ == "__main__":
    main()
