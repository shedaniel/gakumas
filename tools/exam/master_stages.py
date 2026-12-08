#!/usr/bin/env python3
"""Check saved stage configs against master data (gk.exam.master) and keep what it says as `reference`.

    GK_DATA=<data dir> server/.venv/bin/python tools/exam/master_stages.py [--stages DIR] [--write]

For each <idol>-<stage>.json: the master schedule that fits the events read, the turns the read lacks (turn 1's
event shows on the schedule popup never) and what the read got wrong. With --write the file gets a `reference`
block (gk.exam.master.reference: source, schedule, notes, missing, events, items, rivals, target) and nothing
else changes: `events` stays what the screen showed. A file from the old back-fill (master events in `events`,
the read in `events_ocr`, top-level `master` / `rivals` / `target`) gets its read back in `events` and the rest
moved under `reference`, and is recompiled. Master data is a check only (docs/architecture.md, Master data);
offline studies may use the reference events with `replay.py --reference` / `fidelity.py --reference`.
Needs `tools/exam/masterdata.py` run first.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import master  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402


def migrate(config: dict) -> dict:
    """An old back-filled config with the read back in `events` and the master fields out of the top level."""
    if "events_ocr" not in config:
        return config
    out = {k: v for k, v in config.items() if k not in ("events_ocr", "master", "rivals", "target", "rules")}
    out["events"] = dict(config["events_ocr"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default=str(master.master_dir().parent / "road" / "stages"))
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    road = master.load_road()
    if not road:
        sys.exit("no master data: run tools/exam/masterdata.py first")
    for p in sorted(Path(a.stages).glob("*.json"), key=lambda p: (p.stem.rsplit("-", 1)[0], p.stem.rsplit("-", 1)[-1].zfill(3))):
        old = json.loads(p.read_text())
        config = migrate(old)
        prefer = master.idol_binding(Path(a.stages), config.get("idol"))
        m = master.match_stage(config, road, prefer)
        if not m:
            print(f"{p.name}: no master match")
            new = config
        else:
            ref = master.reference(config, m, road)
            new = {**config, "reference": ref}
            read = {int(t) for t in config.get("events") or {}}
            print(f"{p.name}: {m['key']} stage {m['stage']} (fit {m['score']}), target {ref.get('target')}; "
                  f"master turns not read {[t for t in m['events'] if t not in read]}")
            for n in m["notes"]:
                print("   ", n)
            for t, e in ref["missing"].items():
                print(f"    T{t} only in master data: {e}")
        if a.write and new != old:
            p.write_text(json.dumps(compile_stage(new), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
