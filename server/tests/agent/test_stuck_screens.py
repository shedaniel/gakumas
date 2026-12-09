"""The two stalls of 2026-12-10: the picker's main-only notice and 応援/トラブル詳細 left over the setup."""
import asyncio

import cv2
import numpy as np
import pytest

from gk.agent import memform, road
from gk.agent.actions import Failed, Run
from gk.agent.scene import El, View, norm

NOTICE = "このステージに編成可能な「月村 手毬」のメモリーが複数枚ないため、メイン設定のみの編成になります"


def setup_els():
    return [El("text", (0.4, 0.24, 0.1, 0.02), "審査基準"), El("button", (0.33, 0.82, 0.34, 0.06), "挑戦する"),
            El("button", (0.04, 0.84, 0.15, 0.03), "リセット")]


SCREENS = {
    "setup": setup_els,
    "events": lambda: setup_els() + [El("text", (0.1, 0.08, 0.4, 0.03), "応援/トラブル詳細"),
                                     El("text", (0.1, 0.2, 0.2, 0.02), "1ターン目"),
                                     El("button", (0.38, 0.86, 0.24, 0.05), "X 閉じる")],
    "main_only": lambda: setup_els() + [El("text", (0.1, 0.3, 0.4, 0.03), "アイヴイ月村手毬"),
                                        El("button", (0.6, 0.45, 0.3, 0.03), "へすべて閉じる"),
                                        El("text", (0.05, 0.78, 0.9, 0.04), NOTICE),
                                        El("button", (0.42, 0.83, 0.16, 0.04), "OK")],
    "battle": lambda: [El("text", (0.0, 0.0, 0.2, 0.02), "残りターン"), El("button", (0.85, 0.58, 0.1, 0.04), "SKIP")],
    "home": lambda: [El("button", (0.1, 0.6, 0.3, 0.05), "プロデュース"), El("button", (0.8, 0.1, 0.1, 0.05), "ミッション")],
}


class Fake:
    """Screens that change on taps: `moves[(screen, label)]` is the next screen (label: the tapped text, or
    "@x,y" for a poke)."""

    def __init__(self, screen: str, moves: dict):
        self.screen, self.moves, self.taps, self.steps = screen, moves, [], []

    def view(self) -> View:
        return View(SCREENS[self.screen](), 0)

    async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
        v = self.view()
        if want(v):
            return v
        raise Failed(f"waited {timeout:.0f} s for {what}, saw {self.screen}")

    async def step(self, text, kind="info"):
        self.steps.append(text)

    async def tap(self, el, why, point=None):
        self.taps.append(norm(el.text))
        self.screen = self.moves.get((self.screen, norm(el.text)), self.screen)

    async def poke(self, x, y, kind="tap", **extra):
        self.taps.append(f"@{x},{y}")
        self.screen = self.moves.get((self.screen, f"@{x},{y}"), self.screen)

    async def round_close(self):
        return False

    home = Run.home
    close_dialog = Run.close_dialog


@pytest.fixture(autouse=True)
def no_naps(monkeypatch):
    async def nap(r, s):
        pass
    monkeypatch.setattr(road, "nap", nap)


def test_predicates():
    setup, events, main_only = (View(SCREENS[k](), 0) for k in ("setup", "events", "main_only"))
    assert road.on_setup(setup) and not road.on_setup(events) and not road.on_setup(main_only)
    assert road.events_popup(events) and not road.events_popup(setup)
    assert road.main_only(main_only) and not road.main_only(setup)
    assert norm(road.close_button(events).text) == "X閉じる"
    assert road.close_button(main_only) is None  # すべて閉じる only collapses the picker's groups


def test_close_main_only_taps_ok():
    r = Fake("main_only", {("main_only", "OK"): "setup"})
    v = asyncio.run(road.close_main_only(r, r.view()))
    assert r.taps == ["OK"] and road.on_setup(v)


