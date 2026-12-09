#!/usr/bin/env python3
"""Check the road agent's local frame signals on captured battle frames (docs/architecture.md, Battle timing,
third pass). Read-only: it never taps.

  python3 tools/agent/hud_still.py capture DIR 1200      # frames at 10 Hz from /api/frame.jpg during a battle
  GK_DATA=<data dir> server/.venv/bin/python tools/agent/live_signals.py DIR [--ocr N]

For every distinct frame: `road.skip_shown` (the SKIP button's text row) and `road.tooltip_box` (the selected
card's detail box). With --ocr N it also reads, on N random frames, the HUD's SKIP region as the agent does
(`ocr_regions`, GK_OCR_URL or the local recogniser) and counts how often the two agree, and reads the title of
every detail box found (as `select_card` does) with the catalogue name it matches.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
import types
from collections import Counter
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import road  # noqa: E402
from gk.agent.reader import Reader  # noqa: E402
from gk.agent.scene import norm  # noqa: E402


def distinct(d: Path) -> list[Path]:
    out, last = [], None
    for p in sorted(d.iterdir()):
        data = p.read_bytes()
        if data != last:
            out.append(p)
            last = data
    return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--ocr", type=int, default=0, help="frames to check against OCR (0: none)")
    a = ap.parse_args()
    frames = distinct(a.dir)
    boxes = [(p, b) for p in frames if (b := road.tooltip_box(cv2.imread(str(p)))) is not None]
    shown = sum(road.skip_shown(cv2.imread(str(p))) for p in frames)
    print(f"{len(frames)} distinct frames: SKIP shown on {shown}, a detail box on {len(boxes)}")
    if not a.ocr:
        return
    from gk.exam.effects import load_cards

    r = types.SimpleNamespace(service=types.SimpleNamespace(reader=Reader()))
    agree = Counter()
    for p in random.Random(0).sample(frames, min(a.ocr, len(frames))):
        f = cv2.imread(str(p))
        got = await road.ocr_regions(r, f, {"skip": road.HUD["skip"]})
        ocr = any("SKIP" in norm(e["text"]).upper() for e in got["skip"])
        agree[(ocr, road.skip_shown(f))] += 1
    print("SKIP (ocr, local):", dict(agree))
    names = sorted(load_cards())
    for p, (top, _) in boxes:
        got = await road.ocr_regions(r, cv2.imread(str(p)), {"title": (80, top + 4, 345, 40)})
        title = "".join(e["text"] for e in got["title"] if e["box"][1] + e["box"][3] / 2 < top + 31)
        print(f"{p.name} box top {top}: {title} → {road.best_name(title, names)[0]}")


if __name__ == "__main__":
    asyncio.run(main())
