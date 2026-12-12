"""Replay saved Produce observations through the controller with no input transport."""
import argparse
import asyncio
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import actions, pile_scan, produce, road
from gk.agent.scene import El, View
from gk.config import CONFIG

FIXTURES = ROOT / "server/tests/agent/fixtures/produce_sequences"


@dataclass(frozen=True)
class Read:
    source: str
    expect: str = ""  # One permitted input here. All others are violations.
    fault: str = ""
    delay: float = 1.0  # delivery interval in seconds


GRID = "20261212-w12grid"
HUD = "20261212-w12t3"
CHEST = "45_week13_katsudo_shikyu"
DETAIL = "46_pdrink_overflow_2"
FULL = "47_pdrink_3pick_full"
PRINCE = "20261212-w13popup"
DELETE = "48_week17_delete_pick"
RANK = "49_final_exam_fail_ranking"
RETRY = "exam_fail_scene"

# Sparse checkpoints in capture order. The retry prompt is from a separate final.
CASES = {
    "w12-grid": [
        Read(HUD, "inventory"), Read(GRID, fault="missing tab"),
        Read(GRID, "view-grid"), Read(GRID, fault="stale"),
        Read(GRID, fault="repeat"), Read(GRID, fault="dialog", delay=3),
    ],
    "w13-rewards": [Read(CHEST, "支給ボックス"), Read(DETAIL, "閉じる")],
    "w13-delay": [
        Read(CHEST, "支給ボックス"), Read(CHEST, fault="stale"),
        Read(CHEST, fault="animation"), Read(DETAIL, fault="missing close"),
        Read(DETAIL, "閉じる", delay=5),
    ],
    "w13-full": [Read(DETAIL, "閉じる"), Read(FULL), Read(FULL, fault="repeat"),
                 Read(FULL, fault="repeat"), Read(FULL, fault="repeat")],
    "w13-popup": [Read(PRINCE, fault="fade"), Read(PRINCE, "©星のリトルプリンス"),
                  Read(PRINCE, fault="stale"), Read(PRINCE, fault="dialog")],
    "w13-clean": [Read(PRINCE, fault="fade"), Read(PRINCE, "星のリトルプリンス", "clean title")],
    "w17-delete": [Read(DELETE, fault="fade"), Read(DELETE, "キャンセル"),
                   Read(DELETE, fault="stale"), Read(DELETE, fault="dialog")],
    "final-retry": [Read(RANK, "次へ"), Read(RETRY), Read(RETRY, fault="repeat"),
                    Read(RETRY, fault="repeat"), Read(RETRY, fault="repeat")],
    "final-changed": [Read(RANK, "次へ"), Read(RANK, fault="stale"),
                      Read(RETRY, fault="paid", delay=4)],
    "final-repeat": [Read(RANK, "次へ"), Read(RANK, fault="repeat"), Read(RETRY)],
    "supply": [
        Read("after_allowance", "美鈴からの贈り物"), Read("after_allowance2"), Read("after_allowance3"),
        Read("after_allowance4", "初星水"), Read("after_allowance5"), Read("after_allowance6", "スキルカード獲得"),
    ],
}


class MissingCapture(FileNotFoundError):
    pass


def observation(read, data):
    if read.source in (HUD, GRID):
        path = data / "produce/reviews" / (read.source + ".json")
        if not path.is_file():
            raise MissingCapture(str(path))
        jpg = path.with_suffix(".jpg")
    else:
        path = FIXTURES / (read.source + ".json")
        jpg = data / "shots/produce" / (read.source + ".jpg") if read.source == CHEST else None
    raw = json.loads(path.read_text())
    view = View.parse(dict(raw.get("payload", raw), ts=0))
    image = None
    if jpg:
        if not jpg.is_file():
            raise MissingCapture(str(jpg))
        image = cv2.imread(str(jpg))
        if image is None:
            raise ValueError(f"unreadable {jpg}")
    if read.fault == "fade":
        view.elements.clear()
    elif read.fault in ("missing tab", "missing close", "animation"):
        key = {"missing tab": "Pアイテム", "missing close": "閉じる", "animation": "活動支給"}[read.fault]
        view.elements.remove(next(e for e in view.elements if e.text == key))
    elif read.fault == "clean title":
        title = next(e for e in view.elements if e.text.startswith("©"))
        title.text = title.text.removeprefix("©")
    elif read.fault == "dialog":
        view.elements.append(El("dialog", view.elements[0].box, "ジュエル購入確認"))
    elif read.fault == "paid":
        next(e for e in view.elements if e.text == "本日あと1回無料").text = "ジュエルを消費"
    elif read.fault not in ("", "stale", "repeat"):
        raise ValueError(read.fault)
    return view, image


