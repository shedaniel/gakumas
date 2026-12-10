#!/usr/bin/env python3
"""Rebuild the アイドルへの道 deal files (data/road/deals/<idol>-<stage>.json) from every road trace, and report
whether each deal really is fixed: tries of the same deal whose read draws disagree before the reshuffle.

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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("GK_DATA", "data")))
    ap.add_argument("--idol")
    ap.add_argument("--dry", action="store_true", help="report only, write nothing")
    a = ap.parse_args()
    tdir, out = a.data / "road" / "traces", a.data / "road" / "deals"
    recs: dict[tuple[str, str], dict] = {}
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
        if not a.dry:
            out.mkdir(parents=True, exist_ok=True)
            deals.path(out, idol, stage).write_text(json.dumps(rec, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
