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


def test_hud_pixels_stable_accepts_jpeg_and_bg_motion_rejects_ui_changes(monkeypatch):
    """Wave 61E: `_hud_pixels_stable` tolerates JPEG noise (< 1.5) and dark 3D stage background
    motion behind stable bright UI foreground, while strictly failing closed on digit/card/overlay changes."""
    rois = {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "turn": (18, 42, 46, 49),
        "hp": (431, 156, 35, 27),
        "score": (443, 96, 88, 30),
    }
    base = np.full((960, 540, 3), 70, np.uint8)
    # Paint bright white UI foreground inside every ROI (~25% coverage).
    for x, y, w, h in rois.values():
        base[y + 4:y + h - 4, x + 4:x + max(6, w // 3)] = 245

    hud = {"skip": True, "hand": [("A", 100.0)], "lesson_dial": False, "frame": base}
    r = SimpleNamespace(_hud_rois=(id(base), rois))
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: True)
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)

    # 1. JPEG-like noise (diff ~1.0 < 1.5) across all ROIs -> stable.
    jpeg_noisy = np.clip(base.astype(np.int16) + 1, 0, 255).astype(np.uint8)
    assert road._hud_pixels_stable(r, hud, jpeg_noisy) is True

    # 2. Dark 3D idol stage background shifts (70 -> 74, full_diff ~3.0 < 6.0) while bright UI stays calm -> stable.
    bg_moved = base.copy()
    for x, y, w, h in rois.values():
        patch = bg_moved[y:y + h, x:x + w]
        patch[patch < 200] = 74
    assert road._hud_pixels_stable(r, hud, bg_moved) is True

    # 3. Fail-closed: HP digit shifts (bright pixels change) -> MUST reject!
    hp_changed = base.copy()
    x, y, w, h = rois["hp"]
    hp_changed[y + 4:y + h - 4, x + 4:x + 10] = 70
    hp_changed[y + 4:y + h - 4, x + 12:x + 18] = 245
    assert road._hud_pixels_stable(r, hud, hp_changed) is False

    # 4. Fail-closed: Large background transition (full_diff >= 6.0) -> MUST reject!
    big_shift = base.copy()
    x, y, w, h = rois["hand"]
    patch = big_shift[y:y + h, x:x + w]
    patch[patch < 200] = 95
    assert road._hud_pixels_stable(r, hud, big_shift) is False

    # 5. Fail-closed: Mostly-dark ROI without bright UI foreground (< 5% bright) and diff >= 1.5 -> MUST reject!
    dark = np.full((960, 540, 3), 70, np.uint8)
    dark_shifted = np.full((960, 540, 3), 73, np.uint8)
    r_dark = SimpleNamespace(_hud_rois=(id(dark), rois))
    assert road._hud_pixels_stable(r_dark, {**hud, "frame": dark}, dark_shifted) is False

    # 6. Fail-closed: Lifted UI or hidden SKIP -> MUST reject!
    monkeypatch.setattr(road, "_has_lifted_ui", lambda f: f is jpeg_noisy)
    assert road._hud_pixels_stable(r, hud, jpeg_noisy) is False
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: False)
    assert road._hud_pixels_stable(r, hud, jpeg_noisy) is False


