"""The wall-clock savings in road play are read-neutral: the same pages, the same keys, the same choices."""
import asyncio
import time
from types import SimpleNamespace

import numpy as np

from gk.agent import memform as F
from gk.agent import memories as M
from gk.agent import road
from gk.agent.timing import Clock, clock


class Popup:
    """A scrolling popup: a list of `rows` lines, `shown` at a time; a wheel moves it `per` rows (at most to the
    foot). Frames carry the scroll position; the reader returns the lines on screen and takes `ocr` seconds."""

    def __init__(self, rows: int, shown: int, per: int, ocr: float = 0.0):
        self.rows, self.shown, self.per, self.ocr = rows, shown, per, ocr
        self.pos = 0
        self.wheel_at: list[float] = []
        self.grabbed: list[tuple[int, float]] = []  # (position, time since the last wheel)
        self.service = SimpleNamespace(reader=self.read)

    async def frame(self):
        since = time.perf_counter() - self.wheel_at[-1] if self.wheel_at else None
        self.grabbed.append((self.pos, since))
        return np.full((4, 4, 3), self.pos, np.uint8)

    async def wheel(self, x, y, notches):
        self.wheel_at.append(time.perf_counter())
        self.pos = min(self.rows - self.shown, self.pos + self.per)

    def read(self, f):
        time.sleep(self.ocr)
        p = int(f[0, 0, 0])
        return {"elements": [{"text": f"line {i}", "box": (0.1, (i - p) / self.shown, 0.5, 0.05)}
                             for i in range(p, p + self.shown)]}


def serial(p: Popup, scrolls: int, to_end: bool) -> list[list[str]]:
    """What the reads were before the pipelining: read, then scroll."""
    pages, pos = [], 0
    for i in range(scrolls + 1):
        pages.append([f"line {k}" for k in range(pos, pos + p.shown)])
        if to_end and i and pages[-1] == pages[-2]:
            break
        if i < scrolls:
            pos = min(p.rows - p.shown, pos + p.per)
    return pages


def run_pages(p: Popup, scrolls: int, to_end: bool, monkeypatch, nap: float = 0.0) -> list[list[str]]:
    async def fast_nap(r, s):
        await asyncio.sleep(nap)
    monkeypatch.setattr(road, "nap", fast_nap)
    pages = asyncio.run(road.read_popup_texts(p, scrolls, (0, 0), to_end=to_end))
    return [[e["text"] for e in page] for page in pages]


def test_pipelined_popup_reads_the_same_pages(monkeypatch):
    for rows, shown, per, scrolls, to_end in [(20, 6, 3, 5, True), (8, 6, 3, 5, True), (30, 6, 4, 8, False),
                                              (6, 6, 3, 3, True), (40, 5, 5, 4, False)]:
        p = Popup(rows, shown, per)
        assert run_pages(p, scrolls, to_end, monkeypatch) == serial(p, scrolls, to_end)


def test_pipelined_popup_grabs_each_page_after_the_scroll_settles(monkeypatch):
    p = Popup(20, 6, 3, ocr=0.02)
    run_pages(p, 4, False, monkeypatch, nap=0.05)
    assert all(since is None or since >= 0.05 for _, since in p.grabbed)


def test_pipelined_popup_hides_the_ocr_behind_the_scroll(monkeypatch):
    p = Popup(40, 6, 3, ocr=0.06)
    t0 = time.perf_counter()
    run_pages(p, 5, False, monkeypatch, nap=0.06)
    # serial: 6 reads + 5 waits = 0.66 s; pipelined about 6 × 0.06 + the last read
    assert time.perf_counter() - t0 < 0.55


