#!/usr/bin/env python3
"""Replay a whole road battle in the engine from turn 1, free-running, and compare with the HUD per turn.

    server/.venv/bin/python tools/exam/replay.py --trace '氷渡香名江-19-*' [--config STAGE] [--drop-event 15 --drop-event 17]
        [--skip T:card[=other] ...] [--sync-status] [--think SECONDS]

The replay itself is gk.exam.traces.run (the console's Replays view runs the same). The stage config is the
trace's `.config.json` snapshot, else data/road/stages/<idol>-<stage>.json, else (an -x- trace) the idol's stage
file that fits its turns; `--config` names a stage file instead. A trace that starts mid-battle starts the engine
synced to its first row.

Unlike fidelity.py (which re-syncs the mirror to every HUD read, so it checks one step at a time), this
keeps the engine's own 体力 / 元気 / score / statuses from the start and only takes the hand from the
trace (the draws are luck) and the card that really left the hand. So it shows where the engine's
battle drifts from the game's and by how much, turn by turn. `--drop-event` removes an event turn from
the stage config (a schedule misread), `--skip T:card` marks a play that did not land and `--skip T:card=other` one
whose tap played another card (fidelity.py notes those), `--sync-status` re-syncs 集中 / 好調 / 絶好調 to each turn's status list (score stays free); `--think S`
runs the search for S seconds at each decision of the replayed battle and prints its ranking, flagging a
real play the engine rates below its best (what a decision was worth under the current rules).
GK_DATA picks the data directory.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam.compiler import compile_stage  # noqa: E402
from gk.exam.traces import config_for, read_rows, run  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--trace", required=True, help="glob over trace file names (the first match)")
    ap.add_argument("--config", help="a data/road/stages file stem to replay with (default: the trace's snapshot, "
                    "else its stage file, else a guess)")
    ap.add_argument("--drop-event", type=int, action="append", default=[])
    ap.add_argument("--skip", action="append", default=[],
                    help="T:card, a play that did not land; T:card=other, the tap played another card")
    ap.add_argument("--sync-status", action="store_true")
    ap.add_argument("--reference", action="store_true",
                    help="use the stage's master data events (its `reference` block) instead of the read")
    ap.add_argument("--think", type=float, default=0.0,
                    help="seconds of search at each decision: the engine's best play and the real play's mean")
    a = ap.parse_args()
    data = Path(a.data)
    os.environ.setdefault("GK_DATA", str(data))
    path = sorted((data / "road" / "traces").glob(a.trace + ("" if a.trace.endswith(".jsonl") else ".jsonl")))[0]
    rows = read_rows(path)
    cfg, info = config_for(path, rows, data / "road" / "stages", a.config)
    if cfg is None:
        sys.exit(f"{path.name}: {info['note']}")
    if a.reference:
        from gk.exam.master import with_reference

        cfg = with_reference(cfg)
    for t in a.drop_event:
        cfg["events"].pop(str(t), None)
    cfg.pop("rules", None)
    config = compile_stage(cfg)
    skips = {}
    for x in a.skip:
        t, card = x.split(":", 1)
        card, _, instead = card.partition("=")
        skips[(int(t), card)] = instead

    print(f"{path.name} (config: {' '.join(x for x in (info['source'], info['key']) if x)})")
    if info["note"]:
        print("  " + info["note"])
    for r in run(rows, config, skips, a.sync_status, a.think):
        if r["at"] == "start":
            st = " ".join(f"{n}{e:g}" + ("" if e == g else f"(game {g})") for n, (e, g) in r["status"].items())
            print(f"T{r['turn']:>2} start  engine {r['engine']:>8}  HUD {r['hud'] if r['hud'] is not None else '-':>8}  {st}")
        elif r["at"] == "play" and r["card"] is None:
            print(f"         {r['meant']:<14} (not played: {'not in hand' if r.get('missing') else 'missed tap'})")
        elif r["at"] == "play":
            print(f"         {r['card']:<14} +{r['gain']:<7} → {r['engine']:>8}" + ("" if r["ok"] else "  (engine: not playable)"))
        elif r["at"] == "search":
            flag = "" if r["real"] is None or r["real"] >= r["best_mean"] - 1 else f"  ← real play {r['real']:.0f}"
            print(f"         search: {', '.join(f'{n}={v}' for n, v in r['ranked'])}{flag}")
        elif r["at"] == "turn_end":
            continue
        elif r["at"] == "end":
            print(f"T{r['turn']:>2} end    +{r['gain']} → {r['engine']}")
        else:
            print(f"final engine {r['engine']}")


if __name__ == "__main__":
    main()