def test_wait_ready_uses_longer_skip_back_for_normal_plays_and_fast_for_choice_popups(monkeypatch):
    """Wave 61E: `_wait_ready` uses `SKIP_BACK` (2.0s) for normal plays to avoid mid-animation `r.scene()`
    churn, while keeping fast `SKIP_BACK_CHOICE` (0.8s) when a choice-point card/pile drink/SKIP modal is expected."""
    from collections import Counter
    from gk.agent.scene import View

    assert road.SKIP_BACK >= 2.0 and road.SKIP_BACK_CHOICE == 0.8
    f_anim = np.zeros((960, 540, 3), np.uint8)
    f_ready = np.full((960, 540, 3), 240, np.uint8)
    hud_ready = {
        "turns_left": 5, "type": "vo", "mult": 1500, "hp": 25, "genki": 10, "score": 5000,
        "skip": True, "hand": [("国民的アイドル+", 200.0)], "exact_slots": True,
        "slot_source": "labels", "select": False, "rivals": [4000], "frame": f_ready,
        "roi_ms": 0, "scene_ms": 0,
    }

    def run_case(*, expect_attr=False, road_choices=None):
        waits = []
        reads = iter([hud_ready, hud_ready])

        async def fake_skip_changes(_r, limit, shown):
            waits.append(limit)
            return True

        async def fake_read_hud(_r, _names):
            return next(reads)

        monkeypatch.setattr(road, "_skip_visible", lambda _r, f: f is f_ready)
        monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
        monkeypatch.setattr(road, "_wait_hand_still", lambda *a, **kw: asyncio.sleep(0))
        monkeypatch.setattr(road, "_hud_pixels_stable", lambda *a, **kw: False)
        monkeypatch.setattr(road, "read_hud", fake_read_hud)
        monkeypatch.setattr(road, "nap", lambda *a: asyncio.sleep(0))
        monkeypatch.setattr(road, "battle_over", lambda _v: False)
        monkeypatch.setattr(road, "status_overlay_close", lambda _v, _f: None)

        r = SimpleNamespace(
            road_produce=True,
            frame=lambda: asyncio.sleep(0, result=f_anim),
            scene=lambda timeout=10: asyncio.sleep(0, result=View([], 1.0)),
            _wait_expect_popup=expect_attr,
            road_choices=road_choices or [],
        )
        got = asyncio.run(road._wait_ready(r, [], checks=Counter()))
        assert got is not None and got["score"] == 5000
        return waits, r._wait_expect_popup

    # Normal play: uses longer SKIP_BACK (2.0s).
    waits_normal, cleared = run_case(expect_attr=False)
    assert waits_normal == [road.SKIP_BACK] and cleared is False

    # Choice-point card / pile drink / SKIP play: uses fast SKIP_BACK_CHOICE (0.8s) and clears flag.
    waits_choice, cleared_choice = run_case(expect_attr=True)
    assert waits_choice == [road.SKIP_BACK_CHOICE] and cleared_choice is False

    # Active road_choices also triggers fast SKIP_BACK_CHOICE (0.8s).
    waits_road_choices, _ = run_case(expect_attr=False, road_choices=[("copy_hand_bottom", (), ("A", ()))])
    assert waits_road_choices == [road.SKIP_BACK_CHOICE]


def test_read_piles_accepts_exact_all_zone_limit_pass_and_retries_on_any_mismatch(monkeypatch):
    """Wave 61E: Pass 1 with `stop=='limit'` but `observed_count == tab_count` and 100% per-zone parity
    across all 4 zones marks `complete=True` and skips the redundant retry pass; any missing zone header
    or count mismatch remains strictly fail-closed and triggers Pass 2."""
    from gk.agent import pile_scan
    from gk.agent.scene import El, View

    names = ["表情の基本", "目線の基本", "表現の基本", "アピールの基本"]

    def line(text, y):
        return {"text": text, "box": (135, round(y * 960), 162, 29)}

    exact_all_zones_pages = [
        [line("手札(1)", .2), line(names[0], .35), line("山札(2)", .5), line(names[1], .65)],
        [line(names[2], .2), line("捨札(0)", .35), line("除外(1)", .5), line(names[3], .65)],
    ]
    missing_zone_header_pages = [
        [line("手札(2)", .2), line(names[0], .35), line(names[1], .5)],
        [line("山札(2)", .2), line(names[2], .35), line(names[3], .5)],
    ]
    zone_mismatch_pages = [
        [line("手札(2)", .2), line(names[0], .35), line("山札(1)", .5), line(names[1], .65)],
        [line(names[2], .2), line("捨札(0)", .35), line("除外(1)", .5), line(names[3], .65)],
    ]

    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (110, 800))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))

    def run_scan(pages, tab_label="スキルカード(4)"):
        panel = View([El("text", (.1, .02, .45, .06), "所持スキルカード"),
                      El("button", (.08, .8, .4, .06), tab_label)], 0)
        calls = []

        async def fake_popups(r, scrolls, at, **kw):
            calls.append(scrolls)
            return list(pages)

        monkeypatch.setattr(road, "read_popup_texts", fake_popups)
        r = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
            scene=lambda *args, **kw: asyncio.sleep(0, result=panel),
            tap=lambda *args: asyncio.sleep(0), poke=lambda *args: asyncio.sleep(0),
            wheel=lambda *args: asyncio.sleep(0),
        )
        piles = asyncio.run(road.read_piles(r, names, []))
        return piles, len(calls)

    # 1. Exact 4/4 across all 4 zones even with stop == "limit" -> complete=True, 1 pass only!
    piles_ok, n_ok = run_scan(exact_all_zones_pages)
    assert n_ok == 1 and len(piles_ok["deck_read"]["passes"]) == 1
    assert piles_ok["deck_read"]["stop"] == "limit" and piles_ok["deck_read"]["complete"] is True

    # 2. Fail-closed: missing 捨札/除外 zone headers -> retries (2 passes), complete=False.
    piles_missing_z, n_missing_z = run_scan(missing_zone_header_pages)
    assert n_missing_z == 2 and piles_missing_z["deck_read"]["complete"] is False

    # 3. Fail-closed: total 4 == tab_count 4, but 手札(2) observed 1 / 山札(1) observed 2 -> retries (2 passes)!
    piles_mismatch, n_mismatch = run_scan(zone_mismatch_pages)
    assert n_mismatch == 2 and piles_mismatch["deck_read"]["complete"] is False

    # 4. Fail-closed: tab_count mismatch (5 vs observed 4) -> retries (2 passes)!
    piles_short, n_short = run_scan(exact_all_zones_pages, tab_label="スキルカード(5)")
    assert n_short == 2 and piles_short["deck_read"]["complete"] is False


