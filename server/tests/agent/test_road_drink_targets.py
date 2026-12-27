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