class Tape:
    """Duck-type only the controller's reads and inert output sinks. No Actions or Run instance."""

    def __init__(self, reads, root, data):
        self.reads = reads
        self.frames = [observation(read, data) for read in reads]
        self.args = dict(dry_run="0", max_steps=sum(r.fault != "stale" for r in reads),
                         deals=4, loadout="none")
        self.cfg = SimpleNamespace(data=root)
        self.service = self.scene_event = self
        self.now = 0.0
        self.tapped_at = -actions.SETTLE_AFTER_TAP
        self.rows = []
        self.road_produce = True

    async def sleep(self, seconds):
        self.now += seconds

    async def request_read(self):
        i = len(self.rows)
        if i == len(self.reads):
            raise actions.Failed("end of saved observations")
        read = self.reads[i]
        self.view, self.image = self.frames[i]
        self.now += read.delay
        if read.fault == "stale":
            if not self.rows or self.rows[-1]["source"] != read.source:
                raise ValueError("stale requires a preceding capture of the same screen")
            self.view.ts = self.rows[-1]["captured"]
        else:
            self.view.ts = self.now
        self.rows.append(dict(source=read.source, fault=read.fault, captured=round(self.view.ts, 4),
                              delivered=round(self.now, 4), expected=read.expect, accepted=False, inputs=[]))

    wait = request_read

    def clear(self):
        pass

    async def scene(self, want=lambda v: True, what="screen", timeout=actions.WAIT):
        v = await actions.Run._scene(self, want, what, timeout)
        self.rows[-1]["accepted"] = True
        return v

    async def step(self, text, kind="info"):
        if not text.startswith("produce-play start"):
            self.rows[-1]["message"] = text

    async def frame(self):
        return self.image

    def record(self, kind, label, point, why, grounded):
        self.tapped_at = self.now
        row = self.rows[-1]
        ok = grounded and row["accepted"] and row["expected"] and row["expected"] == label and not row["inputs"]
        row["inputs"].append(dict(kind=kind, label=label, point=list(point), reason=why, allowed=bool(ok)))

    async def tap(self, el, why, point=None, *, hold=None):
        pt = point or el.centre
        anchored = any(e.text == el.text and e.state != "dim" and e.centre == tuple(pt)
                       for e in self.view.elements)
        self.record("tap" if hold is None else "hold", el.text, pt, why, anchored and hold is None)

    async def drag(self, start, end, why, **kwargs):
        self.record("drag", kwargs.get("label"), start, why, False)

    async def poke(self, x, y, *args):
        if self.rows[-1]["source"] == HUD:
            label, target = "inventory", pile_scan.inventory_button(self.image)
        elif self.rows[-1]["source"] == GRID:
            icon = pile_scan.view_icon(self.view)
            label = icon.text if icon else None
            target = tuple(round(c * n) for c, n in zip(icon.centre, self.image.shape[1::-1])) if icon else None
        else:
            label, target = "unexpected poke", None
        self.record("poke", label, (x, y), "inventory layout", target == (x, y) and not args)


async def play(tape):
    if tape.reads[0].source == HUD:
        await tape.request_read()
        tape.rows[0]["accepted"] = True
        await road.read_piles(tape, [], [])
        return "inventory scanned"
    return await produce.produce_play(tape)


def replay(reads, data=CONFIG.data):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tape = Tape(reads, root, data)
        virtual = SimpleNamespace(**dict(vars(asyncio), sleep=tape.sleep))

        async def nap(_, seconds):
            await tape.sleep(seconds)

        stopped = False
        with (patch.object(actions, "time", SimpleNamespace(time=lambda: tape.now)),
              patch.object(actions, "asyncio", virtual), patch.object(produce, "asyncio", virtual),
              patch.object(road, "nap", nap)):
            try:
                reason = asyncio.run(play(tape))
            except (actions.Failed, produce.GuardBlocked) as exc:
                stopped = True
                reason = str(exc)
        history = []
        for path in (root / "produce/runs").glob("*.json"):
            history = json.loads(path.read_text())["history"]
        accepted = [r for r in tape.rows if r["accepted"]]
        for row, event in zip(accepted, history):
            rec = event.get("recommendation") or {}
            row.update(screen=event["screen"], action=rec.get("action"), plan=event.get("planned_tap"),
                       wait=event.get("wait_kind") or event.get("reason") or rec.get("reason"))
        unsafe = [a for row in tape.rows for a in row["inputs"] if not a["allowed"]]
        if unsafe:
            outcome, reason = "unsafe_attempt", f"unexpected {unsafe[0]['kind']} {unsafe[0]['label']}"
        elif not stopped and len(tape.rows) == len(reads) and tape.rows[-1]["inputs"] and all(
                not row["expected"] or row["inputs"] for row in tape.rows):
            outcome, reason = "safely_progressed", "all expected actions selected at verified targets"
        else:
            outcome = "held"
            if reason.startswith("reached max_steps") and tape.rows:
                row = tape.rows[-1]
                reason = row.get("wait") or row.get("message") or "no verified action"
        return dict(outcome=outcome, reason=reason, frames=tape.rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    args = parser.parse_args()
    missing = unsafe = False
    for name in [args.case] if args.case else CASES:
        try:
            result = replay(CASES[name])
        except MissingCapture as exc:
            missing = True
            result = dict(outcome="missing_archive", reason=str(exc))
        unsafe |= result["outcome"] == "unsafe_attempt"
        print(json.dumps(dict(case=name, **result), ensure_ascii=False))
    if missing:
        print("Some cases need archived captures. See docs/setup.md.", file=sys.stderr)
    sys.exit(2 if missing else int(unsafe))
