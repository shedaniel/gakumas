"""Exercise the desktop drink boundary with the Rust engine and saved screens. No live inputs."""
import asyncio
import random
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import pytest

from gk.agent import battle_targets, road
from gk.agent.actions import Failed
from gk.agent.scene import El, View
from gk.config import CONFIG
from gk.exam import search, sim


def mirror(*drinks):
    m = road.Mirror(["表情の基本", "目線の基本", "ラブリーウインク", "目線の基本", "ポーズの基本"],
                    [10.] * 6, 30, road.load_cards(), drinks=list(drinks))
    m.s.turn = 2
    m.sync_hand(["表情の基本"])
    m.s.mods[3] = (1, 0, 0, 0)
    return m


@pytest.mark.parametrize("discard", [False, True])
def test_drink_keeps_exact_instance_on_same_turn_and_reordered_hand(discard):
    m = mirror("初星黒酢")
    s = m.s
    if discard:
        s.deck.remove(3)
        s.discard.append(3)
    target = sim.option_key(s, 3)
    assert target != sim.option_key(s, 1)
    plays = s.plays_left
    assert m.play_drink(0, (target,)) == "初星黒酢"
    assert s.chosen[0][2] == target and not s.forced
    assert (s.turn, s.plays_left, s.hand) == (2, plays, [0, 3])
    assert 3 not in s.discard and 3 not in s.deck and 1 in s.deck
    hand = [("目線の基本", 125.), ("表情の基本", 310.)]
    assert m.sync_hand([n for n, _ in hand]) == [3, 0]
    assert 3 in sim.legal_actions(s)
    assert road._playable_card_x(s, 3, hand) == hand[0][1]
    with pytest.raises(Failed, match="unmatched"):
        road._playable_card_x(s, 1, hand)
    hand.append(("目線の基本", 412.))
    assert m.sync_hand([n for n, _ in hand]) == [3, 0, 1]
    with pytest.raises(Failed, match="modified copies"):
        road._playable_card_x(s, 3, hand)


@pytest.mark.parametrize("name", ["初星黒酢", "ほっと緑茶"])
def test_pile_drink_rejects_missing_target_or_mixed_modified_copies_before_spending(name):
    m = mirror("初星水", name)
    a = sim.drink_action(1)
    target = sim.option_key(m.s, 3)  # ('目線の基本', (1, 0, 0, 0)) — another unmodified copy sits in deck
    stats = search.Stats({a: (1.0, 1)})
    stats.choices[a] = (target,)
    before = road.search_key(m.s), m.rng.getstate()
    with pytest.raises(Failed, match="cannot distinguish modified copies") as exc:
        asyncio.run(road.play_ranked_drink(SimpleNamespace(), m, a, stats, {}, [], None))
    assert repr(target) in str(exc.value)
    assert (road.search_key(m.s), m.rng.getstate()) == before
    with pytest.raises(Failed, match="unsupported"):
        asyncio.run(road.use_drink(SimpleNamespace(), 1, name, coord=(0, 0)))


def _drink_detail_view(drink_name: str, ts: float) -> View:
    box = (.2, .1, .5, .05)
    return View([
        El("text", box, "Pドリンク詳細"),
        El("text", (.2, .2, .5, .05), drink_name),
        El("button", (.3, .8, .4, .06), "使う", state="primary"),
    ], ts, size=(540, 960))


def _pile_modal_view(
    ts: float,
    tiles: list[tuple[str, tuple[float, float, float, float], dict | None]],
    *,
    labels: list[tuple[str, tuple[float, float, float, float]]] = (),
    preview: str | None = None,
    confirm_state: str | None = "dim",
    placeholder: bool = True,
) -> View:
    els: list[El] = [
        El("text", (.15, .06, .70, .04), "山札か捨札にあるスキルカードを選択"),
        El("text", (.08, .34, .22, .03), "山札(4)"),
    ]
    if placeholder:
        els.append(El("text", (.20, .18, .60, .04), "スキルカードが選択されていません"))
    if preview is not None:
        els.append(El("text", (.20, .14, .50, .04), preview))
    for text, box, ref in tiles:
        els.append(El("tile", box, text, tile_class="card", ref=ref or {"kind": "card"}))
    for text, box in labels:
        els.append(El("text", box, text))
    if confirm_state is not None:
        els.append(El("button", (.55, .86, .35, .06), "決定", state=confirm_state))
    return View(els, ts, size=(540, 960))


@pytest.mark.parametrize("drink_name", ["初星黒酢", "ほっと緑茶"])
def test_pile_drink_verified_picker_exact_match_and_reconcile(drink_name, monkeypatch):
    import numpy as np

    monkeypatch.setattr(road, "nap", AsyncMock())
    m = road.Mirror(["表情の基本", "祝福", "ラブリーウインク", "ポーズの基本"],
                    [10.] * 6, 30, road.load_cards(), drinks=["初星水", drink_name])
    m.s.turn = 2
    m.sync_hand(["表情の基本"])
    a = sim.drink_action(1)
    target = sim.option_key(m.s, 1)
    assert target == ("祝福", (0, 0, 0, 0))
    stats = search.Stats({a: (1.0, 1)})
    stats.choices[a] = (target,)

    frame = np.zeros((960, 540, 3), np.uint8)
    hud_before = dict(
        turns_left=8, hand=[("表情の基本", 120.)], hp=30, score=0, genki=0,
        type="vi", mult=10., select=False, skip=True, frame=frame,
    )
    is_kurozu = drink_name == "初星黒酢"
    hud_after = dict(
        hud_before,
        hand=[("表情の基本", 120.), ("祝福", 280.)] if is_kurozu else [("表情の基本", 120.)],
        hp=28 if is_kurozu else 30,
    )
    now = time.time() + 10.0
    toolbar_view = View([], now, size=(540, 960))
    detail_view = _drink_detail_view(drink_name, now + 1.0)
    modal_open = _pile_modal_view(
        now + 2.0,
        [("ラブリーウインク", (.10, .42, .22, .16), None), ("祝福", (.38, .42, .22, .16), None)],
        labels=[("ラブリーウインク", (.10, .59, .22, .03)), ("祝福", (.38, .59, .22, .03))],
        confirm_state="dim",
    )
    modal_selected = _pile_modal_view(
        now + 3.0,
        [("ラブリーウインク", (.10, .42, .22, .16), None), ("祝福", (.38, .42, .22, .16), None)],
        labels=[("ラブリーウインク", (.10, .59, .22, .03)), ("祝福", (.38, .59, .22, .03))],
        preview="祝福",
        confirm_state="primary",
        placeholder=False,
    )
    modal_closed = View([El("button", (.85, .58, .12, .06), "SKIP", state="secondary")], now + 4.0, size=(540, 960))

    scenes = iter([toolbar_view, detail_view, modal_open, modal_selected, modal_closed])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=CONFIG),
        _scene=fake_scene,
        poke=AsyncMock(),
        tap=fake_tap,
        wheel=AsyncMock(),
    )
    icons_before = [(0, "初星水", (80, 900)), (1, drink_name, (160, 900))]
    icons_after = [(0, "初星水", (80, 900))]
    hud_calls = AsyncMock(side_effect=[hud_before, hud_after])
    monkeypatch.setattr(road, "read_hud", hud_calls)
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw: (
        [] if isinstance(source, View) else (icons_after if len(taps) >= 3 else icons_before)
    ))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"消費体力増加": {"turns": 1}}))

    assert asyncio.run(road.play_ranked_drink(r, m, a, stats, hud_before, [], None)) is True
    assert taps == ["使う", "祝福", "決定"]
    assert m.remaining_drinks() == ["初星水"]
    if is_kurozu:
        assert [m.s.cards[i].name for i in m.s.hand] == ["表情の基本", "祝福"]
        assert m.s.stamina == 28
        assert m.s.tbuff.get("double_cost") == 1
        assert m.s.next_cost == (0, 2)
    else:
        assert [m.s.cards[i].name for i in m.s.held] == ["祝福"]
        assert m.s.stance == "preserve"


def test_pile_drink_picker_scrolls_to_find_offscreen_target(monkeypatch):
    monkeypatch.setattr(road, "nap", AsyncMock())
    detail = _drink_detail_view("初星黒酢", 2.0)
    page1 = _pile_modal_view(
        3.0,
        [("ラブリーウインク", (.10, .42, .22, .16), None), ("ポーズの基本", (.38, .42, .22, .16), None)],
        labels=[("ラブリーウインク", (.10, .59, .22, .03)), ("ポーズの基本", (.38, .59, .22, .03))],
        confirm_state="dim",
    )
    page2 = _pile_modal_view(
        4.0,
        [("祝福", (.10, .42, .22, .16), None)],
        labels=[("祝福", (.10, .59, .22, .03))],
        confirm_state="dim",
    )
    selected = _pile_modal_view(
        5.0,
        [("祝福", (.10, .42, .22, .16), None)],
        labels=[("祝福", (.10, .59, .22, .03))],
        preview="祝福",
        confirm_state="primary",
        placeholder=False,
    )
    closed = View([El("button", (.85, .58, .12, .06), "SKIP", state="secondary")], 6.0, size=(540, 960))
    scenes = iter([detail, page1, page2, selected, closed])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    wheels: list[tuple[int, int, int]] = []
    taps: list[str] = []

    async def fake_wheel(x, y, notches):
        wheels.append((x, y, notches))

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(_scene=fake_scene, poke=AsyncMock(), tap=fake_tap, wheel=fake_wheel)
    ok = asyncio.run(road.use_drink(
        r, 1, "初星黒酢", coord=(160, 900), cur_view=View([], 1.0), pile_target=("祝福", (0, 0, 0, 0)),
    ))
    assert ok is True
    assert len(wheels) == 1 and wheels[0][2] == 6
    assert taps == ["使う", "祝福", "決定"]


def test_pile_drink_picker_skips_wrong_upgrade_copy_and_confirms_exact_copy(monkeypatch):
    monkeypatch.setattr(road, "nap", AsyncMock())
    detail = _drink_detail_view("初星黒酢", 2.0)
    # Two art-only tiles (no OCR labels): left is 祝福+, right is 祝福.
    page = _pile_modal_view(
        3.0,
        [("祝福", (.10, .42, .22, .16), None), ("祝福", (.38, .42, .22, .16), None)],
        confirm_state="dim",
    )
    wrong_preview = _pile_modal_view(
        4.0,
        [("祝福", (.10, .42, .22, .16), None), ("祝福", (.38, .42, .22, .16), None)],
        preview="祝福+",
        confirm_state="primary",
        placeholder=False,
    )
    right_preview = _pile_modal_view(
        5.0,
        [("祝福", (.10, .42, .22, .16), None), ("祝福", (.38, .42, .22, .16), None)],
        preview="祝福",
        confirm_state="primary",
        placeholder=False,
    )
    closed = View([El("button", (.85, .58, .12, .06), "SKIP", state="secondary")], 6.0, size=(540, 960))
    scenes = iter([detail, page, wrong_preview, right_preview, closed])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    tapped_xs: list[tuple[str, float]] = []

    async def fake_tap(el, *args):
        tapped_xs.append((el.text, round(el.cx, 2)))

    r = SimpleNamespace(_scene=fake_scene, poke=AsyncMock(), tap=fake_tap)
    ok = asyncio.run(road.use_drink(
        r, 1, "初星黒酢", coord=(160, 900), cur_view=View([], 1.0), pile_target=("祝福", (0, 0, 0, 0)),
    ))
    assert ok is True
    assert tapped_xs == [("使う", 0.5), ("祝福", 0.21), ("祝福", 0.49), ("決定", 0.73)]


def test_pile_picker_ignores_cost_digits_and_adjacent_column_labels():
    # Tight 3-column grid (0.01 horizontal gap < 0.25 * 0.21) with overlaid cost digits & badge text.
    view = _pile_modal_view(
        3.0,
        [
            ("祝福", (.06, .42, .21, .16), None),
            ("祝福", (.28, .42, .21, .16), None),
            ("ポーズの基本", (.50, .42, .21, .16), None),
        ],
        labels=[
            ("祝福+", (.06, .59, .21, .03)),
            ("祝福", (.28, .59, .21, .03)),
            ("ポーズの基本", (.50, .59, .21, .03)),
            ("2", (.29, .43, .04, .03)),
            ("3", (.07, .43, .04, .03)),
            ("0", (.51, .43, .04, .03)),
            ("SSR", (.43, .43, .05, .03)),
        ],
        confirm_state="dim",
    )
    _, tiles = battle_targets.pile_picker_modal(view)
    assert battle_targets._tile_nearby_card_labels(view, tiles[0], 0.86) == ["祝福+"]
    assert battle_targets._tile_nearby_card_labels(view, tiles[1], 0.86) == ["祝福"]
    assert battle_targets._tile_nearby_card_labels(view, tiles[2], 0.86) == ["ポーズの基本"]

    base_hits = battle_targets.pile_picker_candidates(view, "祝福")
    assert len(base_hits) == 1
    assert base_hits[0] == (tiles[1], True)

    plus_hits = battle_targets.pile_picker_candidates(view, "祝福+")
    assert len(plus_hits) == 1
    assert plus_hits[0] == (tiles[0], True)


@pytest.mark.parametrize("case", [
    "custom_mismatch",
    "missing_confirm",
    "dim_confirm",
    "wrong_card",
    "unverified_plus",
    "scroll_exhausted",
])
def test_pile_drink_picker_fail_closed_negative_cases(case, monkeypatch):
    monkeypatch.setattr(road, "nap", AsyncMock())
    detail = _drink_detail_view("初星黒酢", 2.0)

    if case == "custom_mismatch":
        page = _pile_modal_view(
            3.0,
            [("祝福", (.10, .42, .22, .16), {"kind": "card", "custom_levels": (1, 0, 0, 0)})],
            labels=[("祝福", (.10, .59, .22, .03))],
            confirm_state="dim",
        )
        seq = [detail, page]
    elif case == "missing_confirm":
        page = _pile_modal_view(
            3.0,
            [("祝福", (.10, .42, .22, .16), None)],
            confirm_state=None,
        )
        seq = [detail, page]
    elif case == "dim_confirm":
        page = _pile_modal_view(
            3.0,
            [("祝福", (.10, .42, .22, .16), None)],
            labels=[("祝福", (.10, .59, .22, .03))],
            confirm_state="dim",
        )
        after_tap = _pile_modal_view(
            4.0,
            [("祝福", (.10, .42, .22, .16), None)],
            labels=[("祝福", (.10, .59, .22, .03))],
            preview="祝福",
            confirm_state="dim",
            placeholder=False,
        )
        seq = [detail, page, after_tap]
    elif case == "wrong_card":
        page = _pile_modal_view(
            3.0,
            [("祝福", (.10, .42, .22, .16), None)],
            confirm_state="dim",
        )
        after_tap = _pile_modal_view(
            4.0,
            [("祝福", (.10, .42, .22, .16), None)],
            preview="静かな意志",
            confirm_state="primary",
            placeholder=False,
        )
        seq = [detail, page, after_tap]
    elif case == "unverified_plus":
        # Art-only tile with no label AND no preview text cannot prove 祝福 vs 祝福+.
        page = _pile_modal_view(
            3.0,
            [("祝福", (.10, .42, .22, .16), None)],
            confirm_state="dim",
        )
        after_tap = _pile_modal_view(
            4.0,
            [("祝福", (.10, .42, .22, .16), None)],
            preview=None,
            confirm_state="primary",
            placeholder=False,
        )
        seq = [detail, page, after_tap]
    else:  # scroll_exhausted
        page1 = _pile_modal_view(
            3.0,
            [("ラブリーウインク", (.10, .42, .22, .16), None)],
            labels=[("ラブリーウインク", (.10, .59, .22, .03))],
            confirm_state="dim",
        )
        page2 = _pile_modal_view(
            4.0,
            [("ラブリーウインク", (.10, .42, .22, .16), None)],
            labels=[("ラブリーウインク", (.10, .59, .22, .03))],
            confirm_state="dim",
        )
        seq = [detail, page1, page2]

    scenes = iter(seq)

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        if not want(v):
            raise Failed(f"waited for {what}")
        return v

    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        _scene=fake_scene,
        poke=AsyncMock(),
        tap=fake_tap,
        **({"wheel": AsyncMock()} if case == "scroll_exhausted" else {}),
    )
    with pytest.raises(Failed):
        asyncio.run(road.use_drink(
            r, 1, "初星黒酢", coord=(160, 900), cur_view=View([], 1.0), pile_target=("祝福", (0, 0, 0, 0)),
        ))
    assert "決定" not in taps


@pytest.mark.parametrize("case", ["missing", "stale", "name_only", "full", "empty", "consumed", "duplicate"])
def test_drink_never_substitutes_a_random_target(case):
    m = mirror("初星黒酢", "初星黒酢")
    a = sim.drink_action(int(case == "duplicate"))
    stats = search.Stats({a: (1., 1)})
    target = sim.option_key(m.s, 3)
    if case == "stale":
        m.s.mods[3] = (2, 0, 0, 0)
    if case == "full":
        m.sync_hand(m.names)
    if case == "empty":
        m.s.removed, m.s.deck = list(m.s.deck), []
    if case == "consumed":
        m.s.drinks[0] = None
    if case not in ("missing", "full", "empty"):
        stats.choices[a] = (target[0] if case == "name_only" else target,)
    before = road.search_key(m.s)
    with pytest.raises(Failed, match="target|illegal"):
        asyncio.run(road.play_ranked_drink(SimpleNamespace(), m, a, stats, {}, [], None))
    assert road.search_key(m.s) == before


