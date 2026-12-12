"""Replay the failed W9 training decision without connecting to the controller."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import produce
from gk.agent.scene import View
from gk.config import CONFIG
from gk.exam import resolve


def archived(data: Path):
    archive = data / "produce"
    scene = archive / "reviews" / "20261212-reopen-w9start.json"
    view = View.parse(json.loads(scene.read_text())["payload"])
    frame = cv2.imread(str(scene.with_suffix(".jpg")))
    path, = (archive / "runs").glob("20261212-143532*.json")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    steps = {row["step"]: row for row in map(json.loads, path.with_suffix(".jsonl").read_text().splitlines()) if "step" in row}
    failed = steps[35]
    assert failed["training"]["ranked"] == [] and failed["training"]["min_cost"] is None
    assert failed["recommendation"]["best"]["kind"] == "exit"
    assert steps[36]["recommendation"]["best"]["kind"] == "confirm_exit"
    assert state.stats == failed["stats"] and state.p_points == failed["p_points"] == 410
    assert state.week == failed["week"] == 9 and frame is not None
    return state, view, frame, steps


def opening_estimate(data, state, steps):
    # Sensitivity check only. Two counts match, but battle-only upgrades can expire.
    trace, = (data / "road" / "traces").glob("*-produce-lesson-1797084408.config.json")
    cfg = json.loads(trace.read_text())
    scan = cfg["deck_read"]
    assert cfg["idol"] == state.idol and scan["opening"] and scan["turn_at_scan"] == 1
    assert len(scan["passes"]) == 2 and all(p["counts"] == p["observed"] == scan["counts"]
                                             and p["tab_count"] == len(cfg["deck"]) for p in scan["passes"])
    additions = [s["recommendation"]["pick"] for i, s in steps.items() if i < 35 and s.get("planned_tap")
                 and (s.get("recommendation") or {}).get("action") == "confirm_card"]
    assert len(additions) == 1 and additions[0] in state.deck
    state.deck = [resolve.rules_canonical("card", c) for c in cfg["deck"]] + additions
    assert all(state.deck)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=128)
    args = parser.parse_args()
    for source in ("persisted", "opening estimate"):
        state, view, frame, steps = archived(CONFIG.data)
        if source == "opening estimate":
            opening_estimate(CONFIG.data, state, steps)
        run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=CONFIG.data)),
                              frame=lambda: asyncio.sleep(0, result=frame))
        report = asyncio.run(produce._scout_live_scene(run, view, state, args.deals, produce.ProduceGuard()))
        audit = report["parsed"]["training"]
        best = report["recommendation"]["best"]
        print(json.dumps(dict(source=source, drinks=state.drinks, best=best, **audit), ensure_ascii=False))
        assert best["kind"] == "select_custom_card" and produce._anchored_tap(view, report["planned_tap"])
        assert len(audit["ranked"]) == 12 and len(audit["disabled"]) == 2


if __name__ == "__main__":
    main()
