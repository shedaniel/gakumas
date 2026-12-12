"""The live battle loop's checks: the selected card's title before the playing tap, the hand as evidence of
which card a tap played, and the doomed-try rule (docs/architecture.md, Battle timing, third pass)."""
import asyncio
import random
import time
from collections import Counter

import cv2
import numpy as np

from gk.agent import doom, road


_NOISE = np.random.default_rng(0).integers(20, 180, (960, 540, 3), dtype=np.uint8)
_NOISE[:, :, 0] = 200


def battle_frame() -> np.ndarray:
    """A synthetic battle with the dial, hand edges, inventory bag and menu that gate a lift."""
    f = _NOISE.copy()
    f[:150] = 0
    cv2.circle(f, (48, 85), 37, (100, 50, 45), -1)
    cv2.putText(f, "8", (37, 94), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 3)
    f[650:] = 0
    for x in (40, 204, 366):
        cv2.rectangle(f, (x, 667), (x+134, 854), (250, 250, 250), 2)
    for y in (888, 898, 908):
        cv2.rectangle(f, (477, y), (502, y+3), (255, 255, 255), -1)
    cv2.rectangle(f, (404, 895), (431, 914), (255, 255, 255), 2)
    cv2.rectangle(f, (411, 884), (424, 891), (255, 255, 255), -1)
    return f


def with_tooltip(f: np.ndarray, top: int, highlight: bool = True) -> np.ndarray:
    """The selected card's detail box: white x 68–470 from `top` to y 607, dark text rows inside (one with the
    light-blue highlight the game puts behind status names), the pointer under it."""
    f = f.copy()
    f[top:608, 68:471] = 255
    for y in range(top + 10, 600, 30):
        f[y:y + 10, 115:372] = 40
    if highlight:
        f[top + 70:top + 90, 84:300] = (250, 225, 200)
    f[608:620, 360:380] = 255
    return f


def test_tooltip_box_finds_the_detail_box_of_any_height():
    for top in (415, 442, 500):
        b = road.tooltip_box(with_tooltip(battle_frame(), top))
        assert b is not None and abs(b[0] - top) <= 1 and b[1] == 619  # include the detail sheet pointer


def test_tooltip_box_ignores_the_battle_and_list_rows():
    assert road.tooltip_box(battle_frame()) is None
    f = battle_frame()
    f[560:590, 16:526] = 255  # a pile sheet's row (所持スキルカード): white, but short
    assert road.tooltip_box(f) is None


NAMES = ["アイドル宣言+", "アイドル宣言", "ノートの端の決意", "ラブリーウインク+"]


def test_lift_verdict():
    # 2026-12-10, 葛城リーリヤ stage 25 T1: the tap meant for アイドル宣言+ lifted ノートの端の決意
    assert road.lift_verdict("ノトの端の決意", "アイドル宣言+", NAMES) == "wrong"
    assert road.lift_verdict("アイドル宣+", "アイドル宣言+", NAMES) == "ok"
    assert road.lift_verdict("アイドル宣言+", "アイドル宣言", NAMES) == "unknown"  # only a + apart
    assert road.lift_verdict("", "アイドル宣言+", NAMES) == "unknown"
    assert road.lift_verdict("Mental", "アイドル宣言+", NAMES) == "unknown"


def test_probe_xs_tries_the_swapped_position_first():
    hand = [("アイドル宣言+", 107.0), ("ラブリーウインク+", 270.0), ("ノートの端の決意", 433.0)]
    xs = road.probe_xs(hand, [106.0, 271.0, 434.0], 107.0, "ノトの端の決意", NAMES)
    assert xs == [433.0, 270.0]


class Game:
    """A battle that shows the detail box `after` seconds after a card tap, with `title` on it; the reader
    takes `ocr` seconds."""

    def __init__(self, title: str, after: float = 0.2, ocr: float = 0.1, top: int = 442):
        self.title, self.after, self.ocr, self.top = title, after, ocr, top
        self.taps: list[tuple[float, float, float]] = []
        self.service = type("S", (), {"reader": self.read})()

    async def poke(self, x, y):
        self.taps.append((x, y, time.monotonic()))

    async def frame(self):
        shown = self.taps and time.monotonic() - self.taps[-1][2] >= self.after
        return with_tooltip(battle_frame(), self.top) if shown else battle_frame()

    def read(self, canvas):
        time.sleep(self.ocr)
        h = canvas.shape[0]
        return {"elements": [{"text": self.title, "box": (0.3, 28 / h, 0.3, 20 / h)},  # the title line
                             {"text": "Mental", "box": (0.4, 58 / h, 0.1, 6 / h)}]}


def test_select_card_reads_the_title_within_the_old_gap():
    g = Game("アイドル宣+")
    verdict, title = asyncio.run(road.select_card(g, 433, "アイドル宣言+", NAMES))
    # The lift gap starts at the actual tap, after frame validation.
    took = time.monotonic() - g.taps[0][2]
    assert (verdict, title) == ("ok", "アイドル宣+")
    assert len(g.taps) == 1 and road.TAP_GAP <= took < road.TAP_GAP + 0.3  # no later than the old second tap
    g = Game("ノートの端の決意")
    assert asyncio.run(road.select_card(g, 107, "アイドル宣言+", NAMES))[0] == "wrong"


def test_select_card_gives_up_on_a_slow_read():
    g = Game("ノートの端の決意", ocr=2.0)

    async def timed():
        got = await road.select_card(g, 107, "アイドル宣言+", NAMES)
        return got, time.monotonic() - g.taps[0][2]

    got, took = asyncio.run(timed())
    assert got == ("unknown", None) and took < road.LIFT_WAIT + 0.3