def test_drink_duplicate_needs_every_occurrence_and_distinct_detections():
    drinks = ["初星水", None, "初星水"]
    one = (0, "初星水", (56, 80))
    two = (1, "初星水", (112, 80))
    for live in ([one], [one, one], [one, (1, one[1], one[2])]):
        assert road.drink_screen_coord(drinks, 0, live_drinks=live) is None
    assert road.drink_screen_coord(drinks, 2, live_drinks=[one, two]) == (1, two[2])


@pytest.mark.parametrize("change", ["scene", "turns_left", "hand", "hp", "select", "skip"])
def test_drink_rejects_stale_decision_before_poke(change, monkeypatch):
    m = mirror("初星水")
    a = sim.drink_action(0)
    hud = dict(turns_left=5, hand=[("表情の基本", 120.)], hp=30, score=0, select=False, skip=True)
    current = dict(hud, **{change: dict(turns_left=4, hand=[], hp=24, select=True, skip=False, scene=None)[change]})
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=current))

    async def scene(*args):
        return View([], 0 if change == "scene" else time.time())

    with pytest.raises(Failed, match="stale|battle changed"):
        asyncio.run(road.play_ranked_drink(SimpleNamespace(_scene=scene), m, a, {a: (1., 1)}, hud, [], None))
    assert m.remaining_drinks() == ["初星水"]


@pytest.mark.parametrize("case", ["stale", "bare", "choice", "dim", "multiple", "wrong"])
def test_drink_never_confirms_an_unknown_secondary_dialog(case, monkeypatch):
    monkeypatch.setattr(road, "nap", AsyncMock())
    box = (.2, .1, .5, .05)
    title = El("text", box, "Pドリンク詳細")
    name = El("text", box, "初星水")
    ok = El("button", box, "決定", state="dim" if case == "dim" else "primary")
    first = View([title, name, El("button", box, "使う", state="primary")], 2.)
    post = View([title, name, ok], 2. if case == "stale" else 3.)
    if case == "bare":
        post.elements = [ok]
    if case == "choice":
        post.elements.append(El("text", box, "カードを選択"))
    if case == "multiple":
        post.elements.append(ok)
    if case == "wrong":
        post.elements[1] = El("text", box, "初星黒酢")
    r = SimpleNamespace(_scene=AsyncMock(side_effect=[first, post]), poke=AsyncMock(), tap=AsyncMock())
    with pytest.raises(Failed):
        asyncio.run(road.use_drink(r, 0, "初星水", coord=(1, 1), cur_view=View([], 1.)))
    assert [c.args[0].text for c in r.tap.await_args_list] == ["使う"]


@pytest.mark.parametrize(("path", "expected"), [
    ("shots/produce/22_lesson_battle_hud.jpg", ["初星ホエイプロテイン", "ブーストエキス"]),
    ("shots/produce/37_week10_midterm_hud.jpg", ["初星ホエイプロテイン", "ブーストエキス", "ビタミンドリンク"]),
    ("produce/reviews/20261212-105104-t5.jpg", []),
])
def test_drink_rows_from_saved_battles(path, expected):
    if not (CONFIG.data / path).is_file() or not (CONFIG.data / "zukan/zukan.json").is_file():
        pytest.skip("saved battle and drink icon catalogue required")
    frame = cv2.imread(str(CONFIG.data / path))
    live = road.read_battle_drinks(frame, zukan_root=CONFIG.data / "zukan")
    assert [name for _, name, _ in live] == expected
    for slot, _, point in live:
        assert road.drink_screen_coord(expected, slot, live_drinks=live) == (slot, point)


@pytest.mark.parametrize("case", ["stale", "no_header", "background", "unknown", "conflict", "multiple"])
def test_drink_requires_fresh_identified_detail_and_one_enabled_use(case, monkeypatch):
    monkeypatch.setattr(road, "nap", AsyncMock())
    box = (.2, .1, .5, .05)
    use = El("button", box, "使う", state="" if case == "unknown" else "primary")
    v = View([El("text", box, "Pドリンク詳細"), El("text", box, "初星水"), use], 2.)
    if case == "no_header":
        v.elements.pop(0)
    if case == "background":
        v.elements[1].kind = "tile"
    if case == "conflict":
        v.elements.append(El("text", box, "ビタミンドリンク"))
    if case == "multiple":
        v.elements.append(use)
    r = SimpleNamespace(_scene=AsyncMock(return_value=v), poke=AsyncMock(), tap=AsyncMock())
    attempt = road.use_drink(r, 0, "初星水", coord=(1, 1), cur_view=View([], 2. if case == "stale" else 1.))
    if case == "stale":
        with pytest.raises(Failed, match="stale"):
            asyncio.run(attempt)
    else:
        assert not asyncio.run(attempt)
    r.tap.assert_not_awaited()


def test_ranked_drink_maps_current_scaled_frame_and_rejects_conflicting_tiles(monkeypatch):
    path = CONFIG.data / "shots/produce/37_week10_midterm_hud.jpg"
    if not path.is_file() or not (CONFIG.data / "zukan/zukan.json").is_file():
        pytest.skip("saved midterm and drink icon catalogue required")
    original = cv2.imread(str(path))
    frame = cv2.resize(original, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
    m = mirror("初星ホエイプロテイン", "ブーストエキス", "ビタミンドリンク")
    a = sim.drink_action(2)
    hud = dict(turns_left=5, hand=[("表情の基本", 120.)], hp=30, score=0, select=False, skip=True)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=dict(hud, frame=frame)))
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(road, "use_drink", confirm)
    tiles = [El("tile", (.1, .2, .1, .1), "初星水", tile_class="drink")]

    async def scene(*args):
        return View(tiles, time.time())

    r = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert not asyncio.run(road.play_ranked_drink(r, m, a, {a: (1., 1)}, hud, [], None))
    confirm.assert_not_awaited()
    tiles.clear()
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"好調": {"turns": 3}}))
    icons = road.read_battle_drinks(frame, zukan_root=CONFIG.data / "zukan")
    original_read = road.read_battle_drinks
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw:
                        icons[:-1] if confirm.await_count else original_read(source, **kw))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    assert asyncio.run(road.play_ranked_drink(r, m, a, {a: (1., 1)}, hud, [], None))
    assert confirm.await_args.args[1:] == (2, "ビタミンドリンク")
    point = original_read(original, zukan_root=CONFIG.data / "zukan")[2][2]
    assert confirm.await_args.kwargs["coord"] == tuple(2 * v for v in point)
    assert m.s.turn == 2 and m.remaining_drinks() == ["初星ホエイプロテイン", "ブーストエキス"]


def test_incomplete_drink_proof_preserves_inventory_and_replans(monkeypatch):
    m = mirror("初星水")
    a = sim.drink_action(0)
    hud = dict(turns_left=4, hand=[("表情の基本", 120.)], hp=18, score=11008, genki=5, select=False, skip=True)

    async def scene(*args):
        return View([], time.time())

    read = AsyncMock(return_value=dict(hud, genki=None))
    monkeypatch.setattr(road, "read_hud", read)
    monkeypatch.setattr(road, "nap", AsyncMock())
    use = AsyncMock()
    monkeypatch.setattr(road, "use_drink", use)
    r = SimpleNamespace(_scene=scene)
    assert not asyncio.run(road.play_ranked_drink(r, m, a, {a: (1., 1)}, hud, [], None))
    assert read.await_count == 3
    assert not asyncio.run(road.play_ranked_drink(r, m, a, {a: (1., 1)}, dict(hud, hand_partial=True), [], None))
    assert read.await_count == 3
    use.assert_not_awaited()
    assert m.remaining_drinks() == ["初星水"]


def test_preselection_drink_ocr_timeout_replans_without_a_tap():
    m = mirror("初星水")
    hud = dict(turns_left=12, hand=[("静かな意志+",107.),("ステップの基本",272.),("天下無双",432.)],
               hp=36, score=0, select=False, skip=True)
    a = sim.drink_action(0)
    async def delayed(want, what, timeout):
        assert timeout >= 10 and not want(View([],0))
        raise Failed("waited 5 s for current P-drink inventory")
    assert not asyncio.run(road.play_ranked_drink(SimpleNamespace(_scene=delayed),m,a,{a:(1.,1)},hud,[],None))
    assert m.remaining_drinks() == ["初星水"]


@pytest.mark.parametrize("current",[{},dict(turns_left=10,hp=32,score=895,skip=True,hand=[("眠気",36)])])
def test_live_replans_without_input_on_transient_drink_hud(monkeypatch,current):
    m = mirror("初星水")
    a = sim.drink_action(0)
    hud = dict(turns_left=10, hp=32, score=895, skip=True, hand=[("トークタイム",146.)])
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=current))
    async def scene(*args):
        return View([], time.time())
    run=SimpleNamespace(road_produce=True,_scene=scene)
    assert not asyncio.run(road.play_ranked_drink(run,m,a,{a:(1.,1)},hud,[],None))
    assert m.remaining_drinks()==["初星水"]
    assert run.road_drink_stale is True


