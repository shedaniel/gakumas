#!/usr/bin/env python3
"""Back-fill saved stage configs' events from master data (gk.exam.master), keeping the read as `events_ocr`.

    GK_DATA=<data dir> server/.venv/bin/python tools/exam/master_stages.py [--stages DIR] [--write]

For each <idol>-<stage>.json: the master schedule that fits the events read, the turns it adds or moves (turn 1's
event is never read off the schedule popup) and what the read got wrong; with --write the file gets the master
events, `events_ocr`, `master` (source, schedule, notes, the stage's P items), `rivals` and `target`, and is
recompiled. Needs `tools/exam/masterdata.py` run first.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import master  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default=str(master.master_dir().parent / "road" / "stages"))
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    road = master.load_road()
    if not road:
        sys.exit("no master data: run tools/exam/masterdata.py first")
    for p in sorted(Path(a.stages).glob("*.json"), key=lambda p: (p.stem.rsplit("-", 1)[0], p.stem.rsplit("-", 1)[-1].zfill(3))):
        config = json.loads(p.read_text())
        prefer = master.idol_binding(Path(a.stages), config.get("idol"))
        m = master.match_stage(config, road, prefer)
        if not m:
            print(f"{p.name}: no master match")
            continue
        new = compile_stage(master.apply_master(config, m, road))
        read = {int(t): v for t, v in new["events_ocr"].items()}
        added = [t for t in m["events"] if t not in read]
        dropped = [t for t in read if t not in m["events"]]
        print(f"{p.name}: {m['key']} stage {m['stage']} (fit {m['score']}), target {new.get('target')}; "
              f"turns added {added}, dropped {dropped}")
        for n in m["notes"]:
            print("   ", n)
        for t in added:
            print(f"    + T{t} {m['events'][t]}  →  {new['rules']['event_text'][str(t)]}")
        if new["rules"]["partial"]:
            print("    partial:", new["rules"]["partial"])
        if a.write:
            p.write_text(json.dumps(new, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
