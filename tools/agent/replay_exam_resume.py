#!/usr/bin/env python3
"""Replay an interrupted Produce exam through the first decision with no input transport."""
import argparse
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from gk.agent import exam_resume, pile_scan, produce, road
from gk.agent.produce_guard import ProduceGuard
from gk.agent.reader import Reader
from gk.agent.scene import View
from gk.config import CONFIG
from gk.exam import sim, traces
from gk.exam.live import LiveFeed


class Planned(Exception):
    """Stop at the first decision before any controller input."""


async def replay(args, root):
    events = [json.loads(line) for line in args.events.read_text().splitlines()]
    source = next(e["resume"]["exam"] for e in events if e["event"] == "settings")
    expected = next(e["hud"] for e in events if e["event"] == "hud")
    scene = next(e["scene"] for e in events if e["event"] == "scene")
    data = CONFIG.data
    saved = json.loads((data / "produce/runs" / (source + ".json")).read_text())
    state = produce.ProduceState(run_id="offline", dry_run=False, **{
        k: saved[k] for k in ("scenario", "difficulty", "idol", "plan")})
    # Isolate all controller writes, including the resume mark and stage files.
    for name in ("master", "zukan"):
        (root / name).symlink_to((data / name).resolve())
    for sub in ("produce/runs", "road/traces"):
        (root / sub).mkdir(parents=True)
    for segment in [*saved["campaign_sources"], source]:
        shutil.copy(data / "produce/runs" / (segment + ".json"), root / "produce/runs")
    for path in (args.trace, traces.snapshot_path(args.trace), traces.state_snapshot_path(args.trace)):
        shutil.copy(path, root / "road/traces")
    cfg = json.loads(traces.snapshot_path(args.trace).read_text())
    snap = json.loads(traces.state_snapshot_path(args.trace).read_text())
    shutil.copy(args.current, root / "road/current.json")
    schedule = road.schedule_from_pages(json.loads(args.schedule.read_text()))
    frame = cv2.imread(str(args.frame))
    reader = Reader("")

    async def observe(predicate, *, what):
        view = View.parse(dict(scene, ts=time.time()))
        if not predicate(view):
            raise ValueError(what)
        return view

    async def step(message, *unused):
        print(message, flush=True)

    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=root), reader=reader, send=None),
                          args=dict(idol=state.idol, resume_exam=source), scene=observe,
                          frame=AsyncMock(side_effect=frame.copy), step=step)
    state.run_data_dir = root
    guard = ProduceGuard()
    with patch.object(road, "read_schedule", AsyncMock(return_value=schedule)):
        view = await exam_resume.verify(run, root, state, guard, source)
    hud = run.verified_exam_hud
    observed = dict(hud, hand=[n for n, _ in hud["hand"]])
    if any(observed.get(k) != v for k, v in expected.items()):
        raise ValueError("paused HUD differs from resume evidence")
    print("Verified", schedule, expected, flush=True)
    # The paused frame has no pile or status overlay. Model the scan from the
    # saved zones, and leave status effects to the actual snapshot restore.
    s = snap["state"]
    zones = {zone: [s["card_names"][i] for i in s[key]]
             for zone, key in zip(pile_scan.ZONES, ("hand", "deck", "discard", "removed"), strict=True)}
    counts = {k: len(v) for k, v in zones.items()}
    piles = dict(zones, counts=counts, deck_read=dict(zones=zones, counts=counts, complete=True,
                                                    tab_count=sum(counts.values())))

    async def intercept(feed, fn, *values):
        if fn == feed.decide:
            mirror, stats, action, _ = values
            if (action not in sim.legal_actions(mirror) or mirror.genki != expected["genki"]
                    or (mirror.turn, mirror.max_turns, mirror.plays_left)
                    != (s["turn"], s["max_turns"], s["plays_left"])):
                raise ValueError("illegal action or stale battle state")
            print(f"T{mirror.turn}/{mirror.max_turns} plays={mirror.plays_left} shield={mirror.genki}",
                  road.action_name(mirror, action), road.format_ranked(mirror, stats, road.rank_stats(stats)))
            raise Planned

    with (patch.object(road, "read_piles", AsyncMock(return_value=piles)),
          patch.object(road, "read_customs", AsyncMock(return_value=cfg["custom"])),
          patch.object(road, "read_statuses", AsyncMock(return_value=None)),
          patch.object(LiveFeed, "emit", intercept)):
        try:
            await produce._run_battle_handoff(run, state, guard=guard, view=view)
        except Planned:
            return
        raise ValueError("battle ended before a decision")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("events", "trace", "schedule", "frame"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--current", type=Path, default=CONFIG.data / "road/current.json")
    cv2.setNumThreads(1)
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(replay(parser.parse_args(), Path(temp)))