def test_play_ranked_drink_retries_transient_empty_hand_only(monkeypatch):
    import numpy as np

    frame = np.zeros((960, 540, 3), np.uint8)
    m = mirror("初星ホエイプロテイン", "ブーストエキス", "ビタミンドリンク")
    a = sim.drink_action(2)
    hud = dict(turns_left=5, hand=[("表情の基本", 120.)], hp=30, score=0, genki=4, select=False, skip=True, frame=frame)
    empty = dict(hud, hand=[])
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"好調": {"turns": 3}}))
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(road, "use_drink", confirm)
    icons = [
        (0, "初星ホエイプロテイン", (80, 900)),
        (1, "ブーストエキス", (160, 900)),
        (2, "ビタミンドリンク", (240, 900)),
    ]
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw: icons[:-1] if confirm.await_count else icons)
    monkeypatch.setattr(road, "drink_screen_coord", lambda drinks, slot, live_drinks=None: (slot, (240, 900)))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)

    async def scene(*args):
        return View([], time.time())

    # 1. Transient empty hand on attempt 0 recovers on attempt 1 without burning stale_reads.
    reads = AsyncMock(side_effect=[empty, hud, hud])
    monkeypatch.setattr(road, "read_hud", reads)
    r = SimpleNamespace(road_produce=True, service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert asyncio.run(road.play_ranked_drink(r, m, a, {a: (1., 1)}, hud, [], None))
    assert reads.await_count == 3 and confirm.await_count == 1 and r.road_drink_refusal is None

    # 2. Persistent empty hand exhausts all 3 attempts then withholds stale=True without input.
    m2 = mirror("初星ホエイプロテイン", "ブーストエキス", "ビタミンドリンク")
    confirm.reset_mock()
    reads_fail = AsyncMock(side_effect=[empty, empty, empty])
    monkeypatch.setattr(road, "read_hud", reads_fail)
    r2 = SimpleNamespace(road_produce=True, service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert not asyncio.run(road.play_ranked_drink(r2, m2, a, {a: (1., 1)}, hud, [], None))
    assert reads_fail.await_count == 3 and r2.road_drink_stale is True
    confirm.assert_not_awaited()

    # 3. Genuine scalar change refuses on attempt 0 without retrying.
    reads_hp = AsyncMock(side_effect=[dict(hud, hp=28), hud])
    monkeypatch.setattr(road, "read_hud", reads_hp)
    r3 = SimpleNamespace(road_produce=True, service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert not asyncio.run(road.play_ranked_drink(r3, m2, a, {a: (1., 1)}, hud, [], None))
    assert reads_hp.await_count == 1 and r3.road_drink_stale is True


@pytest.mark.parametrize("case", ["full", "empty", "mixed_modified"])
def test_pile_drink_withholds_cleanly_in_live_produce_before_input(case):
    m = mirror("初星黒酢")
    a = sim.drink_action(0)
    stats = search.Stats({a: (1.0, 1)})
    if case == "full":
        m.sync_hand(m.names)
    elif case == "empty":
        m.s.removed, m.s.deck = list(m.s.deck), []
    else:
        stats.choices[a] = (sim.option_key(m.s, 3),)
    before = road.search_key(m.s), m.rng.getstate()
    r = SimpleNamespace(road_produce=True, poke=AsyncMock(), tap=AsyncMock())
    assert asyncio.run(road.play_ranked_drink(r, m, a, stats, {}, [], None)) is False
    assert r.road_drink_state == "refused"
    assert r.road_drink_stale is False
    assert r.road_drink_refusal
    assert (road.search_key(m.s), m.rng.getstate()) == before
    r.poke.assert_not_awaited()
    r.tap.assert_not_awaited()


@pytest.mark.parametrize("case", ["consumed", "stale", "stale_on_full"])
def test_pile_drink_still_fails_closed_on_mirror_desync_in_live_produce(case):
    m = mirror("初星黒酢")
    a = sim.drink_action(0)
    stats = search.Stats({a: (1.0, 1)})
    target = sim.option_key(m.s, 3)
    if case == "consumed":
        m.s.drinks[0] = None
        stats.choices[a] = (target,)
    elif case == "stale":
        m.s.mods[3] = (2, 0, 0, 0)
        stats.choices[a] = (target,)
    else:
        m.sync_hand(m.names)
        stats.choices[a] = (target,)
    before = road.search_key(m.s)
    r = SimpleNamespace(road_produce=True, poke=AsyncMock(), tap=AsyncMock())
    with pytest.raises(Failed, match="target|illegal"):
        asyncio.run(road.play_ranked_drink(r, m, a, stats, {}, [], None))
    assert road.search_key(m.s) == before
    r.poke.assert_not_awaited()
    r.tap.assert_not_awaited()


@pytest.mark.parametrize(("drink_name", "desc_line"), [
    ("初星黒酢", "山札か捨札にあるスキルカードを選択し、手"),
    ("ほっと緑茶", "山札か捨札にあるスキルカードを選択し、保留"),
])
def test_pile_drink_detail_matches_own_choice_description_and_stays_fail_closed(drink_name, desc_line):
    # Live W16 T1/T2 popup structure: header as dim button, drink title as text,
    # description mentioning `選択`, `キャンセル` + `使う`, plus icon tiles.
    detail = View([
        El("button", (.037, .554, .767, .049), "Pドリンク詳細", state="dim"),
        El("button", (.759, .621, .167, .033), "捨てる", state="dim"),
        El("button", (.126, .875, .356, .063), "キャンセル", state="secondary"),
        El("button", (.522, .877, .352, .058), "使う", state="primary"),
        El("text", (.259, .627, .174, .029), drink_name),
        El("text", (.265, .672, .670, .021), desc_line),
        El("text", (.261, .700, .143, .022), "札に移動"),
        El("tile", (.070, .624, .178, .100), drink_name),
        El("tile", (.054, .906, .080, .044), drink_name),
    ], 10.0, size=(540, 960))
    assert road._drink_modal_matches(detail, drink_name) is True

    # Opening detail before `使う` settles is accepted as incomplete, not rejected.
    opening = View([e for e in detail.elements if e.text != "使う"], 10.0, size=(540, 960))
    assert road._drink_incomplete(opening, drink_name) is True

    # Wrong drink requested against the same popup must fail closed.
    assert road._drink_modal_matches(detail, "厳選初星マキアート") is False
    assert road._drink_incomplete(opening, "厳選初星マキアート") is False

    # Non-pile drink with `選択` text must remain rejected.
    non_pile = View(
        [El(e.kind, e.box, "初星水" if e.text == drink_name else e.text, state=e.state) for e in detail.elements],
        10.0,
        size=(540, 960),
    )
    assert road._drink_modal_matches(non_pile, "初星水") is False
    assert road._drink_incomplete(
        View([e for e in non_pile.elements if e.text != "使う"], 10.0, size=(540, 960)),
        "初星水",
    ) is False

    # Any modal with a `決定` button + `選択` (secondary confirm / pile picker) must remain rejected.
    with_confirm = View(
        detail.elements + [El("button", (.55, .86, .35, .06), "決定", state="primary")],
        10.0,
        size=(540, 960),
    )
    assert road._drink_modal_matches(with_confirm, drink_name) is False
    assert road._drink_incomplete(with_confirm, drink_name) is False


def _live_move_to_hand_view(
    ts: float,
    *,
    confirm_state: str = "dim",
    preview_card: str | None = None,
    preview_thumb: bool = False,
    placeholder: bool = True,
) -> View:
    """Real live W16 `初星黒酢` `手札へ移動` 4x4 modal layout (with `移動` confirm)."""
    els: list[El] = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.6667, 0.026, 0.2944, 0.0312), "スカド認"),
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state=confirm_state),
    ]
    if placeholder:
        els.append(El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"))
    if preview_thumb and preview_card is not None:
        els.append(El("tile", (0.055, 0.085, 0.20, 0.11), preview_card.removesuffix("+"), tile_class="card", ref={"kind": "card"}))
    if preview_card is not None:
        els.append(El("text", (0.275, 0.095, 0.40, 0.03), preview_card))
    grid = [
        ("エキサイト", 0.113, 0.3115), ("パンプアップ", 0.3148, 0.3115),
        ("飛躍+", 0.5185, 0.3115), ("飛躍+", 0.7222, 0.3115),
        ("祝福", 0.113, 0.426), ("成就", 0.3148, 0.426),
        ("覚醒", 0.5204, 0.426), ("最高傑作", 0.7222, 0.425),
        ("ひと呼吸", 0.113, 0.5396), ("演出計画", 0.3167, 0.5396),
        ("静かな意志", 0.5185, 0.5406), ("発勝負", 0.7241, 0.5406),
        ("無自覚チャーム", 0.113, 0.6542), ("国民的アイドル", 0.3167, 0.6552),
        ("魅惑の視線", 0.5204, 0.6552), ("なりきりデビル", 0.7241, 0.6542),
    ]
    for name, x, y in grid:
        els.append(El("tile", (x, y, 0.165, 0.093), name, tile_class="card", ref={"kind": "card"}))
    # Dimmed background drink icon below the `移動` button must be ignored.
    els.append(El("tile", (0.0389, 0.9115, 0.0926, 0.0531), "厳選初星マキアート", tile_class="drink", ref={"kind": "drink", "id": 19}))
    return View(els, ts, size=(540, 960))


def test_live_move_to_hand_pile_picker_modal_and_selection_preview():
    from gk.agent import produce

    v = _live_move_to_hand_view(10.0)
    modal = battle_targets.pile_picker_modal(v)
    assert modal is not None
    confirm, tiles = modal
    assert confirm.text == "移動" and confirm.state == "dim"
    assert len(tiles) == 16
    assert battle_targets.is_battle_pile_picker(v) is True
    assert battle_targets.pile_picker_op(v) == "hand_pick"

    info = produce.inspect_produce_screen(v)
    assert info.kind == "lesson_or_exam"
    assert info.cues == ("pile_picker",)

    assert len(battle_targets.pile_picker_candidates(v, "なりきりデビル+")) == 1
    assert len(battle_targets.pile_picker_candidates(v, "最高傑作")) == 1
    assert len(battle_targets.pile_picker_candidates(v, "飛躍+")) == 2
    assert len(battle_targets.pile_picker_candidates(v, "パンプアップ+")) == 1
    assert len(battle_targets.pile_picker_candidates(v, "一発勝負")) == 1
    assert battle_targets.pile_picker_candidates(v, "飛躍") == []

    # Post-tap view: placeholder gone, preview thumbnail + full name in top panel, `移動` enabled.
    selected = _live_move_to_hand_view(
        11.0,
        confirm_state="primary",
        preview_card="なりきりデビル+",
        preview_thumb=True,
        placeholder=False,
    )
    sel_modal = battle_targets.pile_picker_modal(selected)
    assert sel_modal is not None
    assert sel_modal[0].text == "移動" and sel_modal[0].state == "primary"
    assert len(sel_modal[1]) == 16
    assert battle_targets.pile_picker_selection_matches(selected, "なりきりデビル+", label_exact=False) is sel_modal[0]
    assert battle_targets.pile_picker_selection_matches(selected, "なりきりデビル", label_exact=False) is None

    # Negative guards: SKIP battle screen, dialog overlay, and non-pile modal.
    with_skip = View(v.elements + [El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 12.0, size=(540, 960))
    assert battle_targets.pile_picker_modal(with_skip) is None
    assert battle_targets.is_battle_pile_picker(with_skip) is False

    with_dialog = View(v.elements + [El("dialog", (0.1, 0.2, 0.8, 0.5), "確認")], 12.0, size=(540, 960))
    assert battle_targets.pile_picker_modal(with_dialog) is None
    assert battle_targets.is_battle_pile_picker(with_dialog) is False

    non_pile = View([
        El("text", (0.15, 0.06, 0.70, 0.04), "カードを選択"),
        El("tile", (0.10, 0.42, 0.22, 0.16), "祝福", tile_class="card", ref={"kind": "card"}),
        El("button", (0.55, 0.86, 0.35, 0.06), "決定", state="primary"),
    ], 12.0, size=(540, 960))
    assert battle_targets.is_battle_pile_picker(non_pile) is False


def test_resume_lesson_recovers_open_move_to_hand_pile_picker(tmp_path, monkeypatch):
    import json
    from gk.exam import traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()
    m = road.Mirror(
        ["大胆不敵", "祝福", "最高傑作", "なりきりデビル+", "演出計画"],
        [1.0] * 8,
        37,
        lib,
        drinks=["初星黒酢", "厳選初星マキアート"],
        is_lesson=True,
        clear_score=455,
        perfect_score=800,
    )
    m.s.turn = 4
    m.sync_hand(["大胆不敵"])

    trace_name = "test-idol-produce-lesson-1000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    row_t = 1005.0
    trace_path.write_text(
        json.dumps({
            "t": row_t,
            "turn": 4,
            "turns_left": 5,
            "hud": {"hp": 37, "genki": 2, "score": 33, "rivals": []},
            "hand": ["大胆不敵"],
            "play": "大胆不敵",
        }) + "\n"
    )
    traces.snapshot_path(trace_path).write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage_key": "produce-lesson",
        "saved": 1001.0,
        "turns": ["vi"] * 8,
    }, ensure_ascii=False))
    state_snap_path = traces.state_snapshot_path(trace_path)
    state_snap_path.write_text(json.dumps({
        "version": 1,
        "t": 1006.0,
        "turn": 4,
        "turns_left": 5,
        "last_row_t": row_t,
        "state": m.s.to_snapshot(),
    }, ensure_ascii=False))
    (road_dir / "current.json").write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage": None,
        "stage_key": "produce-lesson",
        "trace": trace_name,
        "t": 1006.0,
    }, ensure_ascii=False))

    monkeypatch.setattr(
        road.search,
        "evaluate_choices",
        lambda s, a, **kw: [((("なりきりデビル+", (0, 0, 0, 0)),), 940.0, 20, 4400.0)],
    )

    open_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3115, 0.165, 0.093), "祝福", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.315, 0.3115, 0.165, 0.093), "最高傑作", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.519, 0.3115, 0.165, 0.093), "なりきりデビル", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.722, 0.3115, 0.165, 0.093), "演出計画", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="dim"),
    ], 1010.0, size=(540, 960))
    selected_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("tile", (0.055, 0.085, 0.20, 0.11), "なりきりデビル", tile_class="card", ref={"kind": "card"}),
        El("text", (0.275, 0.095, 0.40, 0.03), "なりきりデビル+"),
        El("tile", (0.113, 0.3115, 0.165, 0.093), "祝福", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.315, 0.3115, 0.165, 0.093), "最高傑作", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.519, 0.3115, 0.165, 0.093), "なりきりデビル", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.722, 0.3115, 0.165, 0.093), "演出計画", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="primary"),
    ], 1011.0, size=(540, 960))
    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 1012.0, size=(540, 960))
    scenes = iter([selected_modal, closed_hud])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(1000.0, 1009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=open_modal),
        _scene=fake_scene,
        tap=fake_tap,
        step=AsyncMock(),
    )
    battle_spec = {"kind": "lesson", "turn_type": "vi", "turns": 8}

    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5)) is True
    assert taps == ["なりきりデビル", "移動"]
    updated = json.loads(state_snap_path.read_text())
    restored = sim.State.from_snapshot(updated["state"], lib=lib)
    assert [restored.cards[i].name for i in restored.hand] == ["大胆不敵", "なりきりデビル+"]
    assert restored.drinks[0] is None and restored.drinks[1].name == "厳選初星マキアート"
    assert restored.tbuff.get("double_cost") == 1 and restored.next_cost == (0, 2)
    assert updated["last_row_t"] == row_t

    # Negative fail-closed checks: no lesson_trace_windows, foreign tile, wrong op drink.
    r_no_win = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=None,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=open_modal),
        tap=AsyncMock(),
    )
    assert asyncio.run(road._maybe_recover_open_pile_picker(r_no_win, battle_spec, lib, budget=0.5)) is False
    r_no_win.tap.assert_not_awaited()

    # Now snapshot has 初星黒酢 already consumed -> must fail closed without tapping.
    r_spent = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(1000.0, 1009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=open_modal),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="expected 1 matching pile drink"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_spent, battle_spec, lib, budget=0.5))
    r_spent.tap.assert_not_awaited()

    # Restore snapshot with 初星黒酢, then test a modal with a tile not in snapshot pile.
    state_snap_path.write_text(json.dumps({
        "version": 1, "t": 1006.0, "turn": 4, "turns_left": 5, "last_row_t": row_t,
        "state": m.s.to_snapshot(),
    }, ensure_ascii=False))
    foreign_modal = View(
        open_modal.elements + [El("tile", (0.113, 0.426, 0.165, 0.093), "飛躍+", tile_class="card", ref={"kind": "card"})],
        1010.0,
        size=(540, 960),
    )
    r_foreign = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(1000.0, 1009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=foreign_modal),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="not in snapshot pile"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_foreign, battle_spec, lib, budget=0.5))
    r_foreign.tap.assert_not_awaited()

    # `山札の上へ移動` (`top_pick`) must not match a `hand_pick` drink (`初星黒酢`) as a wildcard.
    top_pick_modal = View(
        [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "山札の上へ移動", state="secondary"),
            *open_modal.elements[1:],
        ],
        1010.0,
        size=(540, 960),
    )
    assert battle_targets.pile_picker_op(top_pick_modal) == "top_pick"
    r_top_pick = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(1000.0, 1009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=top_pick_modal),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="expected 1 matching pile drink"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_top_pick, battle_spec, lib, budget=0.5))
    r_top_pick.tap.assert_not_awaited()


def test_pile_picker_icon_preview_base_match_and_already_selected_initial_modal(tmp_path, monkeypatch):
    import json
    from gk.exam import traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()

    # Live selected-preview layout: `kind="icon"` preview title `ひと呼吸+`, preview thumbnail `ひと呼吸`, `移動` primary.
    selected_icon_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("icon", (0.2648, 0.0229, 0.1981, 0.0875), "ひと呼吸+"),
        El("button", (0.8778, 0.0833, 0.0741, 0.0385), "7", state="dim"),
        El("text", (0.6667, 0.026, 0.2944, 0.0312), "スカード確認"),
        El("text", (0.3352, 0.1167, 0.2593, 0.0323), "好調4ターン"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.113, 0.3115, 0.165, 0.093), "祝福", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.315, 0.3115, 0.165, 0.093), "最高傑作", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.519, 0.3115, 0.165, 0.093), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.722, 0.3115, 0.165, 0.093), "演出計画", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 2010.0, size=(540, 960))

    sel_modal = battle_targets.pile_picker_modal(selected_icon_modal)
    assert sel_modal is not None
    confirm, tiles = sel_modal
    assert confirm.text == "移動" and confirm.state == "primary" and len(tiles) == 4

    # `kind="icon"` preview matches exact `+`, allows base match only when `allow_base_match=True`,
    # and rejects wrong cards or conflicting preview titles.
    assert battle_targets.pile_picker_selection_matches(selected_icon_modal, "ひと呼吸+", allow_base_match=False) is confirm
    assert battle_targets.pile_picker_selection_matches(selected_icon_modal, "ひと呼吸", allow_base_match=True) is confirm
    assert battle_targets.pile_picker_selection_matches(selected_icon_modal, "ひと呼吸", allow_base_match=False) is None
    assert battle_targets.pile_picker_selection_matches(selected_icon_modal, "祝福", allow_base_match=True) is None

    conflicting_preview = View(
        selected_icon_modal.elements + [El("text", (0.27, 0.06, 0.2, 0.03), "ひと呼吸")],
        2010.5,
        size=(540, 960),
    )
    assert battle_targets.pile_picker_selection_matches(conflicting_preview, "ひと呼吸", allow_base_match=True) is None

    # `_pile_target_allows_base_match` is True only when the pile has a single `+` variant (never both X and X+).
    m_single = road.Mirror(
        ["大胆不敵", "祝福", "最高傑作", "ひと呼吸", "演出計画"],
        [1.0] * 8,
        37,
        lib,
        drinks=["初星黒酢"],
        is_lesson=True,
        clear_score=455,
        perfect_score=800,
    )
    m_single.sync_hand(["大胆不敵"])
    assert road._pile_target_allows_base_match(m_single.s, "ひと呼吸") is True

    m_both = road.Mirror(
        ["大胆不敵", "祝福", "ひと呼吸", "ひと呼吸+", "演出計画"],
        [1.0] * 8,
        37,
        lib,
        drinks=["初星黒酢"],
        is_lesson=True,
        clear_score=455,
        perfect_score=800,
    )
    m_both.sync_hand(["大胆不敵"])
    assert road._pile_target_allows_base_match(m_both.s, "ひと呼吸") is False

    # Already-selected `initial_modal` in `_maybe_recover_open_pile_picker`: taps `移動` directly
    # without tapping the tile a second time.
    trace_name = "test-idol-produce-lesson-2000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    row_t = 2005.0
    trace_path.write_text(json.dumps({
        "t": row_t,
        "turn": 4,
        "turns_left": 5,
        "hud": {"hp": 37, "genki": 2, "score": 33, "rivals": []},
        "hand": ["大胆不敵"],
        "play": "大胆不敵",
    }) + "\n")
    traces.snapshot_path(trace_path).write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage_key": "produce-lesson",
        "saved": 2001.0,
        "turns": ["vi"] * 8,
    }, ensure_ascii=False))
    traces.state_snapshot_path(trace_path).write_text(json.dumps({
        "version": 1,
        "t": 2006.0,
        "turn": 4,
        "turns_left": 5,
        "last_row_t": row_t,
        "state": m_single.s.to_snapshot(),
    }, ensure_ascii=False))
    (road_dir / "current.json").write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage": None,
        "stage_key": "produce-lesson",
        "trace": trace_name,
        "t": 2006.0,
    }, ensure_ascii=False))

    monkeypatch.setattr(
        road.search,
        "evaluate_choices",
        lambda s, a, **kw: [((("ひと呼吸", (0, 0, 0, 0)),), 940.0, 20, 4400.0)],
    )

    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 2012.0, size=(540, 960))
    scenes = iter([closed_hud])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(2000.0, 2009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=selected_icon_modal),
        _scene=fake_scene,
        tap=fake_tap,
        step=AsyncMock(),
    )
    battle_spec = {"kind": "lesson", "turn_type": "vi", "turns": 8}
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5)) is True
    assert taps == ["移動"]