def test_status_check_due_deduplicates_turn_after_stage_event():
    """Wave 61E: `status_check_due` always reads on `turn in ev_turns`, skips redundant `turn - 1 in ev_turns`
    when `not partial` and all scalars match, and stays fail-closed on `partial`, scalar mismatch, or missing scalar."""
    from gk.exam import sim

    s = sim.State.__new__(sim.State)
    s.stamina, s.genki, s.score = 30, 12, 10000
    hud = {"hp": 30, "genki": 12, "score": 10050}
    ev_turns = {3, 5, 7, 9}

    # Event turns ALWAYS read.
    for t in (3, 5, 7, 9):
        assert road.status_check_due(s, hud, t, ev_turns, t - 1, None) == "stage event"

    # Turn after event (T4, T6, T8, T10): skipped when modeled (`not partial`) and scalars match.
    for t in (4, 6, 8, 10):
        assert road.status_check_due(s, hud, t, ev_turns, t - 1, None) == ""

    # Fail-closed: unmodeled gimmick (`partial=True`) still reads on `turn - 1 in ev_turns`.
    assert road.status_check_due(s, hud, 4, ev_turns, 3, None, partial=True) == "stage event"

    # Fail-closed: scalar mismatch on `turn - 1 in ev_turns` still reads.
    assert road.status_check_due(s, {**hud, "hp": 25}, 4, ev_turns, 3, None).startswith("体力")
    assert road.status_check_due(s, {**hud, "genki": 20}, 4, ev_turns, 3, None).startswith("元気")
    assert road.status_check_due(s, {**hud, "score": 12000}, 4, ev_turns, 3, None).startswith("score")

    # Fail-closed: unreadable scalar on `turn - 1 in ev_turns` still reads.
    assert road.status_check_due(s, {**hud, "hp": None}, 4, ev_turns, 3, None) == "stage event"
    assert road.status_check_due(s, {**hud, "genki": None}, 4, ev_turns, 3, None) == "stage event"
    assert road.status_check_due(s, {**hud, "score": None}, 4, ev_turns, 3, None) == "stage event"

    # Misplay and periodic checks remain untouched (interval=8 when scalars verified & not partial).
    assert road.status_check_due(s, hud, 4, ev_turns, 3, {"meant": "a"}) == "misplay"
    assert road.status_check_due(s, hud, 10, set(), 4, None) == ""
    assert road.status_check_due(s, hud, 11, set(), 4, None) == ""
    assert road.status_check_due(s, hud, 12, set(), 4, None) == "periodic check"