def walk_keys(headers: list[float], tiles: list[tuple[int, float]], names: list[str], target: str):
    """map_list's walk over a synthetic picker list (content y): every STEP·NOTCH px a screen, headers read
    inside their band, tiles when whole. The target's tile as mapped by a whole walk and by one that stops as
    soon as `keyed` holds."""
    step = M.STEP * M.NOTCH
    foot = max([y for y in headers] + [t for _, t in tiles]) + 200
    seen_h, seen_t, stopped = [], [], None
    for k in range(int(foot // step) + 2):
        s = k * step
        for i, y in enumerate(headers):
            if M.BAND[0] + 36 < y - s < M.BAND[1] - 28 and M.merge(seen_h, [{"y": y}]):
                seen_h.append({"y": y, "title": names[i], "plan": None})
        for cx, top in tiles:
            b = top - s + M.BAR_TO_TOP
            if M.BAND[0] <= b - M.BAR_TO_TOP and b + 10 <= M.BAND[1] and M.merge(seen_t, [{"top": top, "cx": cx}]):
                seen_t.append({"cx": cx, "top": top})
        if stopped is None and F.keyed(seen_h, seen_t, names, target):
            stopped = M.assign_keys([dict(h) for h in seen_h], [dict(t) for t in seen_t], names)
    whole = M.assign_keys(seen_h, seen_t, names)
    def pick(ts):
        return next(((t["cx"], t["top"]) for t in ts if t["key"] == target), None)
    return pick(whole), pick(stopped or [])


def test_map_stops_once_the_key_is_final():
    names = ["世界一可愛い私", "学園生活", "冬のおもいで"]
    headers, tiles, y = [], [], 470.0
    for g, n in enumerate((7, 2, 5)):  # groups of 7, 2 and 5 memories, 3 to a row
        headers.append(y)
        y += 40
        for i in range(n):
            tiles.append((M.COLS[i % 3], y + (i // 3) * M.ROW_PITCH))
        y += ((n + 2) // 3) * M.ROW_PITCH + 10
    for g, n in zip(names, (7, 2, 5)):
        for i in range(n):
            whole, stopped = walk_keys(headers, tiles, names, f"{g}#{i}")
            assert whole is not None and whole == stopped, (g, i)


def test_keyed_works_on_copies():
    hs = [{"y": 500, "title": "学園生活", "plan": None}]
    ts = [{"cx": 103, "top": 540}]
    assert F.keyed(hs, ts, ["学園生活"], "学園生活#0")
    assert "key" not in ts[0] and not F.keyed(hs, ts, ["学園生活"], "学園生活#1")


def test_decide_choice_takes_the_raced_answer_started_before_the_tap():
    async def go():
        m = SimpleNamespace(s=SimpleNamespace(copy=lambda: SimpleNamespace()))
        rows = [((("カード", ()),), 120.0, 30, 120.0), ((None,), 100.0, 30, 100.0)]
        job = asyncio.get_running_loop().create_future()
        job.set_result(rows)
        steps = []

        async def step(text, kind="info"):
            steps.append(text)
        r = SimpleNamespace(step=step)
        sim_points = road.sim.choice_points
        road.sim.choice_points = lambda *a: [("copy_hand_bottom", None, None)]
        try:
            got = await road.decide_choice(r, m, 3, {}, 2.0, None, "mean", job)
        finally:
            road.sim.choice_points = sim_points
        return got, steps, r.road_choice_rows
    got, steps, rows = asyncio.run(go())
    assert got == (("カード", ()),) and steps[0].startswith("copy: カード") and rows[0] == got


def test_clock_counts_exclusive_time():
    c = Clock()
    with c.span("think"):
        time.sleep(0.03)
        with c.span("ocr"):
            time.sleep(0.02)
    with c.phase("settle"), c.span("sleep"):
        time.sleep(0.01)
    line = c.line()
    f = dict(zip(line.replace("|", "").split()[::2], line.replace("|", "").split()[1::2]))
    assert abs(float(f["think"].split("/")[0]) - 0.03) < 0.01 and f["ocr"].endswith("/1") and "settle" in f
    assert float(f["total"]) >= 0.06
    r = SimpleNamespace()
    assert clock(r) is clock(r)


def test_settle_task_lets_a_stop_through():
    async def main():
        side = asyncio.create_task(asyncio.to_thread(time.sleep, 0.3))
        outer = asyncio.create_task(road.settle_task(side, wait=True))
        await asyncio.sleep(0.05)
        outer.cancel()
        try:
            await outer
        except asyncio.CancelledError:
            return True
        return False
    assert asyncio.run(main())


def test_settle_task_swallows_the_side_task_error():
    async def boom():
        raise RuntimeError("x")

    async def main():
        t = asyncio.create_task(boom())
        await road.settle_task(t, wait=True)
        t2 = asyncio.create_task(asyncio.sleep(5))
        await road.settle_task(t2)
        return t2.cancelled()
    assert asyncio.run(main())