def test_resume_lesson_precheck_selected_pile_picker_and_rejects_non_lesson_screens(tmp_path):
    from gk.agent import produce
    from test_produce import FakeProduceRun

    # Exact live W16c selected `ひと呼吸+` inside `手札へ移動`: card preview contains `集中+5` /
    # `好調4ターン` / `レッスン中1回`, which previously tripped Rust `event_choice` classification
    # and caused `produce_play(resume_lesson=...)` to abort with `cannot resume a lesson without a live lesson HUD`.
    selected_w16c = _live_move_to_hand_view(
        3010.0,
        confirm_state="primary",
        preview_card=None,
        preview_thumb=False,
        placeholder=False,
    )
    selected_w16c = View(
        [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
            El("icon", (0.2648, 0.0229, 0.1981, 0.0875), "ひと呼吸+"),
            El("button", (0.8778, 0.0833, 0.0741, 0.0385), "7", state="dim"),
            El("text", (0.6648, 0.026, 0.2963, 0.0312), "スルカード確認"),
            El("text", (0.3352, 0.1167, 0.2593, 0.0312), "好調4ターン"),
            El("text", (0.3889, 0.1469, 0.1315, 0.0292), "集中+5"),
            El("text", (0.2685, 0.1781, 0.2278, 0.025), "レッスン中1回"),
            El("tile", (0.05, 0.0854, 0.2, 0.1125), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
            *[e for e in selected_w16c.elements if e.kind == "tile" or e.text == "移動"],
        ],
        3010.0,
        size=(540, 960),
    )

    assert battle_targets.is_battle_pile_picker(selected_w16c) is True
    info = produce.inspect_produce_screen(selected_w16c)
    assert info.kind == "lesson_or_exam"
    assert info.cues == ("pile_picker",)
    assert produce._parse_battle_mode(selected_w16c, produce.ProduceState("test"))[0] is True

    # End-to-end `produce_play` pre-check on `selected_w16c`: must pass the live lesson HUD
    # gate and proceed to checkpoint validation (`expected the latest stopped lesson...`).
    r_ok = FakeProduceRun(
        [selected_w16c],
        args={
            "dry_run": "1",
            "idol": "葛城リーリヤ【Agitato】",
            "resume_lesson": "20261227-205945-初-legend-葛城リーリヤ_Agitato_",
            "max_steps": "1",
        },
        data_dir=tmp_path,
    )
    out_ok = asyncio.run(produce.produce_play(r_ok))
    assert out_ok == "stopped safely: expected the latest stopped lesson for this idol and plan"

    # Negative fail-closed cases: non-lesson screens must still be rejected by the pre-check.
    home_view = View([
        El("button", (0.70, 0.78, 0.26, 0.08), "プロデュース", state="primary"),
        El("text", (0.05, 0.90, 0.15, 0.04), "ホーム"),
        El("text", (0.22, 0.90, 0.15, 0.04), "お仕事"),
        El("text", (0.40, 0.90, 0.15, 0.04), "コンテスト"),
        El("text", (0.60, 0.90, 0.15, 0.04), "ショップ"),
        El("text", (0.80, 0.10, 0.15, 0.04), "ミッション"),
    ], 3020.0, size=(540, 960))
    weekly_map_view = View([
        El("text", (0.05, 0.03, 0.25, 0.04), "16週目"),
        El("button", (0.10, 0.45, 0.35, 0.10), "ビジュアルレッスン", state="primary"),
        El("button", (0.55, 0.45, 0.35, 0.10), "相談", state="secondary"),
        El("button", (0.10, 0.60, 0.35, 0.10), "活動支給", state="secondary"),
        El("button", (0.55, 0.60, 0.35, 0.10), "おでかけ", state="secondary"),
    ], 3021.0, size=(540, 960))
    event_choice_view = View([
        El("text", (0.15, 0.10, 0.70, 0.04), "選択肢"),
        El("button", (0.10, 0.48, 0.80, 0.09), "集中+5", state="secondary"),
        El("button", (0.10, 0.60, 0.80, 0.09), "好調4ターン", state="secondary"),
    ], 3022.0, size=(540, 960))
    exam_view = View([
        El("text", (0.05, 0.02, 0.30, 0.04), "最終試験"),
        El("text", (0.05, 0.07, 0.25, 0.04), "残りターン 12"),
        El("text", (0.60, 0.07, 0.30, 0.04), "1位まで 45000"),
        El("button", (0.84, 0.58, 0.12, 0.06), "SKIP", state="secondary"),
    ], 3023.0, size=(540, 960))

    for label, neg_view in [
        ("home", home_view),
        ("weekly_map", weekly_map_view),
        ("event_choice", event_choice_view),
        ("exam", exam_view),
    ]:
        assert battle_targets.is_battle_pile_picker(neg_view) is False, label
        r_neg = FakeProduceRun(
            [neg_view],
            args={
                "dry_run": "1",
                "idol": "葛城リーリヤ【Agitato】",
                "resume_lesson": "20261227-205945-初-legend-葛城リーリヤ_Agitato_",
                "max_steps": "1",
            },
            data_dir=tmp_path,
        )
        out_neg = asyncio.run(produce.produce_play(r_neg))
        assert out_neg == "stopped safely: cannot resume a lesson without a live lesson HUD", f"{label}: {out_neg}"


def test_pile_picker_icon_prefixed_title_and_background_hand_exclusion(tmp_path, monkeypatch):
    import json
    from gk.agent import produce
    from gk.exam import traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()

    # Exact Run #20 W4 Vi.レッスン T1 layout (`/tmp/run20_agitato_done_scene.json`):
    # top-left pill OCR'd as `'口 手札へ移動'`, top preview thumbnail `ひと呼吸`,
    # 10 smaller pile-grid tiles (`w≈0.166, h≈0.093`), and 3 larger background hand cards
    # (`タイミングの基本`, `ステップの基本`, `エキサイト`, `w≈0.269, h≈0.173`) behind the shorter grid.
    run20_view = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "口 手札へ移動", state="secondary"),
        El("button", (0.6648, 0.025, 0.3037, 0.0312), "スルカード確認", state="secondary"),
        El("icon", (0.2648, 0.0219, 0.1722, 0.0896), "ひと呼吸"),
        El("button", (0.8778, 0.0833, 0.0741, 0.0385), "7", state="dim"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
        El("text", (0.3889, 0.1208, 0.2019, 0.025), "好調3ターン"),
        El("text", (0.3907, 0.149, 0.1278, 0.026), "集中+4"),
        El("text", (0.2667, 0.176, 0.2296, 0.0271), "レッスン中1回"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.1111, 0.3115, 0.1648, 0.0927), "ステージングの基本", tile_class="card", ref={"kind": "card", "id": 2}),
        El("tile", (0.3148, 0.3115, 0.1667, 0.0938), "軽い足取り", tile_class="card", ref={"kind": "card", "id": 41}),
        El("tile", (0.5185, 0.3115, 0.1667, 0.0927), "トークタイム", tile_class="card", ref={"kind": "card", "id": 47}),
        El("tile", (0.7222, 0.3115, 0.1667, 0.0927), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
        El("tile", (0.1111, 0.426, 0.1667, 0.0927), "アドリブ", tile_class="card", ref={"kind": "card", "id": 120}),
        El("tile", (0.3148, 0.426, 0.1667, 0.0938), "視線の基本", tile_class="card", ref={"kind": "card", "id": 21}),
        El("tile", (0.5185, 0.425, 0.1667, 0.0938), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.7241, 0.426, 0.1648, 0.0938), "スリリング", tile_class="card", ref={"kind": "card", "id": 166}),
        El("tile", (0.113, 0.5406, 0.1648, 0.0927), "無自覚チャーム", tile_class="card", ref={"kind": "card", "id": 315}),
        El("tile", (0.3185, 0.5396, 0.163, 0.0938), "眠気", tile_class="card", ref={"kind": "card", "id": 40}),
        # 3 larger background hand cards visible behind the 10-card grid.
        El("tile", (0.0648, 0.6896, 0.2685, 0.1771), "タイミングの基本", tile_class="card", ref={"kind": "card", "id": 24}),
        El("tile", (0.3648, 0.6917, 0.2685, 0.1729), "ステップの基本", tile_class="card", ref={"kind": "card", "id": 3}),
        El("tile", (0.6667, 0.6906, 0.2685, 0.1729), "エキサイト", tile_class="card", ref={"kind": "card", "id": 50}),
        El("tile", (0.0389, 0.9115, 0.0907, 0.0531), "センブリソーダ", tile_class="drink", ref={"kind": "drink", "id": 13}),
    ], 4010.0, size=(540, 960))

    modal = battle_targets.pile_picker_modal(run20_view)
    assert modal is not None
    confirm, tiles = modal
    assert (confirm.text, confirm.state) == ("移動", "primary")
    assert len(tiles) == 10
    assert [t.text for t in tiles] == [
        "ステージングの基本", "軽い足取り", "トークタイム", "シュプレヒコール",
        "アドリブ", "視線の基本", "ひと呼吸", "スリリング",
        "無自覚チャーム", "眠気",
    ]
    assert battle_targets.pile_picker_op(run20_view) == "hand_pick"
    assert battle_targets.pile_picker_selection_matches(run20_view, "ひと呼吸") is confirm
    info = produce.inspect_produce_screen(run20_view)
    assert info.kind == "lesson_or_exam" and info.cues == ("pile_picker",)

    # 1-card pile grid + 3 larger background hand cards (no preview thumbnail): must keep the sole grid tile.
    one_tile_view = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "□ 保留へ移動", state="secondary"),
        El("tile", (0.1111, 0.3115, 0.1667, 0.0938), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.0648, 0.6896, 0.2685, 0.1771), "タイミングの基本", tile_class="card", ref={"kind": "card", "id": 24}),
        El("tile", (0.3648, 0.6917, 0.2685, 0.1729), "ステップの基本", tile_class="card", ref={"kind": "card", "id": 3}),
        El("tile", (0.6667, 0.6906, 0.2685, 0.1729), "エキサイト", tile_class="card", ref={"kind": "card", "id": 50}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="dim"),
    ], 4011.0, size=(540, 960))
    one_modal = battle_targets.pile_picker_modal(one_tile_view)
    assert one_modal is not None and [t.text for t in one_modal[1]] == ["ひと呼吸"]
    assert battle_targets.pile_picker_op(one_tile_view) == "hold_pick"

    # End-to-end `_maybe_recover_open_pile_picker` on Run #20 layout: the 3 background hand cards
    # live in `s.hand` (not `s.deck`/`s.discard`), so excluding them lets subset verification pass.
    m = road.Mirror(
        [
            "エキサイト", "ステップの基本", "タイミングの基本",
            "シュプレヒコール+", "アドリブ", "軽い足取り", "トークタイム", "ステージングの基本",
            "無自覚チャーム+", "スリリング+", "ひと呼吸", "視線の基本", "眠気",
        ],
        [1.0] * 8,
        37,
        lib,
        drinks=["センブリソーダ", "初星黒酢"],
        is_lesson=True,
        clear_score=90,
        perfect_score=140,
    )
    m.sync_hand(["エキサイト", "ステップの基本", "タイミングの基本"])

    trace_name = "test-run20-produce-lesson-4000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    trace_path.write_text("")
    traces.snapshot_path(trace_path).write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage_key": "produce-lesson",
        "saved": 4001.0,
        "turns": ["vi"] * 8,
    }, ensure_ascii=False))
    traces.state_snapshot_path(trace_path).write_text(json.dumps({
        "version": 1,
        "t": 4002.0,
        "turn": 1,
        "turns_left": 8,
        "last_row_t": None,
        "state": m.s.to_snapshot(),
    }, ensure_ascii=False))
    (road_dir / "current.json").write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage": None,
        "stage_key": "produce-lesson",
        "trace": trace_name,
        "t": 4002.0,
    }, ensure_ascii=False))

    monkeypatch.setattr(
        road.search,
        "evaluate_choices",
        lambda s, a, **kw: [((("ひと呼吸", (0, 0, 0, 0)),), 140.0, 20, 140.0)],
    )
    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 4012.0, size=(540, 960))
    scenes = iter([closed_hud])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        lesson_trace_windows=[(4000.0, 4009.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=run20_view),
        _scene=fake_scene,
        tap=fake_tap,
        step=AsyncMock(),
    )
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, {"kind": "lesson", "turn_type": "vi", "turns": 8}, lib, budget=0.5)) is True
    assert taps == ["移動"]


@pytest.mark.parametrize("bad_el", [
    El("text", (0.05, 0.02, 0.85, 0.04), "山札か捨札にあるスキルカードを選択し、手札に移動"),
    El("button", (0.0, 0.02, 0.39, 0.04), "口口 手札へ移動", state="secondary"),
    El("button", (0.0, 0.02, 0.39, 0.04), "A手札へ移動", state="secondary"),
    El("button", (0.0, 0.02, 0.39, 0.04), "再手札へ移動", state="secondary"),
    El("button", (0.0, 0.02, 0.39, 0.04), "手札へ移動する", state="secondary"),
    El("button", (0.0, 0.16, 0.39, 0.04), "口 手札へ移動", state="secondary"),
    El("icon", (0.0, 0.02, 0.39, 0.04), "口 手札へ移動"),
])
def test_pile_picker_title_rejects_non_header_or_invalid_prefix(bad_el):
    assert battle_targets._is_pile_picker_title(bad_el) is False
    v = View([
        bad_el,
        El("tile", (0.1111, 0.3115, 0.1667, 0.0938), "ひと呼吸", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 4020.0, size=(540, 960))
    assert battle_targets.pile_picker_op(v) is None
    assert battle_targets.is_battle_pile_picker(v) is False


def test_turn1_pile_picker_recovery_without_jsonl_or_config_and_fail_closed(tmp_path, monkeypatch):
    """Turn 1 pause before the first action completes has `current.json` + `<trace>.state.json`
    (no `.jsonl` yet, and on pre-60N runs no `.config.json` either)."""
    import json
    from gk.exam import sim, traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()
    idol = "葛城リーリヤ【Agitato】"
    battle_spec = {"kind": "lesson", "turn_type": "vi", "turns": 8, "clear_score": 60, "perfect_score": 210}
    deck = [
        "エキサイト", "ステップの基本", "タイミングの基本",
        "シュプレヒコール+", "アドリブ", "軽い足取り", "トークタイム", "ステージングの基本",
        "無自覚チャーム+", "スリリング+", "ひと呼吸", "視線の基本", "眠気",
    ]
    m = road.Mirror(
        deck,
        [1.0] * 8,
        45,
        lib,
        drinks=["センブリソーダ", "初星黒酢"],
        is_lesson=True,
        clear_score=60,
        perfect_score=210,
    )
    m.s.turn_types = ["vi"] * 8
    m.sync_hand(["エキサイト", "ステップの基本", "タイミングの基本"])

    run20_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "口 手札へ移動", state="secondary"),
        El("icon", (0.2648, 0.0219, 0.1722, 0.0896), "ひと呼吸"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "ひと呼吸", tile_class="card", ref={"kind": "card", "id": 74}),
        El("tile", (0.1111, 0.3115, 0.1667, 0.0927), "ステージングの基本", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3148, 0.3115, 0.1667, 0.0938), "軽い足取り", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.5185, 0.3115, 0.1667, 0.0927), "トークタイム", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.7222, 0.3115, 0.1667, 0.0927), "シュプレヒコール", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.1111, 0.426, 0.1667, 0.0927), "アドリブ", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3148, 0.426, 0.1667, 0.0927), "視線の基本", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.5185, 0.425, 0.1667, 0.0927), "ひと呼吸", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.7241, 0.426, 0.1648, 0.0938), "スリリング", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.113, 0.5406, 0.1648, 0.0927), "無自覚チャーム", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3148, 0.5396, 0.1667, 0.0938), "眠気", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.0648, 0.6896, 0.2685, 0.176), "タイミングの基本", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3648, 0.6906, 0.2685, 0.1729), "ステップの基本", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.6667, 0.6906, 0.2685, 0.1729), "エキサイト", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 5010.0, size=(540, 960))

    monkeypatch.setattr(
        road.search,
        "evaluate_choices",
        lambda s, a, **kw: [((("ひと呼吸", (0, 0, 0, 0)),), 210.0, 20, 210.0)],
    )

    trace_name = "test-t1-produce-lesson-5000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    snap_path = traces.snapshot_path(trace_path)
    state_snap_path = traces.state_snapshot_path(trace_path)
    windows = [(5000.0, 5009.0)]

    def write_t1_state(*, cur_t=5002.0, snap_t=5002.5, turn=1, last_row_t=None, state_override=None):
        st_dict = m.s.to_snapshot()
        if state_override:
            st_dict.update(state_override)
        (road_dir / "current.json").write_text(json.dumps({
            "idol": idol, "stage": None, "stage_key": "produce-lesson", "trace": trace_name, "t": cur_t,
        }, ensure_ascii=False))
        state_snap_path.write_text(json.dumps({
            "version": 1, "t": snap_t, "turn": turn, "turns_left": 8, "last_row_t": last_row_t, "state": st_dict,
        }, ensure_ascii=False))
        for p in (trace_path, snap_path):
            if p.exists():
                p.unlink()

    # 1. Exact Run #20 T1 layout: only `current.json` + `.state.json` (no `.jsonl`, no `.config.json`).
    write_t1_state()
    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 5012.0, size=(540, 960))
    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": idol},
        lesson_trace_windows=windows,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=run20_modal),
        _scene=AsyncMock(return_value=closed_hud),
        tap=fake_tap,
        step=AsyncMock(),
    )
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5)) is True
    assert taps == ["移動"]
    updated = json.loads(state_snap_path.read_text())
    restored = sim.State.from_snapshot(updated["state"], lib=lib)
    assert [restored.cards[i].name for i in restored.hand] == ["エキサイト", "ステップの基本", "タイミングの基本", "ひと呼吸"]
    assert [d.name if d else None for d in restored.drinks] == ["センブリソーダ", None]
    assert restored.tbuff.get("double_cost") == 1 and restored.next_cost == (0, 2)
    assert updated["last_row_t"] is None
    # `lesson_trace_fits` accepts the post-recovery Turn-1 snapshot on now=1, rejects now=2 or wrong target.
    assert road.lesson_trace_fits(trace_path, 1, 8, battle_spec) is True
    assert road.lesson_trace_fits(trace_path, 2, 8, battle_spec) is False
    assert road.lesson_trace_fits(trace_path, 1, 8, {**battle_spec, "perfect_score": 250}) is False

    # 2. Forward-fix layout: `_save_trace_config` persists `.config.json` at battle start alongside `.state.json`
    #    before any `.jsonl` row exists.
    write_t1_state()
    r_cfg = SimpleNamespace(road_saved={
        "idol": idol, "stage_key": "produce-lesson", "saved": 5002.0, "turns": ["vi"] * 8,
    })
    road._save_trace_config(r_cfg, trace_path)
    assert snap_path.is_file() and not trace_path.exists()
    taps.clear()
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5)) is True
    assert taps == ["移動"]

    # 3. Fail-closed negative checks (zero taps in all cases).
    def make_fail_run(view=run20_modal):
        return SimpleNamespace(
            args={"idol": idol},
            lesson_trace_windows=windows,
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=view),
            tap=AsyncMock(),
            step=AsyncMock(),
        )

    # 3a. Missing `.state.json` -> fail closed.
    write_t1_state()
    state_snap_path.unlink()
    r_fail = make_fail_run()
    with pytest.raises(Failed, match="missing lesson trace or state snapshot"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5))
    r_fail.tap.assert_not_awaited()

    # 3b. Trace has completed actions (`rows` non-empty) but `.config.json` is missing -> fail closed.
    write_t1_state(turn=2, last_row_t=5005.0)
    trace_path.write_text(json.dumps({"t": 5005.0, "turn": 1, "turns_left": 8, "hud": {}, "play": "エキサイト"}) + "\n")
    r_fail = make_fail_run()
    with pytest.raises(Failed, match="missing lesson trace or state snapshot"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5))
    r_fail.tap.assert_not_awaited()

    # 3c. No `.jsonl`/`.config.json` but snapshot claims turn != 1 or non-null last_row_t -> fail closed.
    for bad_kw in ({"turn": 2}, {"last_row_t": 5003.0}):
        write_t1_state(**bad_kw)
        r_fail = make_fail_run()
        with pytest.raises(Failed, match="state snapshot out of sync with trace"):
            asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5))
        r_fail.tap.assert_not_awaited()

    # 3d. No `.jsonl`/`.config.json` with timestamp outside `windows` or wrong `turn_types` -> fail closed.
    for bad_kw in (
        {"cur_t": 4990.0},
        {"snap_t": 5020.0},
        {"state_override": {"turn_types": ["vo"] * 8}},
        {"state_override": {"is_lesson": False}},
    ):
        write_t1_state(**bad_kw)
        r_fail = make_fail_run()
        with pytest.raises(Failed, match="does not match resumed run window"):
            asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5))
        r_fail.tap.assert_not_awaited()

    # 3e. Visible tile not in Turn-1 snapshot pile -> fail closed.
    write_t1_state()
    bad_tile_modal = View(
        run20_modal.elements + [El("tile", (0.5185, 0.5396, 0.1667, 0.0938), "飛躍+", tile_class="card", ref={"kind": "card"})],
        5010.0,
        size=(540, 960),
    )
    r_fail = make_fail_run(view=bad_tile_modal)
    with pytest.raises(Failed, match="not in snapshot pile"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5))
    r_fail.tap.assert_not_awaited()


