"""Offline popup scheduling benchmark with archived remote OCR results and timings."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"server"))
from gk.agent import road
from gk.config import CONFIG


def window(lines, count):
    """Card tab to P-item tab, and card tab through the request to close."""
    start, items, report = None, None, None
    for line in lines:
        if not line.startswith("2026-12-13 01:"):
            continue
        if f"tap 「スキルカード({count})」" in line:
            items, report = None, None
            start=datetime.strptime(line[:23],"%Y-%m-%d %H:%M:%S,%f")
        elif start and "INFO read_piles: {" in line:
            report = json.loads(line.split("INFO read_piles: ",1)[1])
        elif report and "tap 「Pアイテム」" in line:
            items=datetime.strptime(line[:23],"%Y-%m-%d %H:%M:%S,%f")
        elif items and "close 所持スキルカード" in line:
            end=datetime.strptime(line[:23],"%Y-%m-%d %H:%M:%S,%f")
            assert report["complete"] and report["tab_count"] == count
            return report["pages"], (items-start).total_seconds(), (end-start).total_seconds()
    raise ValueError("missing W12 scan markers")


class Playback:
    """Deliver logged OCR responses after their original service times, optionally scaled."""
    def __init__(self, pages, speed, parallel):
        self.pages, self.speed, self.pos = pages, speed, 0
        self.road_produce = parallel
        self.service = SimpleNamespace(reader=self)
        self.remote_up = True

    def __call__(self, index):
        page = self.pages[index]
        time.sleep(page["ms"]/1000/self.speed)
        return page

    async def frame(self):
        return self.pos

    async def wheel(self, x, y, notches):
        self.pos += 1
        await asyncio.sleep(abs(notches)*.012/self.speed)

    async def nap(self, run, seconds):
        await asyncio.sleep(seconds/self.speed)


async def bench(pages, speed, parallel):
    player = Playback(pages, speed, parallel)
    start = time.perf_counter()
    with patch.object(road, "nap", player.nap):
        result = await road.read_popup_texts(player,len(pages)-1,(None,None),notches=8,to_end=True)
    return result,player.pos,time.perf_counter()-start


def evidence_cost():
    """Time only the synchronous caller. Drain the background encoder outside the interval."""
    import statistics
    from tempfile import TemporaryDirectory
    import cv2
    from gk.agent import produce_evidence
    from gk.agent.produce import ProduceState

    image = cv2.imread(str(CONFIG.data/"produce/reviews/20261212-105104-t5.jpg"))
    if image is None:
        raise ValueError("requires the W4 HUD capture")
    hud = dict(turns_left=4, hp=21, genki=0, score=143, skip=True, frame=image,
               hand=[(n,None) for n in ("眠気","思考の基本","大胆不敵+")])
    with TemporaryDirectory() as root:
        state = ProduceState(run_id="offline-hud",dry_run=False,week=4)
        recorder = produce_evidence.Recorder.start(Path(root),state)
        if recorder is None:
            raise ValueError("recording disabled or unavailable")
        run = SimpleNamespace(road_produce=True,proc=SimpleNamespace(id="produce-play"),produce_evidence=recorder)
        timings = []
        try:
            for _ in range(12):
                start = time.perf_counter()
                road._observed_hud(run,hud,image,time.time())
                timings.append((time.perf_counter()-start)*1000)
                recorder.encoder.submit(lambda:None).result()
        finally:
            recorder.close()
        assert len(list(recorder.folder.glob("hud-*.png"))) == len(timings)
        print(f"HUD evidence caller over {len(timings)} saved frames: "
              f"median {statistics.median(timings):.3f}ms, max {max(timings):.3f}ms")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal",type=Path,help="offline gk-actions journal in cat format for W12")
    parser.add_argument("--speed",type=float,default=1.)
    parser.add_argument("--evidence",action="store_true",help="time local Produce HUD evidence only")
    args=parser.parse_args()
    if args.evidence:
        evidence_cost()
        return
    if not 0<args.speed<=50:
        parser.error("speed must be in (0, 50]")
    pages=[]
    for seq in range(11337,11349):
        path,=(CONFIG.data/"produce/reviews").glob(f"*-final-tail-{seq}-*.json")
        page=json.loads(path.read_text())["payload"]
        assert page["by"]=="remote" and page["ms"]>0
        pages.append(page)
    first=asyncio.run(bench(pages,args.speed,False))
    second=asyncio.run(bench(pages,args.speed,True))
    assert first[:2]==second[:2]
    print(f"Replay x{args.speed:g}: {len(first[0])} page reads, {first[1]} wheels, identical outputs")
    print(f"Single {first[2]:.3f}s, remote overlap {second[2]:.3f}s, saving {100*(1-second[2]/first[2]):.1f}%")
    if args.journal:
        lines=args.journal.read_text().splitlines()
        for n in (21,22):
            total, card_s, close_s=window(lines,n)
            print(f"W12 tab {n}: {total} pages, card window {card_s:.3f}s, through close request {close_s:.3f}s")
        spans=[(int(m[1]),int(m[2])) for line in lines if (m:=re.search(
            r"exam settle: .*?'roi_ms': (\d+), 'scene_ms': (\d+)",line))]
        if spans:
            print(f"Logged settle intervals {len(spans)}. Inclusive ROI {sum(x for x,_ in spans)/1000:.2f}s"
                  f", additional scene {sum(y for _,y in spans)/1000:.2f}s. Includes retries.")


if __name__=="__main__":
    main()
