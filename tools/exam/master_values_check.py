#!/usr/bin/env python3
"""Check the values copied from master data into code (gk.exam.master_values) against the master extract.

    GK_DATA=<data dir> server/.venv/bin/python -I tools/exam/master_values_check.py [--all]

Prints whether the extract is the pinned commit's (gk.exam.master.stale), then every registry entry that differs
from it (--all: every entry), and exits 1 when one differs that is not a known, accepted difference. Such a value
needs a manual update in the code it names (and a trace check: most are engine rules). Read only.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import master, master_values  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    road = master.load_road()
    if not road:
        print("no master extract: run tools/exam/masterdata.py first")
        return 2
    if why := master.stale(road):
        print("warning:", why)
    rows = master_values.check(road)
    bad = master_values.problems(road)
    for r in rows:
        if a.all or not r["ok"]:
            tag = "ok" if r["ok"] else "known" if r["known"] else "UPDATE"
            print(f"  [{tag}] {r['name']} = {r['code']!r}, master {r['master']!r} ({r['field']})"
                  + (f": {r['known']}" if r["known"] else ""))
    print(f"master values: {len(rows)} registered, {len(bad)} need a manual update")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