@pytest.mark.parametrize("drink_name,expected_what,objective,max_rollouts", [
    ("初星黒酢", "tutor", "mean", road.EXAM_ROLLOUTS),
    ("ほっと緑茶", "hold", "lesson", road.SEMIFAST_ROLLOUTS),
])
def test_pile_drink_start_and_decide_choice_evaluate_and_override_stale_root_forced(
    drink_name, expected_what, objective, max_rollouts, monkeypatch, caplog,
):
    """Wave 61B: pile drinks with choice points must run `evaluate_choices()` and override stale root `forced`."""
    m = road.Mirror(
        ["表情の基本", "祝福", "ラブリーウインク", "ポーズの基本"],
        [10.] * 6,
        30,
        road.load_cards(),
        drinks=["初星水", drink_name],
        is_lesson=(objective == "lesson"),
    )
    m.s.turn = 2
    m.sync_hand(["表情の基本"])
    a = sim.drink_action(1)
    stale_key = sim.option_key(m.s, 3)   # ポーズの基本
    best_key = sim.option_key(m.s, 1)    # 祝福
    second_key = sim.option_key(m.s, 2)  # ラブリーウインク
    assert stale_key != best_key

    calls: list[dict] = []

    def fake_evaluate_choices(s, action, budget=1.0, **kw):
        calls.append({"action": action, "budget": budget, **kw})
        return [
            ((best_key,), 5200.0, 200, 5200.0),
            ((second_key,), 4800.0, 150, 4800.0),
            ((stale_key,), 4100.0, 40, 4100.0),
        ]

    monkeypatch.setattr(search, "evaluate_choices", fake_evaluate_choices)
    stats = search.Stats({a: (4100.0, 8)})
    stats.choices[a] = (stale_key,)
    steps: list[str] = []

    async def step(msg, kind="info"):
        steps.append(msg)

    r = SimpleNamespace(step=step)

    async def run_flow():
        # 1. Background `start_choice()` -> `decide_choice(..., job=job)` path.
        job = road.start_choice(m, a, 2.0, None, objective, max_rollouts=max_rollouts)
        assert job is not None
        got1 = await road.decide_choice(
            r, m, a, stats, 2.0, None, objective, job, max_rollouts=max_rollouts,
        )
        # 2. Direct `decide_choice(..., job=None)` path.
        got2 = await road.decide_choice(
            r, m, a, stats, 1.5, None, objective, None, max_rollouts=max_rollouts,
        )
        return got1, got2

    with caplog.at_level("INFO", logger="gk.road"):
        got1, got2 = asyncio.run(run_flow())

    assert got1 == (best_key,)
    assert got2 == (best_key,)
    assert r.road_choice_rows == [(best_key,), (second_key,), (stale_key,)]
    assert len(calls) == 2
    assert calls[0] == {"action": a, "budget": 2.0, "target": None, "objective": objective, "max_rollouts": max_rollouts}
    assert calls[1] == {"action": a, "budget": 1.5, "target": None, "objective": objective, "max_rollouts": max_rollouts}
    assert steps[0].startswith(f"{expected_what}: 祝福 (")
    info_msgs = [rec.getMessage() for rec in caplog.records if rec.levelname == "INFO"]
    assert any(
        f"drink:{drink_name} {expected_what} top-3:" in msg
        and "#1 祝福=5200 (n=200)" in msg
        and "#2 ラブリーウインク=4800 (n=150)" in msg
        and "#3 ポーズの基本=4100 (n=40)" in msg
        for msg in info_msgs
    ), info_msgs


def test_non_pile_drink_empty_choices_and_rest_short_circuit_without_evaluate_choices(monkeypatch):
    """Wave 61B: non-pile drinks, pile drinks with no choice points, and REST skip `evaluate_choices()`."""
    called = False

    def boom(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("evaluate_choices should not be called")

    monkeypatch.setattr(search, "evaluate_choices", boom)
    m = road.Mirror(
        ["表情の基本", "祝福", "ラブリーウインク", "ポーズの基本", "目線の基本", "ひと呼吸"],
        [10.] * 6,
        30,
        road.load_cards(),
        drinks=["初星水", "初星黒酢"],
    )
    m.s.turn = 2
    # Fill hand to HAND_MAX (5) so `初星黒酢` (`hand_pick`) has no legal choice points.
    m.sync_hand(["表情の基本", "祝福", "ラブリーウインク", "ポーズの基本", "目線の基本"])
    assert len(m.s.hand) == 5

    non_pile_a = sim.drink_action(0)
    full_hand_pile_a = sim.drink_action(1)
    assert not sim.choice_points(m.s, non_pile_a)
    assert not sim.choice_points(m.s, full_hand_pile_a)

    r = SimpleNamespace(step=AsyncMock())

    async def check(action):
        assert road.start_choice(m, action, 2.0, None, "mean", max_rollouts=road.EXAM_ROLLOUTS) is None
        stats = search.Stats({action: (1000.0, 10)})
        got = await road.decide_choice(r, m, action, stats, 2.0, None, "mean", None, max_rollouts=road.EXAM_ROLLOUTS)
        assert got == ()
        assert r.road_choice_rows == []

    for act in (sim.REST, non_pile_a, full_hand_pile_a):
        asyncio.run(check(act))

    assert called is False
    r.step.assert_not_awaited()


def test_play_ranked_drink_honors_explicit_evaluated_forced_over_root_stats(monkeypatch):
    """Wave 61B: `play_ranked_drink(..., forced=...)` passes evaluated choice to `use_drink()`."""
    import numpy as np

    monkeypatch.setattr(road, "nap", AsyncMock())
    m = road.Mirror(
        ["表情の基本", "祝福", "ラブリーウインク", "ポーズの基本"],
        [10.] * 6,
        30,
        road.load_cards(),
        drinks=["初星水", "初星黒酢"],
    )
    m.s.turn = 2
    m.sync_hand(["表情の基本"])
    a = sim.drink_action(1)
    stale_target = sim.option_key(m.s, 3)  # ポーズの基本
    best_target = sim.option_key(m.s, 1)   # 祝福
    stats = search.Stats({a: (4100.0, 8)})
    stats.choices[a] = (stale_target,)

    frame = np.zeros((960, 540, 3), np.uint8)
    hud_before = dict(
        turns_left=8, hand=[("表情の基本", 120.)], hp=30, score=0, genki=0,
        type="vi", mult=10., select=False, skip=True, frame=frame,
    )
    now = time.time() + 10.0
    toolbar_view = View([], now, size=(540, 960))
    use_drink_mock = AsyncMock(return_value=True)
    reconcile_mock = AsyncMock()
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud_before))
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw: (
        [] if isinstance(source, View) else [(0, "初星水", (80, 900)), (1, "初星黒酢", (160, 900))]
    ))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    monkeypatch.setattr(road, "use_drink", use_drink_mock)
    monkeypatch.setattr(road, "reconcile_drink", reconcile_mock)

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=CONFIG),
        _scene=AsyncMock(return_value=toolbar_view),
    )
    ok = asyncio.run(road.play_ranked_drink(r, m, a, stats, hud_before, [], None, forced=(best_target,)))
    assert ok is True
    assert use_drink_mock.await_args.kwargs["pile_target"] == best_target
    assert [m.s.cards[i].name for i in m.s.hand] == ["表情の基本", "祝福"]


@pytest.mark.parametrize("header_text,expected_op", [
    ("个 手札へ移動", "hand_pick"),
    ("口 手札へ移動", "hand_pick"),
    ("↑ 手札へ移動", "hand_pick"),
    ("← 保留へ移動", "hold_pick"),
    ("个 山札の上へ移動", "top_pick"),
])
def test_pile_picker_title_accepts_single_char_space_separated_icon_prefix(header_text, expected_op):
    """Wave 61M: single-char whitespace-separated icon prefixes (e.g. `个 手札へ移動`) resolve cleanly."""
    v = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), header_text, state="secondary"),
        El("tile", (0.1111, 0.3115, 0.1667, 0.0938), "軌道修正", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 6000.0, size=(540, 960))
    assert battle_targets.pile_picker_op(v) == expected_op
    assert battle_targets.is_battle_pile_picker(v) is True
    modal = battle_targets.pile_picker_modal(v)
    assert modal is not None and modal[0].text == "移動" and len(modal[1]) == 1


@pytest.mark.parametrize("bad_text", [
    "口口 手札へ移動",
    "个 手札へ移動する",
    "个 別の 手札へ移動",
    "A手札へ移動",
    "个手札へ移動",
])
def test_pile_picker_title_rejects_invalid_space_prefix_or_suffix(bad_text):
    """Wave 61M: multi-char prefixes, extra tokens, trailing suffixes, and unspaced non-icon prefixes fail closed."""
    el = El("button", (0.0, 0.0219, 0.3944, 0.0437), bad_text, state="secondary")
    assert battle_targets._pile_picker_title_op(el) is None
    assert battle_targets._is_pile_picker_title(el) is False


def test_exam_turn1_pile_picker_recovery_and_fail_closed(tmp_path, monkeypatch):
    """Wave 61M: Turn-1 `resume_exam` recovers open pile-picker modal (including zukan effect-line tile `パラメータ+13`),
    updates `.state.json`, passes `exam_trace_fits`/`resume_from_trace`, and fails closed on every mismatch."""
    import json
    from gk.agent import produce
    from gk.exam import sim, traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()
    idol = "葛城リーリヤ【Agitato】"
    battle_spec = {"kind": "final", "week": 18, "turns": 12, "battle_config_id": "cfg-final", "audition_difficulty_id": "diff-1"}
    deck = [
        "魅惑のパフォーマンス+", "祝福+", "完全無欠",
        "成就", "コール＆レスポンス", "至高のエンタメ+", "軌道修正+", "飛躍", "ひと呼吸+", "眠気",
    ]
    m = road.Mirror(
        deck,
        [19.85, 15.65, 19.85, 12.23, 19.85, 19.85, 12.23, 15.65, 15.65, 12.23, 15.65, 19.85],
        45,
        lib,
        drinks=["初星黒酢", "アイスコーヒ一", "ブーストエキス"],
        is_lesson=False,
    )
    m.s.turn_types = ["vi", "da", "vi", "vo", "vi", "vi", "vo", "da", "da", "vo", "da", "vi"]
    m.sync_hand(["魅惑のパフォーマンス+", "祝福+", "完全無欠"])

    exam_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "个 手札へ移動", state="secondary"),
        El("text", (0.263, 0.0823, 0.2, 0.0281), "軌道修正+"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "軌道修正", tile_class="card", ref={"kind": "card", "id": 48}),
        El("tile", (0.1111, 0.3104, 0.1667, 0.0938), "成就", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3148, 0.3104, 0.1667, 0.0938), "軌道修正", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.5204, 0.3104, 0.1648, 0.0927), "コール&レスポンス", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.7241, 0.3104, 0.1667, 0.0938), "パラメータ+13", tile_class="card", ref={"kind": "card", "id": 122}),
        El("tile", (0.1111, 0.426, 0.1667, 0.0927), "至高のエンタメ", tile_class="card", ref={"kind": "card"}),
        El("tile", (0.3148, 0.426, 0.1667, 0.0927), "ひと呼吸", tile_class="card", ref={"kind": "card"}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 6010.0, size=(540, 960))

    seen_objectives: list[str] = []

    def fake_eval(s, a, **kw):
        seen_objectives.append(kw.get("objective"))
        return [((("軌道修正+", (0, 0, 0, 0)),), 350000.0, 20, 350000.0)]

    monkeypatch.setattr(road.search, "evaluate_choices", fake_eval)

    trace_name = "test-t1-produce-final-6000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    snap_path = traces.snapshot_path(trace_path)
    state_snap_path = traces.state_snapshot_path(trace_path)
    windows = [(6000.0, 6009.0)]

    def write_exam_t1(
        *,
        stage_key="produce-final",
        cur_t=6002.0,
        snap_t=6002.5,
        cfg_saved=6002.0,
        with_cfg=True,
        turn=1,
        last_row_t=None,
        state_override=None,
        cfg_override=None,
    ):
        st_dict = m.s.to_snapshot()
        if state_override:
            st_dict.update(state_override)
        (road_dir / "current.json").write_text(json.dumps({
            "idol": idol, "stage": None, "stage_key": stage_key, "trace": trace_name, "t": cur_t,
        }, ensure_ascii=False))
        state_snap_path.write_text(json.dumps({
            "version": 1, "t": snap_t, "turn": turn, "turns_left": 12, "last_row_t": last_row_t, "state": st_dict,
        }, ensure_ascii=False))
        if trace_path.exists():
            trace_path.unlink()
        if with_cfg:
            cfg_dict = {
                "idol": idol,
                "stage": None,
                "stage_key": stage_key,
                "saved": cfg_saved,
                "turns": list(m.s.turn_types),
                "deck": list(deck),
                "is_lesson": False,
            }
            if cfg_override:
                cfg_dict.update(cfg_override)
            snap_path.write_text(json.dumps(cfg_dict, ensure_ascii=False))
        elif snap_path.exists():
            snap_path.unlink()

    # 1. Positive: already-selected `軌道修正+` taps `移動` directly with `objective="mean"` and updates `.state.json`.
    write_exam_t1()
    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 6012.0, size=(540, 960))
    taps: list[str] = []

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": idol},
        exam_trace_windows=windows,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=exam_modal),
        _scene=AsyncMock(return_value=closed_hud),
        tap=fake_tap,
        step=AsyncMock(),
    )
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5, is_lesson=False)) is True
    assert taps == ["移動"]
    assert seen_objectives == ["mean"]
    updated = json.loads(state_snap_path.read_text())
    restored = sim.State.from_snapshot(updated["state"], lib=lib)
    assert [restored.cards[i].name for i in restored.hand] == ["魅惑のパフォーマンス+", "祝福+", "完全無欠", "軌道修正+"]
    assert [d.name if d else None for d in restored.drinks] == [None, "アイスコーヒー", "ブーストエキス"]
    assert restored.tbuff.get("double_cost") == 1 and restored.next_cost == (0, 2)

    # `exam_trace_fits` + `resume_from_trace` accept Turn-1 post-recovery exam snapshot, reject turn=2 or midterm.
    assert road.exam_trace_fits(trace_path, 1, 12, battle_spec) is True
    assert road.exam_trace_fits(trace_path, 2, 12, battle_spec) is False
    assert road.exam_trace_fits(trace_path, 1, 12, {**battle_spec, "kind": "midterm"}) is False
    cfg_loaded = json.loads(snap_path.read_text())
    m_res = road.Mirror(deck, [1.0] * 12, 45, lib, drinks=["アイスコーヒ一", "ブーストエキス"])
    r_res = SimpleNamespace(
        road_trace=trace_name,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        step=AsyncMock(),
    )
    asyncio.run(road.resume_from_trace(
        r_res, m_res, cfg_loaded, 1, {"turns_left": 12, "score": 0, "held_drinks": ["アイスコーヒ一", "ブーストエキス"]},
    ))
    assert [m_res.s.cards[i].name for i in m_res.s.hand] == ["魅惑のパフォーマンス+", "祝福+", "完全無欠", "軌道修正+"]
    assert m_res.s.tbuff.get("double_cost") == 1

    # 2. `produce_play(dry_run=True, resume_exam=...)` pre-check accepts open exam pile-picker with zero taps.
    write_exam_t1()
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    run_id = "20261228-141212-初-legend-葛城リーリヤ_Agitato_"
    run_record = {
        "run_id": run_id,
        "campaign_origin": run_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": idol,
        "plan": "センス",
        "dry_run": False,
        "status": "failed",
        "started_at": 6000.0,
        "updated_at": 6009.0,
        "week": 17,
        "total_weeks": 18,
        "midterm_week": 10,
        "stamina": 45,
        "max_stamina": 45,
        "p_points": 73,
        "stats": {"vo": 1200, "da": 1400, "vi": 1800},
        "deck": list(deck),
        "items": [],
        "drinks": ["初星黒酢", "アイスコーヒ一", "ブーストエキス"],
        "last_battle_spec": dict(battle_spec),
        "history": [{
            "ts": 6001.0,
            "step": 1,
            "screen": "lesson_or_exam",
            "week": 18,
            "recommendation": {"action": "handoff_battle", "reason": "delegate"},
            "planned_tap": None,
        }],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(run_record, ensure_ascii=False))
    dry_modal = View(exam_modal.elements, 1999999999.0, size=(540, 960))
    r_dry = SimpleNamespace(
        args={"idol": idol, "resume_exam": run_id, "dry_run": True, "think": 0.5},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=dry_modal),
        scene=AsyncMock(return_value=dry_modal),
        step=AsyncMock(),
        tap=AsyncMock(),
    )
    res_dry = asyncio.run(produce.produce_play(r_dry))
    assert res_dry == "dry_run: matching interrupted exam checkpoint, schedule not opened"
    r_dry.tap.assert_not_awaited()

    # 3. Fail-closed negative checks (zero taps in all cases).
    def make_fail_run(view=exam_modal):
        return SimpleNamespace(
            args={"idol": idol},
            exam_trace_windows=windows,
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=view),
            tap=AsyncMock(),
            step=AsyncMock(),
        )

    # 3a. Wrong stage_key (lesson trace on exam resume) -> fail closed.
    write_exam_t1(stage_key="produce-lesson")
    r_fail = make_fail_run()
    with pytest.raises(Failed, match="no matching produce-final trace"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5, is_lesson=False))
    r_fail.tap.assert_not_awaited()

    # 3b. `is_lesson=True` state or config on exam resume -> fail closed.
    for kw in ({"state_override": {"is_lesson": True}}, {"cfg_override": {"is_lesson": True}}):
        write_exam_t1(**kw)
        r_fail = make_fail_run()
        with pytest.raises(Failed, match="does not match resumed run window"):
            asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5, is_lesson=False))
        r_fail.tap.assert_not_awaited()

    # 3c. Real foreign card tile not in snapshot pile -> fail closed.
    write_exam_t1()
    bad_tile_modal = View(
        exam_modal.elements + [El("tile", (0.5204, 0.426, 0.1648, 0.0927), "エキサイト+", tile_class="card", ref={"kind": "card"})],
        6010.0,
        size=(540, 960),
    )
    r_fail = make_fail_run(view=bad_tile_modal)
    with pytest.raises(Failed, match="not in snapshot pile"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5, is_lesson=False))
    r_fail.tap.assert_not_awaited()

    # 3d. Modal containing ONLY effect-line tiles (`verified_tiles == 0`) -> fail closed.
    only_effect_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "个 手札へ移動", state="secondary"),
        El("tile", (0.7241, 0.3104, 0.1667, 0.0938), "パラメータ+13", tile_class="card", ref={"kind": "card", "id": 122}),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "移動", state="primary"),
    ], 6010.0, size=(540, 960))
    r_fail = make_fail_run(view=only_effect_modal)
    with pytest.raises(Failed, match="no verifiable card tiles"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_fail, battle_spec, lib, budget=0.5, is_lesson=False))
    r_fail.tap.assert_not_awaited()

    # 3e. `produce_play(dry_run=True, resume_exam=...)` fails closed on non-exam screen or out-of-window trace.
    write_exam_t1(cfg_saved=5900.0)
    r_dry_bad = SimpleNamespace(
        args={"idol": idol, "resume_exam": run_id, "dry_run": True, "think": 0.5},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=dry_modal),
        scene=AsyncMock(return_value=dry_modal),
        step=AsyncMock(),
        tap=AsyncMock(),
    )
    res_bad = asyncio.run(produce.produce_play(r_dry_bad))
    assert res_bad.startswith("stopped safely: exam verification failed")
    r_dry_bad.tap.assert_not_awaited()