def test_close_main_only_by_position_when_ok_is_unread(monkeypatch):
    monkeypatch.setitem(SCREENS, "main_only", lambda: setup_els() + [El("text", (0.05, 0.78, 0.9, 0.04), NOTICE)])
    r = Fake("main_only", {("main_only", "@270,813"): "setup"})
    asyncio.run(road.close_main_only(r, r.view()))
    assert r.taps == ["@270,813"]


def test_home_closes_the_main_only_picker_with_ok(monkeypatch):
    """2026-12-10: home() tapped 「すべて閉じる」 24 times; OK closes the picker, then the setup leaves as usual."""
    setup = SCREENS["setup"]
    monkeypatch.setitem(SCREENS, "setup", lambda: setup() + [El("icon", (0.8, 0.9, 0.1, 0.05), "menu")])
    r = Fake("main_only", {("main_only", "OK"): "setup", ("setup", "home(byposition)"): "home"})
    v = asyncio.run(r.home())
    assert v.is_home and r.taps[0] == "OK" and "へすべて閉じる" not in r.taps


def test_start_stage_closes_a_popup_left_over_the_setup():
    r = Fake("events", {("events", "X閉じる"): "setup", ("setup", "挑戦する"): "battle"})
    v = asyncio.run(road.start_stage(r, 16))
    assert road.in_battle(v) and r.taps == ["X閉じる", "挑戦する"]


def test_start_stage_retries_a_tap_the_popup_ate(monkeypatch):
    """Stage 16 try 3: the popup opened after the setup-events reader looked, so 挑戦する landed on it."""
    r = Fake("setup", {("setup", "挑戦する"): "events", ("events", "X閉じる"): "setup2", ("setup2", "挑戦する"): "battle"})
    monkeypatch.setitem(SCREENS, "setup2", setup_els)
    v = asyncio.run(road.start_stage(r, 16))
    assert road.in_battle(v) and r.taps == ["挑戦する", "X閉じる", "挑戦する"]
    assert any("応援/トラブル詳細" in s for s in r.steps)


def test_start_stage_gives_up_with_a_reason():
    r = Fake("setup", {("setup", "挑戦する"): "events", ("events", "X閉じる"): "setup"})
    with pytest.raises(Failed, match="応援/トラブル詳細"):
        asyncio.run(road.start_stage(r, 16))


def test_setup_event_icons_counts_a_plus_one_icon():
    """A 「+1」 icon's white cross split its mask into pieces under the size floor (stage 16 saw 1 icon of 2)."""
    f = np.full((960, 540, 3), 255, np.uint8)
    for x in (306, 362):
        cv2.circle(f, (x, 57), 21, (230, 160, 30), -1)
    cv2.rectangle(f, (352, 54), (372, 60), (255, 255, 255), -1)
    cv2.rectangle(f, (359, 47), (365, 67), (255, 255, 255), -1)
    assert road.setup_event_icons(f) == [(306, 57), (362, 57)]


def test_mark_main_only_restricts_the_ranker_to_lone_mains():
    from gk.exam import memsets

    cat = {"memories": [{"key": "アイヴイ#0", "plan": "好印象"}, {"key": "L#0", "plan": "集中"},
                        {"key": "L#1", "plan": "集中"}]}
    assert memform.mark_main_only(cat, "アイヴイ#0")
    assert cat["answers"]["sub_groups"] == {"好印象": []} and cat["main_only"] == ["アイヴイ#0"]
    assert not memform.mark_main_only(cat, "アイヴイ#0")
    assert not memform.mark_main_only(cat, "nobody")
    stats = {"vo": 1, "da": 1, "vi": 1, "stamina": 1}
    mems = {k: memsets.Memory(key=k, group=k.split("#")[0], plan=p, power=1, cards=(), items=(), item_texts=(),
                              as_main=stats, as_sub=stats) for k, p in (("アイヴイ#0", "好印象"), ("アイヴイ#1", "好印象"))}
    assert memsets.sub_pool(mems, "アイヴイ#0", False) == ["アイヴイ#1"]
    sets = memsets.enumerate_sets(mems, 3, sub_groups=cat["answers"]["sub_groups"])
    assert sets and all(not s.subs for s in sets)