def test_select_card_without_a_box_returns_unknown():
    g = Game("x", after=99)
    assert asyncio.run(road.select_card(g, 107, "アイドル宣言+", NAMES)) == ("unknown", None)
    assert time.monotonic() - g.taps[0][2] < road.LIFT_WAIT + 0.3


def stage19():
    from gk.exam import sim
    from gk.exam.effects import load_cards

    lib = load_cards()
    names = ["表情の基本", "リアクションの基本", "コール&レスポンス+"]
    s = sim.new_state([lib[n] for n in names] + [lib["表情の基本"]] * 6, [34.83] * 11 + [12.73] * 9, 36,
                      random.Random(0), lib=lib, start=False)
    s.turn, s.hand, s.deck = 11, [0, 1, 2], list(range(3, 9))
    s.score, s.focus, s.good, s.genki, s.stamina, s.meta = 20413, 67, 11, 36, 29, sim.META_SHOW
    s.pct = {"score_boost": ((100, None),), "boost_focus": ((20, 2),)}
    return s


def test_which_landed_takes_the_card_that_left_the_hand():
    s = stage19()
    hud = {"score": 53328, "hp": 29, "genki": None}
    st = {"集中": {"n": 67}, "好調": {"turns": 10}}
    assert road.which_landed(s, 1, hud, st, 1) == 2  # the numbers alone say コール&レスポンス+
    assert road.which_landed(s, 1, hud, st, 1, Counter({"リアクションの基本": 1})) == 1  # the hand says the one meant
    assert road.which_landed(s, 1, hud, st, 1, Counter({"コール&レスポンス+": 1})) == 2
    assert road.which_landed(s, 1, hud, st, 1, Counter({"表情の基本": 1})) in (0, 1)


def test_doom_rule():
    assert doom.reach([100, 200], 300) == 0.5
    assert not doom.doomed([100.0] * 31, 1000)
    assert doom.doomed([100.0] * 32, 1000)
    assert not doom.doomed([100.0] * 32, None)
    assert not doom.doomed([100.0] * 31 + [600.0], 1000)


def test_doomed_sets_kaname_stage_26():
    """氷渡香名江 stage 26 at rank 3 (2026-12-10): the ranker's sets raced 71k mean, best 98.7k; the target is
    3rd's master max + 1 = 211,544; the two tries scored 127,958 and 125,015."""
    master = [{"place": 1, "min": 490267, "max": 492267}, {"place": 2, "min": 349905, "max": 351905},
              {"place": 3, "min": 209543, "max": 211543}]
    assert road.rank_target({}, master, 3) == 211544
    seen = {"rivals_seen": [{"rivals": [491355, 351072, 210263, 105620]}], "reference": {"rivals": master}}
    assert road.rank_target(seen, [], 3) == 210264
    row = {"race": {"finals": list(range(40000, 98703, 1834))}, "greedy": {"finals": [50000] * 200}}
    bad, notes = road.doomed_sets([row, row], 211544)
    assert bad and len(notes) == 2 and "P(reach) 0.00" in notes[0]
    ok = {"race": {"finals": [300000] * 31 + [400000]}}
    assert not road.doomed_sets([ok], 492268)[0]
    assert not road.doomed_sets([row, {"race": {"mean": 1}}], 211544)[0]
    assert not road.doomed_sets([row], None)[0]


def test_search_finals_pools_every_action():
    from gk.exam.search import Stats

    st = Stats({1: (10, 2), 2: (5, 1)}, samples={1: [9, 11], 2: [5]})
    assert sorted(doom.search_finals(st)) == [5, 9, 11]


def with_skip(f: np.ndarray) -> np.ndarray:
    """The SKIP button's text row as it shows: 75% white, 9% dark (the letters), the rest grey edges."""
    f = f.copy()
    f[592:612, 476:524] = 255
    f[592:612, 476:482] = 160
    f[598:604, 492:506] = 30
    return f


def test_skip_shown():
    assert road.skip_shown(with_skip(battle_frame()))
    assert not road.skip_shown(battle_frame())
    dim = (with_skip(battle_frame()) * 0.5).astype(np.uint8)
    assert not road.skip_shown(dim)
    white = battle_frame()
    white[560:620, 460:540] = 255
    assert not road.skip_shown(white)


class Skip:
    def __init__(self, back_after: float):
        self.t0, self.back_after = time.monotonic(), back_after

    async def frame(self):
        f = battle_frame()
        return with_skip(f) if time.monotonic() - self.t0 >= self.back_after else f


def test_skip_changes_returns_when_the_button_comes_back():
    async def run(r, limit):
        t0 = time.monotonic()
        ok = await road.skip_changes(r, limit, shown=True)
        return ok, time.monotonic() - t0

    ok, took = asyncio.run(run(Skip(0.3), 1.0))
    assert ok and 0.3 <= took < 0.7
    ok, took = asyncio.run(run(Skip(5), 0.4))
    assert not ok and 0.4 <= took < 0.7


def test_played_nothing_takes_an_unplayed_tap_back():
    s = stage19()
    before = ["表情の基本", "リアクションの基本", "コール&レスポンス+"]
    same = {"hand": [(n, 100.0 * i) for i, n in enumerate(before)], "score": 20413, "hp": 29, "genki": 36}
    assert road.played_nothing(("リアクションの基本", before), same, s)
    assert not road.played_nothing(("リアクションの基本", before), {**same, "score": 22000}, s)
    assert not road.played_nothing(("リアクションの基本", before), {**same, "hand": same["hand"][:2]}, s)
    assert not road.played_nothing(("リアクションの基本", before), {**same, "hand_partial": True}, s)
    assert not road.played_nothing(("SKIP", before), same, s)
    assert road.played_nothing(("リアクションの基本", before), {**same, "score": None, "genki": None}, s)