def _run21_pile_grid_view(
    ts: float,
    tile_names: list[str],
    *,
    confirm_state: str = "dim",
    preview_card: str | None = None,
) -> View:
    """Build a 4-column `手札へ移動` pile-picker view modeled on Live Run #21 W18 Final Attempt 2."""
    xs = (0.113, 0.3167, 0.5204, 0.7241)
    ys = (0.3021, 0.4167, 0.5312, 0.6458, 0.7615)
    els: list[El] = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.6611, 0.025, 0.3074, 0.0344), "スキルカード確認"),
    ]
    if preview_card is None:
        els.append(El("text", (0.2296, 0.174, 0.5407, 0.026), "スキルカードが選択されていません"))
    else:
        els.append(El("tile", (0.05, 0.0854, 0.2, 0.1125), preview_card.removesuffix("+"), tile_class="card", ref={"kind": "card"}))
        els.append(El("text", (0.2648, 0.0823, 0.2, 0.0281), preview_card))
    for idx, name in enumerate(tile_names):
        col = idx % 4
        row = idx // 4
        els.append(El("tile", (xs[col], ys[row], 0.1648, 0.0938), name, tile_class="card", ref={"kind": "card"}))
    els.append(El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state=confirm_state))
    return View(els, ts, size=(540, 960))


def test_pile_picker_base_match_and_drag_scroll_down_on_19_tile_grid(monkeypatch):
    """Wave 61P: `pile_picker_candidates` honors `allow_base_match`, and `_pick_pile_drink_card`
    scrolls down a 19-tile grid using tile-derived drag geometry when `wheel` is absent."""
    monkeypatch.setattr(road, "nap", AsyncMock())

    bottom_19 = [
        "祝福", "魅惑のパフォーマンス", "成就", "至高のエンタメ",
        "仕切り直し", "ひと呼吸", "スポットライト", "始まりの合図",
        "存在感", "願いのカ+", "大声援", "発勝負",
        "大胆不敵", "無自覚チャーム", "国民的アイドル", "鳴り止まない拍手",
        "天真爛漫", "魅惑の視線", "眠気",
    ]
    top_20 = [
        "シュプレヒコール+", "飛躍+", "祝福", "エキサイト+",
        *bottom_19[:16],
    ]

    v_top = _run21_pile_grid_view(10.0, top_20)
    # Strict `+` parity by default; `allow_base_match=True` accepts `飛躍+` for target `飛躍`.
    assert battle_targets.pile_picker_candidates(v_top, "飛躍", allow_base_match=False) == []
    hits = battle_targets.pile_picker_candidates(v_top, "飛躍", allow_base_match=True)
    assert len(hits) == 1 and hits[0][0].text == "飛躍+" and hits[0][1] is False

    # Tile-derived drag geometry stays strictly inside the detected grid bounds.
    v_page0 = _run21_pile_grid_view(20.0, bottom_19)
    down_span = battle_targets.pile_picker_scroll_drag(v_page0, down=True)
    up_span = battle_targets.pile_picker_scroll_drag(v_page0, down=False)
    assert down_span is not None and up_span is not None
    (sx, sy), (ex, ey) = down_span
    assert sx == ex and 0.11 < sx < 0.89
    assert 0.30 < ey < sy < 0.875
    assert up_span == ((ex, ey), (sx, sy))

    # Positive drag-scroll case: target `飛躍+` appears after 1 downward drag on a 19-tile grid.
    v_page1 = _run21_pile_grid_view(21.0, top_20)
    v_sel = _run21_pile_grid_view(22.0, top_20, confirm_state="primary", preview_card="飛躍+")
    v_closed = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 23.0, size=(540, 960))
    scenes = iter([v_page0, v_page1, v_sel, v_closed])

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    drags: list[tuple[tuple[float, float], tuple[float, float]]] = []
    taps: list[str] = []

    async def fake_drag(start, end, why, **kw):
        drags.append((start, end))

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(_scene=fake_scene, drag=fake_drag, tap=fake_tap)
    asyncio.run(road._pick_pile_drink_card(
        r,
        "初星黒酢",
        ("飛躍", (0, 0, 0, 0)),
        after_ts=19.0,
        allow_base_match=True,
    ))
    assert len(drags) == 1 and drags[0] == down_span
    assert taps == ["飛躍+", "移動"]


def test_resume_exam_pile_picker_scrolls_up_from_bottom_and_fail_closed(tmp_path, monkeypatch):
    """Wave 61P: `_maybe_recover_open_pile_picker` on Run #21's paused bottom-scrolled 19-tile modal
    hits bottom on downward scroll, reverses upward (`notches=-6`) to find off-screen `飛躍+`, verifies
    preview, and confirms `移動`; fails closed when target stays absent or modal disappears mid-scroll."""
    import json
    from gk.exam import sim, traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    lib = road.load_cards()
    idol = "葛城リーリヤ【Agitato】"
    battle_spec = {"kind": "final", "week": 18, "turns": 12, "battle_config_id": "cfg-final", "audition_difficulty_id": "diff-1"}
    deck = [
        "コール＆レスポンス", "軌道修正+", "完全無欠",
        "魅惑のパフォーマンス+", "成就", "至高のエンタメ+", "シュプレヒコール+", "飛躍",
        "祝福+", "祝福+", "エキサイト+", "無自覚チャーム+", "国民的アイドル+", "鳴り止まない拍手",
        "天真爛漫+", "魅惑の視線+", "スポットライト+", "始まりの合図+", "存在感+", "願いの力+",
        "大声援+", "一発勝負", "大胆不敵+", "ひと呼吸+", "仕切り直し", "眠気",
    ]
    m = road.Mirror(
        deck,
        [19.85, 19.85, 19.85, 12.23, 19.85, 15.65, 15.65, 15.65, 12.23, 12.23, 15.65, 19.85],
        45,
        lib,
        drinks=["初星黒酢", "アイスコーヒ一", "ブーストエキス"],
        is_lesson=False,
    )
    m.s.turn_types = ["vi", "vi", "vi", "vo", "vi", "da", "da", "da", "vo", "vo", "da", "vi"]
    m.sync_hand(["コール＆レスポンス", "軌道修正+", "完全無欠"])

    bottom_19 = [
        "祝福", "魅惑のパフォーマンス", "成就", "至高のエンタメ",
        "仕切り直し", "ひと呼吸", "スポットライト", "始まりの合図",
        "存在感", "願いのカ+", "大声援", "発勝負",
        "大胆不敵", "無自覚チャーム", "国民的アイドル", "鳴り止まない拍手",
        "天真爛漫", "魅惑の視線", "眠気",
    ]
    top_20 = [
        "シュプレヒコール+", "飛躍+", "祝福", "エキサイト+",
        *bottom_19[:16],
    ]

    trace_name = "test-run21-produce-final-7000.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    snap_path = traces.snapshot_path(trace_path)
    state_snap_path = traces.state_snapshot_path(trace_path)
    windows = [(7000.0, 7050.0)]

    def reset_state() -> None:
        (road_dir / "current.json").write_text(json.dumps({
            "idol": idol, "stage_key": "produce-final", "trace": trace_name, "t": 7010.0,
        }, ensure_ascii=False))
        snap_path.write_text(json.dumps({
            "idol": idol, "stage_key": "produce-final", "is_lesson": False,
            "saved": 7008.0, "turns": list(m.s.turn_types),
        }, ensure_ascii=False))
        state_snap_path.write_text(json.dumps({
            "version": 1, "t": 7010.5, "turn": 1, "turns_left": 12,
            "last_row_t": None, "state": m.s.to_snapshot(),
        }, ensure_ascii=False))

    monkeypatch.setattr(
        road.search,
        "evaluate_choices",
        lambda s, a, **kw: [((("飛躍", (0, 0, 0, 0)),), 4711.0, 100, 4711.0)],
    )

    # 1. Positive mid-modal resume: starts at bottom (19 tiles), down scroll hits bottom (unchanged),
    # up scroll reveals Row 0 (`飛躍+`), taps `飛躍+`, verifies preview, taps `移動`.
    reset_state()
    v_start = _run21_pile_grid_view(7020.0, bottom_19)
    v_still_bottom = _run21_pile_grid_view(7021.0, bottom_19)
    v_scrolled_top = _run21_pile_grid_view(7022.0, top_20)
    v_selected = _run21_pile_grid_view(7023.0, top_20, confirm_state="primary", preview_card="飛躍+")
    v_closed = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 7024.0, size=(540, 960))
    scenes = iter([v_still_bottom, v_scrolled_top, v_selected, v_closed])
    wheels: list[tuple[int, int, int]] = []
    taps: list[str] = []

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v), f"predicate failed for {what}"
        return v

    async def fake_wheel(x, y, notches):
        wheels.append((x, y, notches))

    async def fake_tap(el, *args):
        taps.append(el.text)

    r = SimpleNamespace(
        args={"idol": idol},
        exam_trace_windows=windows,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=v_start),
        _scene=fake_scene,
        wheel=fake_wheel,
        tap=fake_tap,
        step=AsyncMock(),
    )
    assert asyncio.run(road._maybe_recover_open_pile_picker(r, battle_spec, lib, budget=0.5, is_lesson=False)) is True
    assert [w[2] for w in wheels] == [6, -6]
    assert taps == ["飛躍+", "移動"]
    updated = sim.State.from_snapshot(json.loads(state_snap_path.read_text())["state"], lib=lib)
    assert updated.drinks[0] is None
    assert "飛躍" in [updated.cards[i].name for i in updated.hand]

    # 2. Negative fail-closed: target absent after hitting both bottom and top -> fails without tapping wrong card.
    reset_state()
    v_absent_start = _run21_pile_grid_view(7030.0, bottom_19)
    v_absent_bot = _run21_pile_grid_view(7031.0, bottom_19)
    v_absent_top = _run21_pile_grid_view(7032.0, bottom_19)
    scenes_absent = iter([v_absent_bot, v_absent_top])
    taps_absent: list[str] = []
    wheels_absent: list[int] = []

    async def fake_scene_absent(want, what, timeout):
        v = next(scenes_absent)
        assert want(v), f"predicate failed for {what}"
        return v

    async def fake_wheel_absent(x, y, notches):
        wheels_absent.append(notches)

    async def fake_tap_absent(el, *args):
        taps_absent.append(el.text)

    r_absent = SimpleNamespace(
        args={"idol": idol},
        exam_trace_windows=windows,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=v_absent_start),
        _scene=fake_scene_absent,
        wheel=fake_wheel_absent,
        tap=fake_tap_absent,
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="not found or unverified in pile picker"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_absent, battle_spec, lib, budget=0.5, is_lesson=False))
    assert wheels_absent == [6, -6]
    assert taps_absent == []

    # 3. Negative fail-closed: modal disappears mid-scroll -> fails closed immediately.
    reset_state()
    v_lost_start = _run21_pile_grid_view(7040.0, bottom_19)
    v_lost_after = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 7041.0, size=(540, 960))
    scenes_lost = iter([v_lost_after])

    async def fake_scene_lost(want, what, timeout):
        v = next(scenes_lost)
        assert want(v), f"predicate failed for {what}"
        return v

    r_lost = SimpleNamespace(
        args={"idol": idol},
        exam_trace_windows=windows,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=v_lost_start),
        _scene=fake_scene_lost,
        wheel=AsyncMock(),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="pile picker lost during scroll"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_lost, battle_spec, lib, budget=0.5, is_lesson=False))
    r_lost.tap.assert_not_awaited()


def test_wave62c_battle_drink_ocr_canonicalization(tmp_path, monkeypatch):
    """Wave 62C: OCR lookalikes like `アイスコーヒ一` (U+4E00) canonicalize to `アイスコーヒー` (U+30FC) everywhere."""
    import json
    import numpy as np
    from gk.agent import supply

    alias = "アイスコーヒ\u4e00"
    canon = "アイスコーヒ\u30fc"
    assert alias != canon

    # 1. Shared canonical_drink_name resolves OCR lookalikes and fails closed on gibberish / ambiguous prefixes.
    assert supply.canonical_drink_name(alias) == canon
    assert supply.canonical_drink_name("ホットコーヒ\u4e00") == "ホットコーヒ\u30fc"
    assert supply.canonical_drink_name("ルイボスティ\u4e00") == "ルイボスティ\u30fc"
    assert supply.canonical_drink_name("厳選初星ティ\u4e00") == "厳選初星ティ\u30fc"
    assert supply.canonical_drink_name("初星黑酢") == "初星黒酢"
    assert supply.canonical_drink_name("アイスコー", allow_fuzzy=False) is None
    assert supply.canonical_drink_name("アイスコー", allow_fuzzy=True) == canon
    assert supply.canonical_drink_name("初星スペシャル青", allow_fuzzy=True) is None
    assert supply.canonical_drink_name("ほげほげドリンク", allow_fuzzy=True) is None
    assert supply.canonical_drink_name("使", allow_fuzzy=True) is None
    assert supply.canonical_drink_name("", allow_fuzzy=True) is None

    # 2. _load_drink_templates canonicalizes zukan.json OCR aliases so frame reads never emit U+4E00.
    zroot = tmp_path / "zukan"
    (zroot / "icons" / "drink").mkdir(parents=True)
    cv2.imwrite(str(zroot / "icons" / "drink" / "coffee.png"), np.full((64, 64, 3), 128, np.uint8))
    (zroot / "zukan.json").write_text(json.dumps({
        "kinds": {"drink": [{"id": 3, "name": alias, "icon": "icons/drink/coffee.png"}]}
    }, ensure_ascii=False))
    templates = road._load_drink_templates(zroot)
    assert [name for name, _ in templates] == [canon]

    # 3. read_battle_drinks(View) canonicalizes alias tiles and drops unknown gibberish tiles (fail-closed).
    bar_view = View([
        El("tile", (0.06, 0.88, 0.12, 0.08), alias, tile_class="drink"),
        El("tile", (0.20, 0.88, 0.12, 0.08), "初星黑酢", tile_class="drink"),
        El("tile", (0.34, 0.88, 0.12, 0.08), "ほげほげドリンク", tile_class="drink"),
    ], 10.0, size=(540, 960))
    live = road.read_battle_drinks(bar_view)
    assert [name for _, name, _ in live] == [canon, "初星黒酢"]

    # 4. resolve_drinks & Mirror canonicalize alias strings and alias Drink objects; unknown leaves slot None.
    resolved = road.resolve_drinks([alias, sim.load_drinks()[alias], "ほげほげドリンク", None])
    assert [d.name if d is not None else None for d in resolved] == [canon, canon, None, None]
    m = mirror(alias, "ブーストエキス")
    assert m.remaining_drinks() == [canon, "ブーストエキス"]
    assert road.action_name(m.s, sim.drink_action(0)) == f"drink:{canon}"
    assert road.drink_screen_coord(m.s.drinks, 0, live_drinks=[(0, alias, (80, 900)), (1, "ブーストエキス", (160, 900))]) == (0, (80, 900))
    assert road._canonicalize_drink_list([alias, None, "ブーストエキス"]) == [canon, None, "ブーストエキス"]

    # 5. Drink confirmation modal matches U+4E00 lookalike and truncated `アイスコー` while failing closed on gibberish/wrong drink.
    alias_modal = _drink_detail_view(alias, 20.0)
    trunc_modal = _drink_detail_view("アイスコー", 20.0)
    gibberish_modal = _drink_detail_view("ほげほげドリンク", 20.0)
    wrong_modal = _drink_detail_view("ホットコーヒー", 20.0)
    assert road._drink_modal_matches(alias_modal, canon) is True
    assert road._drink_modal_matches(alias_modal, alias) is True
    assert road._drink_modal_matches(trunc_modal, canon) is True
    assert road._drink_modal_matches(gibberish_modal, canon) is False
    assert road._drink_modal_matches(wrong_modal, canon) is False
    assert road._drink_modal_matches(alias_modal, "ほげほげドリンク") is False

    # Truncated `使` button + `アイスコー` title must NOT tap `使`, and retries once via `_drink_incomplete`.
    trunc_btn_modal = View([
        El("text", (0.2, 0.1, 0.5, 0.05), "Pドリンク詳細"),
        El("text", (0.2, 0.2, 0.5, 0.05), "アイスコー"),
        El("button", (0.1, 0.8, 0.3, 0.06), "キャンセル", state="secondary"),
        El("button", (0.5, 0.8, 0.3, 0.06), "使", state="primary"),
    ], 21.0, size=(540, 960))
    assert road._drink_button(trunc_btn_modal, "使う") is None
    assert road._drink_incomplete(trunc_btn_modal, canon) is True

    monkeypatch.setattr(road, "nap", AsyncMock())
    settled = _drink_detail_view(alias, 22.0)
    closed = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 23.0, size=(540, 960))
    r = SimpleNamespace(
        road_produce=True,
        poke=AsyncMock(),
        tap=AsyncMock(),
        _scene=AsyncMock(side_effect=[trunc_btn_modal, settled, closed]),
    )
    assert asyncio.run(road.use_drink(r, 0, alias, coord=(80, 900), cur_view=View([], 20.0))) is True
    assert [c.args[0].text for c in r.tap.await_args_list] == ["使う"]

    # Unknown gibberish drink name fails closed immediately in use_drink before any poke/tap.
    r_bad = SimpleNamespace(poke=AsyncMock(), tap=AsyncMock())
    with pytest.raises(Failed, match="unsupported"):
        asyncio.run(road.use_drink(r_bad, 0, "ほげほげドリンク", coord=(80, 900)))
    r_bad.poke.assert_not_awaited()
    r_bad.tap.assert_not_awaited()


def test_reconcile_drink_last_held_drink_waits_for_animation_settle_to_empty_bar(monkeypatch):
    """Consuming the sole held drink (['初星黒酢'] -> []) waits past >3 animating frames
    until the settled battle HUD shows a verified empty drink bar ([]) and the tutored hand."""
    import copy
    import numpy as np

    monkeypatch.setattr(road, "nap", AsyncMock())
    m = road.Mirror(
        ["ステップの基本", "静かな意志+", "ひと呼吸+", "ステップの基本", "視線の基本"],
        [1.0] * 8,
        45,
        road.load_cards(),
        drinks=["初星黒酢"],
        is_lesson=True,
        clear_score=155,
        perfect_score=330,
    )
    m.s.turn = 1
    m.sync_hand(["ステップの基本", "静かな意志+", "ひと呼吸+"])
    trial = copy.copy(m)
    trial.s, trial.rng = m.s.copy(), copy.copy(m.rng)
    target = sim.option_key(m.s, 3)  # second ステップの基本 in deck
    assert trial.play_drink(0, (target,)) == "初星黒酢"
    assert trial.remaining_drinks() == []

    frame = np.zeros((960, 540, 3), np.uint8)
    hud_before = dict(
        turns_left=8,
        hand=[("ステップの基本", 120.0), ("静かな意志+", 260.0), ("ひと呼吸+", 400.0)],
        hp=45,
        score=0,
        genki=0,
        select=False,
        skip=True,
        frame=frame,
    )
    animating_no_skip = dict(hud_before, skip=False)
    animating_old_hand = dict(hud_before, hp=43)
    settled_after = dict(
        hud_before,
        hp=43,
        hand=[
            ("静かな意志+", 85.0),
            ("ひと呼吸+", 208.0),
            ("ステップの基本", 332.0),
            ("ステップの基本", 452.0),
        ],
    )
    # 4 animating frames (> old 3-attempt cap) followed by the settled empty-bar frame.
    hud_reads = AsyncMock(
        side_effect=[
            animating_no_skip,
            animating_no_skip,
            animating_no_skip,
            animating_old_hand,
            settled_after,
        ]
    )
    monkeypatch.setattr(road, "read_hud", hud_reads)
    monkeypatch.setattr(road, "read_battle_drinks", lambda *args, **kw: [])
    monkeypatch.setattr(road, "complete_drink_bar", lambda *args, **kw: True)
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"消費体力増加": {"turns": 1}}))

    r = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG))
    asyncio.run(road.reconcile_drink(r, m, trial, [], hud_before, "初星黒酢"))
    assert hud_reads.await_count == 5


@pytest.mark.parametrize("failure_mode", ["non_hud_no_skip", "occluded_bar", "drink_still_present"])
def test_reconcile_drink_last_held_drink_fails_closed_when_unverified(failure_mode, monkeypatch):
    """Non-HUD, occluded/incomplete drink bar, or still-present drink must fail closed."""
    import copy
    import numpy as np

    monkeypatch.setattr(road, "nap", AsyncMock())
    m = road.Mirror(
        ["ステップの基本", "静かな意志+", "ひと呼吸+", "ステップの基本"],
        [1.0] * 8,
        45,
        road.load_cards(),
        drinks=["初星黒酢"],
        is_lesson=True,
        clear_score=155,
        perfect_score=330,
    )
    m.s.turn = 1
    m.sync_hand(["ステップの基本", "静かな意志+", "ひと呼吸+"])
    trial = copy.copy(m)
    trial.s, trial.rng = m.s.copy(), copy.copy(m.rng)
    assert trial.play_drink(0, (sim.option_key(m.s, 3),)) == "初星黒酢"

    frame = np.zeros((960, 540, 3), np.uint8)
    hud_before = dict(
        turns_left=8,
        hand=[("ステップの基本", 120.0), ("静かな意志+", 260.0), ("ひと呼吸+", 400.0)],
        hp=45,
        score=0,
        genki=0,
        select=False,
        skip=True,
        frame=frame,
    )
    settled_hand = [
        ("静かな意志+", 85.0),
        ("ひと呼吸+", 208.0),
        ("ステップの基本", 332.0),
        ("ステップの基本", 452.0),
    ]
    if failure_mode == "non_hud_no_skip":
        hud_after = dict(hud_before, skip=False, hand=settled_hand)
        icons, bar_ok = [], True
    elif failure_mode == "occluded_bar":
        hud_after = dict(hud_before, hp=43, hand=settled_hand)
        icons, bar_ok = [], False
    else:
        hud_after = dict(hud_before, hp=43, hand=settled_hand)
        icons, bar_ok = [(0, "初星黒酢", (46, 899))], True

    hud_reads = AsyncMock(return_value=hud_after)
    monkeypatch.setattr(road, "read_hud", hud_reads)
    monkeypatch.setattr(road, "read_battle_drinks", lambda *args, **kw: icons)
    monkeypatch.setattr(road, "complete_drink_bar", lambda *args, **kw: bar_ok)
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"消費体力増加": {"turns": 1}}))

    r = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG))
    with pytest.raises(Failed, match="初星黒酢: unresolved inventory after 使う"):
        asyncio.run(road.reconcile_drink(r, m, trial, [], hud_before, "初星黒酢", max_attempts=4))
    assert hud_reads.await_count == 4


def test_resume_lesson_w12_after_last_drink_consumed_isolated_replay(tmp_path):
    """Isolated tmp_path replay of W12 Lesson T1 resumed after consuming the sole drink 初星黒酢:
    state snapshot (with drinks=['初星黒酢'], 3-card hand, hp=45) reconciles cleanly to live empty
    drink bar ([]), hp=43, 消費体力増加 1T, and 4-card tutored hand."""
    import json

    deck = ["ステップの基本", "静かな意志+", "ひと呼吸+", "ステップの基本", "視線の基本", "思考の基本"]
    cards = road.load_cards()
    opening = road.Mirror(
        deck,
        [1.0] * 8,
        45,
        cards,
        drinks=["初星黒酢"],
        is_lesson=True,
        clear_score=155,
        perfect_score=330,
    )
    opening.s.turn = 1
    opening.sync_hand(["ステップの基本", "静かな意志+", "ひと呼吸+"])
    snap_dict = opening.s.to_snapshot()

    traces_dir = tmp_path / "road" / "traces"
    traces_dir.mkdir(parents=True)
    trace_name = "葛城リーリヤ【Agitato】-produce-lesson-1798485400.jsonl"
    (traces_dir / trace_name.replace(".jsonl", ".state.json")).write_text(
        json.dumps(
            {
                "version": 1,
                "t": 1798485400.76,
                "turn": 1,
                "turns_left": 8,
                "last_row_t": None,
                "state": snap_dict,
            },
            ensure_ascii=False,
        )
    )
    cfg = {
        "idol": "葛城リーリヤ【Agitato】",
        "stage": None,
        "stage_key": "produce-lesson",
        "stamina": 45,
        "max_stamina": 45,
        "from_turn": 1,
        "turns": ["vi"] * 8,
        "mults": {"vo": 1.0, "da": 1.0, "vi": 1.0},
        "events": {},
        "items": [],
        "deck": deck,
        "custom": {},
        "drinks": ["初星黒酢"],
        "is_lesson": True,
        "clear_score": 155,
        "perfect_score": 330,
    }
    (traces_dir / trace_name.replace(".jsonl", ".config.json")).write_text(
        json.dumps(cfg, ensure_ascii=False)
    )

    m = road.Mirror(deck, [1.0] * 8, 43, cards, drinks=[], is_lesson=True, clear_score=155, perfect_score=330)
    m.s.turn = 1
    steps: list[tuple[str, str]] = []

    async def step(msg: str, level: str = "info"):
        steps.append((level, msg))

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        road_trace=trace_name,
        step=step,
    )
    hud = {"turns_left": 8, "score": 0, "hp": 43, "genki": 0, "held_drinks": []}
    asyncio.run(road.resume_from_trace(r, m, cfg, 1, hud))
    assert any("restored full state snapshot" in msg for _, msg in steps)
    assert m.remaining_drinks() == []
    m.sync_status({"消費体力増加": {"turns": 1}}, 43, 0)
    m.sync_hand(["静かな意志+", "ひと呼吸+", "ステップの基本", "ステップの基本"])
    assert m.s.stamina == 43
    assert m.s.tbuff.get("double_cost") == 1
    assert [m.s.cards[i].name for i in m.s.hand] == [
        "静かな意志+",
        "ひと呼吸+",
        "ステップの基本",
        "ステップの基本",
    ]
    assert m.remaining_drinks() == []


def test_use_drink_retries_once_when_same_verified_modal_stays_open_and_fails_closed(monkeypatch):
    """Wave 64E: `use_drink()` retries `使う` once when the exact same verified `Pドリンク詳細`
    remains open (e.g. first tap missed while bottom sheet was sliding up), and fails closed if
    it stays open after retry or if the drink mismatches."""
    monkeypatch.setattr(road, "nap", AsyncMock())

    def modal_view(ts: float, drink_name: str, *, y_shift: float = 0.0) -> View:
        return View(
            [
                El("button", (0.037, 0.649 + y_shift, 0.878, 0.054), "Pドリンク詳細", state="dim"),
                El("button", (0.759, 0.716 + y_shift, 0.167, 0.033), "捨てる", state="dim"),
                El("button", (0.126, 0.875 + y_shift, 0.356, 0.062), "× キャンセル", state="secondary"),
                El("button", (0.522, 0.877 + y_shift, 0.352, 0.058), "使う", state="primary"),
                El("text", (0.261, 0.723 + y_shift, 0.411, 0.028), drink_name),
                El("text", (0.274, 0.764 + y_shift, 0.472, 0.027), "スキルカード使用数追加+1"),
            ],
            ts=ts,
        )

    hud_view = View(
        [
            El("button", (0.85, 0.56, 0.11, 0.08), "SKIP", state="secondary"),
            El("text", (0.42, 0.08, 0.15, 0.02), "CLEARまで"),
            El("text", (0.40, 0.11, 0.20, 0.06), "114"),
        ],
        ts=30.0,
    )

    # 1) Sliding-up sheet (y_shift=+0.064) -> settled sheet -> closed HUD: retries once and succeeds.
    r_ok = SimpleNamespace(
        _scene=AsyncMock(
            side_effect=[
                modal_view(10.0, "初星ホエイプロテイン", y_shift=0.064),
                modal_view(20.0, "初星ホエイプロテイン", y_shift=0.0),
                hud_view,
            ]
        ),
        poke=AsyncMock(),
        tap=AsyncMock(),
    )
    assert asyncio.run(
        road.use_drink(r_ok, 0, "初星ホエイプロテイン", coord=(50, 890), cur_view=View([], 5.0))
    ) is True
    assert [c.args[0].text for c in r_ok.tap.await_args_list] == ["使う", "使う"]
    assert r_ok.tap.await_args_list[0].args[0].box[1] == pytest.approx(0.941)
    assert r_ok.tap.await_args_list[1].args[0].box[1] == pytest.approx(0.877)

    # 2) Still open after bounded 1 retry: fails closed without looping.
    r_stuck = SimpleNamespace(
        _scene=AsyncMock(
            side_effect=[
                modal_view(10.0, "初星ホエイプロテイン", y_shift=0.064),
                modal_view(20.0, "初星ホエイプロテイン", y_shift=0.0),
                modal_view(30.0, "初星ホエイプロテイン", y_shift=0.0),
            ]
        ),
        poke=AsyncMock(),
        tap=AsyncMock(),
    )
    with pytest.raises(Failed, match="P-drink detail still open after 使う"):
        asyncio.run(
            road.use_drink(r_stuck, 0, "初星ホエイプロテイン", coord=(50, 890), cur_view=View([], 5.0))
        )
    assert [c.args[0].text for c in r_stuck.tap.await_args_list] == ["使う", "使う"]

    # 3) Mismatched drink on post view: fails closed immediately with zero retry taps.
    r_mismatch = SimpleNamespace(
        _scene=AsyncMock(
            side_effect=[
                modal_view(10.0, "初星ホエイプロテイン", y_shift=0.064),
                modal_view(20.0, "初星水", y_shift=0.0),
            ]
        ),
        poke=AsyncMock(),
        tap=AsyncMock(),
    )
    with pytest.raises(Failed, match="P-drink detail still open after 使う"):
        asyncio.run(
            road.use_drink(r_mismatch, 0, "初星ホエイプロテイン", coord=(50, 890), cur_view=View([], 5.0))
        )
    assert [c.args[0].text for c in r_mismatch.tap.await_args_list] == ["使う"]


def test_resume_lesson_dismisses_open_pdrink_detail_via_cancel(tmp_path, monkeypatch):
    """Wave 64E: `resume_lesson` with an open `Pドリンク詳細` modal (Run #24 W7 Vo Lesson T3
    layout) dismisses via `× キャンセル` (never `使う`) and waits for the lesson HUD before handoff."""
    import json
    from gk.agent import produce

    idol = "葛城リーリヤ【Agitato】"
    origin_id = "20261228-215021-初-legend-葛城リーリヤ_Agitato_"
    run_id = "20261228-222347-初-legend-葛城リーリヤ_Agitato_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)

    saved_run = {
        "run_id": run_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": idol,
        "plan": "センス",
        "known_plan": "センス",
        "dry_run": False,
        "status": "failed",
        "started_at": 1798496627.35,
        "updated_at": 1798496703.20,
        "week": 7,
        "total_weeks": 18,
        "midterm_week": 10,
        "weeks_remaining": 11,
        "weeks_to_exam": 3,
        "stamina": 39,
        "max_stamina": 45,
        "p_points": 290,
        "stats": {"vo": 497, "da": 461, "vi": 122},
        "deck": ["ステップの基本", "大胆不敵+", "スリリング"],
        "items": ["天性の才能"],
        "drinks": ["初星ホエイプロテイン", "初星ブーストエナジー", "アイスコーヒー"],
        "campaign_origin": origin_id,
        "campaign_parent": origin_id,
        "campaign_sources": [origin_id],
        "last_battle_spec": {
            "kind": "lesson",
            "week": 7,
            "tier": 2,
            "sp": True,
            "turns": 8,
            "turn_type": "vo",
            "clear_score": 120,
            "perfect_score": 300,
            "lesson_limit_up": 90,
        },
        "history": [
            {
                "ts": 1798496632.93,
                "step": 1,
                "screen": "week_schedule",
                "week": 7,
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "Vo.レッスン", "point": [0.27, 0.83]},
            },
            {
                "ts": 1798496653.25,
                "step": 17,
                "screen": "lesson_or_exam",
                "week": 7,
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
            },
        ],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved_run, ensure_ascii=False))

    def paused_drink_view(ts: float, drink_name: str = "初星ホエイプロテイン") -> View:
        return View(
            [
                El("button", (0.7093, 0.0375, 0.25, 0.05), "503", state="primary"),
                El("button", (0.3981, 0.0552, 0.2056, 0.1146), "CLEARIT 114", state="secondary"),
                El("button", (0.037, 0.649, 0.8778, 0.0542), "Pドリンク詳細", state="dim"),
                El("button", (0.7593, 0.7156, 0.1667, 0.0333), "捨てる", state="dim"),
                El("button", (0.1259, 0.875, 0.3556, 0.0625), "× キャンセル", state="secondary"),
                El("button", (0.5222, 0.8771, 0.3519, 0.0583), "使う", state="primary"),
                El("text", (0.2611, 0.7229, 0.4111, 0.0281), drink_name),
                El("text", (0.2741, 0.7635, 0.4722, 0.0271), "スキルカード使用数追加+1"),
                El("tile", (0.0704, 0.7198, 0.1778, 0.1), drink_name, tile_class="drink"),
            ],
            ts=ts,
        )

    lesson_hud = View(
        [
            El("text", (0.08, 0.04, 0.15, 0.04), "残りターン数"),
            El("text", (0.12, 0.08, 0.06, 0.04), "6"),
            El("text", (0.42, 0.08, 0.15, 0.02), "CLEARまで"),
            El("text", (0.40, 0.11, 0.20, 0.06), "114"),
            El("button", (0.85, 0.56, 0.11, 0.08), "SKIP", state="secondary"),
        ],
        ts=1798496800.0,
    )

    def make_run(scenes: list[View], *, dry_run: bool):
        it = iter(scenes)
        steps: list[str] = []
        taps: list[tuple[str, str]] = []

        async def scene(pred=None, what="", timeout=30.0):
            for v in it:
                if pred is None or pred(v):
                    return v
            raise AssertionError(f"exhausted scenes waiting for {what}")

        async def step(msg: str, level: str = "info"):
            steps.append(msg)

        async def tap(el, reason="", **kwargs):
            taps.append((el.text, reason))

        r = SimpleNamespace(
            args={
                "scenario": "初",
                "difficulty": "legend",
                "idol": idol,
                "plan": "センス",
                "resume_lesson": run_id,
                "dry_run": "1" if dry_run else "0",
                "max_steps": 1,
                "think": 0.5,
            },
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
            scene=scene,
            step=step,
            tap=tap,
        )
        return r, steps, taps

    # Stub campaign_state.restore + campaign_state.segments so tmp_path needs only the lesson JSON,
    # and exercise the real `_confirmed_lesson` 1-step `confirm_selected` path.
    from gk.agent import supervised

    monkeypatch.setattr(supervised, "enabled", lambda: False)
    monkeypatch.setattr(produce.campaign_state, "segments", lambda _d, _s: [saved_run])

    def fake_restore(_d, st, *, expected_id=None, interrupted_battle=False):
        st.campaign_origin = origin_id
        st.campaign_parent = run_id
        st.week = 7
        st.drinks = list(saved_run["drinks"])
        st.deck = list(saved_run["deck"])
        return run_id

    monkeypatch.setattr(produce.campaign_state, "restore", fake_restore)

    # 1) dry_run: detects open Pドリンク詳細, plans tapping `× キャンセル` (never `使う`), zero actual taps.
    r_dry, dry_steps, dry_taps = make_run(
        [paused_drink_view(1798496782.0), paused_drink_view(1798496783.0)],
        dry_run=True,
    )
    res_dry = asyncio.run(produce.produce_play(r_dry))
    assert res_dry == "dry_run: verified open lesson P-drink modal"
    assert dry_taps == []
    assert any("would tap 「× キャンセル」" in s for s in dry_steps)
    assert not any("使う" in s for s in dry_steps)

    # 2) live mode: taps `× キャンセル` (never `使う`), waits for lesson HUD, hands off to battle.
    handoff_views: list[View] = []

    async def fake_handoff(r, state, **kwargs):
        handoff_views.append(kwargs.get("view"))
        return "lesson_cleared"

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_handoff)
    r_live, _, live_taps = make_run(
        [paused_drink_view(1798496782.0), paused_drink_view(1798496783.0), lesson_hud],
        dry_run=False,
    )
    asyncio.run(produce.produce_play(r_live))
    assert live_taps == [("× キャンセル", "cancel interrupted P-drink review")]
    assert len(handoff_views) == 1 and handoff_views[0] is lesson_hud

    # 3) Mismatched drink not in saved inventory: fails closed with zero taps.
    r_bad, _, bad_taps = make_run(
        [paused_drink_view(1798496782.0, "初星水"), paused_drink_view(1798496783.0, "初星水")],
        dry_run=False,
    )
    res_bad = asyncio.run(produce.produce_play(r_bad))
    assert "stopped safely: interrupted lesson P-drink verification failed" in res_bad
    assert bad_taps == []


def test_pile_picker_blank_tile_probe_and_fail_closed(monkeypatch):
    """Wave 70S: blank-text card tiles in `手札へ移動` are probed as `label_exact=False`
    candidates and confirmed ONLY when the post-tap preview verifies the target card."""
    monkeypatch.setattr(road, "nap", AsyncMock())

    blank_tile = El("tile", (0.3167, 0.6458, 0.1648, 0.0927), "", tile_class="card")
    open_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"),
        El("tile", (0.1111, 0.5312, 0.1648, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        blank_tile,
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="dim"),
    ], 100.0, size=(540, 960))

    cands = battle_targets.pile_picker_candidates(open_modal, "ひと呼吸+", allow_base_match=True)
    assert cands == [(blank_tile, False)]
    # Exact/art matches stay ahead of blank-text fallback tiles.
    art_cands = battle_targets.pile_picker_candidates(open_modal, "深呼吸+", allow_base_match=True)
    assert [t.text for t, _ in art_cands] == ["深呼吸", ""]

    # 1) Positive: tapping the blank tile reveals `ひと呼吸+` in preview -> confirms `移動`.
    selected_ok = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("tile", (0.055, 0.085, 0.20, 0.11), "", tile_class="card"),
        El("text", (0.275, 0.095, 0.40, 0.03), "ひと呼吸+"),
        El("tile", (0.1111, 0.5312, 0.1648, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        blank_tile,
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="primary"),
    ], 101.0, size=(540, 960))
    closed = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 102.0, size=(540, 960))
    scenes_ok = iter([selected_ok, closed])
    taps_ok: list[str] = []

    async def fake_scene_ok(want, what, timeout):
        v = next(scenes_ok)
        assert want(v), f"predicate failed for {what}"
        return v

    async def fake_tap_ok(el, *args):
        taps_ok.append(el.text)

    r_ok = SimpleNamespace(_scene=fake_scene_ok, tap=fake_tap_ok)
    asyncio.run(road._pick_pile_drink_card(
        r_ok, "初星黒酢", ("ひと呼吸+", (0, 0, 0, 0)),
        after_ts=0.0, initial_modal=open_modal, allow_base_match=True,
    ))
    assert taps_ok == ["", "移動"]

    # 2) Negative (fail-closed): blank tile previews a different card (`祝福+`) -> never confirms `移動`.
    selected_wrong = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.275, 0.095, 0.40, 0.03), "祝福+"),
        El("tile", (0.1111, 0.5312, 0.1648, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        blank_tile,
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="primary"),
    ], 101.0, size=(540, 960))
    taps_wrong: list[str] = []

    async def fake_scene_wrong(want, what, timeout):
        return selected_wrong

    async def fake_tap_wrong(el, *args):
        taps_wrong.append(el.text)

    r_wrong = SimpleNamespace(_scene=fake_scene_wrong, tap=fake_tap_wrong)
    with pytest.raises(Failed, match="not found or unverified in pile picker"):
        asyncio.run(road._pick_pile_drink_card(
            r_wrong, "初星黒酢", ("ひと呼吸+", (0, 0, 0, 0)),
            after_ts=0.0, initial_modal=open_modal, allow_base_match=True,
        ))
    assert taps_wrong == [""]


def test_resume_campaign_open_lesson_pile_picker_and_tile_verification(tmp_path, monkeypatch):
    """Wave 70S: `produce_play(resume_campaign=...)` safely resumes an open lesson pile picker,
    hydrates `r.args['idol']`, and `_maybe_recover_open_pile_picker` tolerates blank tiles +
    isolated low-confidence icon mismatches while failing closed on confident or small-grid mismatches."""
    import json
    from gk.agent import produce, supervised
    from gk.exam import sim, traces

    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(supervised, "enabled", lambda: False)
    lib = road.load_cards()
    idol = "氷渡香名江【メタモルフォーゼ】"
    origin_id = "20261229-220628-初-legend-test"
    run_id = "20261229-234637-初-legend-test"

    deck = [
        "柔らかな光の中で+", "エキサイト+", "静かな意志",
        "勢い任せ+", "シュプレヒコール+", "コール＆レスポンス+", "覚醒",
        "奥義、受け流し！+", "天下無双", "アイドル宣言", "思考の基本+",
        "落ち着きの基本+", "タイミングの基本", "深呼吸+", "深呼吸+", "深呼吸",
        "ひと呼吸+", "スポットライト+", "スリリング+", "国民的アイドル+", "天真爛漫", "魅惑の視線+",
    ]
    m = road.Mirror(
        deck, [1.0] * 8, 30, lib,
        drinks=["厳選初星マキアート", "ブーストエキス", "初星黒酢"],
        is_lesson=True, clear_score=280, perfect_score=550,
    )
    m.sync_hand(["柔らかな光の中で+", "エキサイト+", "静かな意志"])

    # Build a 19-tile modal: 17 matched + 1 blank (`ひと呼吸+`) + 1 low-conf icon mismatch (`ポーズの基本`, 0.591).
    grid_specs = [
        ("勢い任せ", 0.76), ("シュプレヒコール", 0.568), ("コール&レスポンス", 0.709), ("覚醒", 0.587),
        ("奥義、受け流し!", 0.708), ("天下無双", 0.681), ("アイドル宣言", 0.635), ("思考の基本", 0.576),
        ("落ち着きの基本", 0.618), ("ポーズの基本", 0.591), ("深呼吸", 0.657), ("深呼吸", 0.748),
        ("深呼吸", 0.782), ("", None), ("スポットライト", 0.555), ("スリリング", 0.618),
        ("国民的アイドル", 0.59), ("天真爛漫", 0.519), ("魅惑の視線", 0.647),
    ]
    tiles = [
        El(
            "tile",
            (0.1111 + (idx % 4) * 0.204, 0.301 + (idx // 4) * 0.115, 0.165, 0.093),
            label,
            score=sc,
            tile_class="card",
            ref={"kind": "card"} if label else None,
        )
        for idx, (label, sc) in enumerate(grid_specs)
    ]
    open_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"),
        *tiles,
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="dim"),
    ], 1798588199.0, size=(540, 960))

    trace_name = "test-meta-produce-lesson-1798588092.jsonl"
    road_dir = tmp_path / "road"
    traces_dir = road_dir / "traces"
    traces_dir.mkdir(parents=True)
    trace_path = traces_dir / trace_name
    traces.snapshot_path(trace_path).write_text(json.dumps({
        "idol": idol,
        "stage_key": "produce-lesson",
        "saved": 1798588089.0,
        "turns": ["vi"] * 8,
        "is_lesson": True,
    }, ensure_ascii=False))
    state_snap_path = traces.state_snapshot_path(trace_path)
    state_snap_path.write_text(json.dumps({
        "version": 1, "t": 1798588092.0, "turn": 1, "turns_left": 8,
        "last_row_t": None, "state": m.s.to_snapshot(),
    }, ensure_ascii=False))
    (road_dir / "current.json").write_text(json.dumps({
        "idol": idol, "stage": None, "stage_key": "produce-lesson",
        "trace": trace_name, "t": 1798588092.0,
    }, ensure_ascii=False))

    monkeypatch.setattr(
        road.search, "evaluate_choices",
        lambda s, a, **kw: [((("ひと呼吸+", (0, 0, 0, 0)),), 1600.0, 20, 1600.0)],
    )

    # 1) `_maybe_recover_open_pile_picker` succeeds on blank tile + 1 low-conf mismatch (17 verified).
    selected_modal = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "手札へ移動", state="secondary"),
        El("text", (0.275, 0.095, 0.40, 0.03), "ひと呼吸+"),
        *tiles,
        El("button", (0.3222, 0.875, 0.3556, 0.0625), "移動", state="primary"),
    ], 1798588200.0, size=(540, 960))
    closed_hud = View([El("button", (0.85, 0.58, 0.12, 0.06), "SKIP", state="secondary")], 1798588201.0, size=(540, 960))
    scenes = iter([selected_modal, closed_hud])
    taps: list[str] = []

    async def fake_scene(want, what, timeout):
        v = next(scenes)
        assert want(v)
        return v

    async def fake_tap(el, *args):
        taps.append(el.text)

    r_rec = SimpleNamespace(
        args={"idol": idol},
        lesson_trace_windows=[(1798587997.0, 1798588105.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=open_modal),
        _scene=fake_scene,
        tap=fake_tap,
        step=AsyncMock(),
    )
    battle_spec = {"kind": "lesson", "turn_type": "vi", "turns": 8}
    assert asyncio.run(road._maybe_recover_open_pile_picker(r_rec, battle_spec, lib, budget=0.5)) is True
    assert taps == ["", "移動"]

    # 2) Fail-closed: confident mismatch (score=0.72 >= 0.65) or all-blank tiles must raise Failed.
    state_snap_path.write_text(json.dumps({
        "version": 1, "t": 1798588092.0, "turn": 1, "turns_left": 8,
        "last_row_t": None, "state": m.s.to_snapshot(),
    }, ensure_ascii=False))
    confident_bad_tiles = [
        El("tile", t.box, t.text, score=0.72 if t.text == "ポーズの基本" else t.score, tile_class="card", ref=t.ref)
        for t in tiles
    ]
    bad_modal = View([*open_modal.elements[:2], *confident_bad_tiles, open_modal.elements[-1]], 1798588199.0, size=(540, 960))
    r_bad = SimpleNamespace(
        args={"idol": idol},
        lesson_trace_windows=[(1798587997.0, 1798588105.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=bad_modal),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="not in snapshot pile"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_bad, battle_spec, lib, budget=0.5))
    r_bad.tap.assert_not_awaited()

    all_blank_modal = View([
        open_modal.elements[0], open_modal.elements[1],
        El("tile", (0.3167, 0.6458, 0.1648, 0.0927), "", tile_class="card"),
        open_modal.elements[-1],
    ], 1798588199.0, size=(540, 960))
    r_blank = SimpleNamespace(
        args={"idol": idol},
        lesson_trace_windows=[(1798587997.0, 1798588105.0)],
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), view=all_blank_modal),
        tap=AsyncMock(),
        step=AsyncMock(),
    )
    with pytest.raises(Failed, match="no verifiable card tiles"):
        asyncio.run(road._maybe_recover_open_pile_picker(r_blank, battle_spec, lib, budget=0.5))
    r_blank.tap.assert_not_awaited()

    # 3) `produce_play(resume_campaign=run_id)` without explicit `idol`: resumes open lesson pile picker,
    #    and rejects a non-lesson campaign checkpoint (fail-closed).
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    saved_lesson = {
        "run_id": run_id,
        "campaign_origin": origin_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": idol,
        "plan": "センス",
        "known_plan": "センス",
        "dry_run": False,
        "status": "failed",
        "started_at": 1798587997.0,
        "updated_at": 1798588105.0,
        "week": 14,
        "total_weeks": 18,
        "midterm_week": 10,
        "weeks_remaining": 4,
        "weeks_to_exam": 4,
        "stamina": 30,
        "max_stamina": 30,
        "p_points": 540,
        "stats": {"vo": 1251, "da": 490, "vi": 1131},
        "deck": deck,
        "items": [],
        "drinks": ["厳選初星マキアート", "ブーストエキス", "初星黒酢"],
        "last_battle_spec": {"kind": "lesson", "week": 14, "sp": True, "turn_type": "vi", "turns": 8, "lesson_limit_up": 90},
        "history": [
            {
                "ts": 1798588025.0, "step": 1, "screen": "week_schedule", "week": 14, "dry_run": False,
                "recommendation": {"kind": "lesson", "stat": "vi", "action": {"kind": "lesson", "stat": "vi", "sp": True, "label": "Vi.レッスン"}},
                "planned_tap": {"label": "Vi.レッスン", "point": [0.72, 0.84]},
            },
            {
                "ts": 1798588027.0, "step": 2, "screen": "week_schedule", "week": 14, "dry_run": False,
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "Vi.レッスン", "point": [0.72, 0.83]},
            },
            {
                "ts": 1798588044.0, "step": 3, "screen": "lesson_or_exam", "week": 14, "dry_run": False,
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
            },
        ],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved_lesson, ensure_ascii=False))
    from test_produce import FakeProduceRun

    r_camp = FakeProduceRun(
        [open_modal],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert asyncio.run(produce.produce_play(r_camp)) == "dry_run: matching campaign checkpoint"

    # Non-lesson checkpoint (stopped on week_schedule, never entered battle) must fail closed.
    saved_non_lesson = {**saved_lesson, "status": "stopped", "last_battle_spec": None, "history": saved_lesson["history"][:1]}
    (runs_dir / f"{run_id}.json").write_text(json.dumps(saved_non_lesson, ensure_ascii=False))
    r_camp_bad = FakeProduceRun(
        [open_modal],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": run_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert asyncio.run(produce.produce_play(r_camp_bad)) == "stopped safely: expected an in-Produce map or reward"
