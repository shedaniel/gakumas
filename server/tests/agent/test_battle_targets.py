"""Input coordinates must be supported by observations on the frame about to be acted on."""
import asyncio
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import battle_targets as targets, road
from gk.agent.actions import Failed
from gk.agent.scene import View, El


def test_dial_and_status_follow_shift():
    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (48, 85), 37, (100, 50, 45), -1)
    cv2.putText(f, "8", (37, 94), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 3)
    cv2.fillConvexPoly(f, np.array([[34, 192], [54, 212], [34, 232], [14, 212]]), (255, 180, 2))
    assert targets.dial(f)[:2] == (48, 85)
    assert np.linalg.norm(np.array(targets.status(f)) - (34, 212)) < 4
    g = np.roll(f, (19, 10), axis=(0, 1))
    assert targets.dial(g)[:2] == (58, 104)
    assert np.linalg.norm(np.array(targets.status(g)) - (44, 231)) < 4


def test_dial_severs_thin_dark_background_bridge_above_disc():
    """Wave 77A regression: thin dark stage-background wisps joining the top of the dial
    disc to the heading (`h/w > 1.25`) must be severed by morphological opening without
    matching empty dark discs lacking a centered white numeral."""
    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (47, 67), 37, (100, 50, 45), -1)
    # Dark heading band at top + thin 3px vertical bridge down into the dial rim.
    cv2.rectangle(f, (10, 0), (84, 10), (100, 50, 45), -1)
    cv2.rectangle(f, (44, 10), (47, 32), (100, 50, 45), -1)
    # Fail-closed: without a centered white numeral, dial() must return None.
    assert targets.dial(f) is None
    cv2.putText(f, "2", (37, 77), cv2.FONT_HERSHEY_SIMPLEX, .85, (255, 255, 255), 3)
    hit = targets.dial(f)
    assert hit is not None
    assert abs(hit[0] - 47) <= 2 and abs(hit[1] - 67) <= 2 and abs(hit[2] - 74) <= 4


def test_missing_targets_never_tap():
    f = np.zeros((960, 540, 3), np.uint8)
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f))
    assert targets.exam_regions(f) is None and targets.popup_close(f) is None
    assert asyncio.run(road._read_statuses(r)) is None
    with pytest.raises(Failed, match="schedule dial"):
        asyncio.run(road.read_schedule(r, 10))
    with pytest.raises(Failed, match="card row"):
        asyncio.run(road._card_motion(r, 250))
    with pytest.raises(Failed, match="selected card"):
        asyncio.run(road._confirm_lift(r, 250))


def test_choice_needs_exact_visible_row_above_confirmation():
    v = View([El("text", (.2, .2, .4, .04), "カードを選択"),
              El("tile", (.16, .3, .18, .1)), El("tile", (.37, .3, .18, .1)),
              El("button", (.6, .65, .24, .05), "決定"), El("tile", (.15, .79, .2, .12))], 1)
    assert targets.choice_button(v, 1, 2) is v.elements[2]
    assert targets.choice_button(v, 0, 3) is None
    v.elements[2].state = "disabled"
    assert targets.choice_button(v, 1, 2) is None


def test_drag_requires_fresh_matching_name(monkeypatch):
    r = SimpleNamespace()
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result={
        "skip": True, "select": False, "hand": [("眠気", 265)],
    }))
    with pytest.raises(Failed, match="drag target"):
        asyncio.run(road._card_motion(r, 265, drag_name="静かな意志"))


def test_card_row_and_selection_require_detected_edges(monkeypatch):
    f = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(targets, "inventory_button", lambda f: (422, 908))
    cv2.rectangle(f, (120, 670), (250, 858), (250, 250, 250), 2)
    top, bottom = targets.card_row(f)
    assert abs(top-670) < 3 and abs(bottom-858) < 3
    assert not targets.selected_card(f, 185)
    cv2.rectangle(f, (72, 450), (464, 620), (250, 250, 250), -1)
    # A short strip of orange flooring fails the marker shape check.
    cv2.rectangle(f, (156, 842), (217, 865), (0, 166, 255), -1)
    assert targets.selected_card(f, 185) is None
    cv2.rectangle(f, (156, 842), (217, 865), (0, 0, 0), -1)
    cv2.rectangle(f, (158, 831), (211, 865), (0, 166, 255), -1)
    assert targets.selected_card(f, 185) is not None
    assert targets.selected_card(f, 350) is None
    # A floor reflection can be connected to the label under the broader mask.
    cv2.rectangle(f, (211, 841), (315, 865), (0, 160, 222), -1)
    assert targets.selected_card(f, 185)
    assert targets.selected_card(f, 350) is None
    cv2.rectangle(f, (211, 841), (315, 865), (0, 0, 0), -1)
    # A second marker visible only to the broader mask must still block confirmation.
    cv2.rectangle(f, (315, 831), (368, 865), (0, 160, 222), -1)
    assert targets.selected_card(f, 185) is None


def test_status_prefers_topmost_diamond_over_lower_higher_scoring_diamond():
    from gk.config import CONFIG

    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (48, 85), 37, (100, 50, 45), -1)
    cv2.putText(f, "8", (37, 94), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 3)
    # Partially occluded top diamond (lower score > 0.52) above a fully intact bottom diamond (score ~1.0).
    cv2.fillConvexPoly(f, np.array([[34, 192], [54, 212], [34, 232], [14, 212]]), (255, 180, 2))
    cv2.rectangle(f, (30, 190), (40, 198), (0, 0, 0), -1)
    cv2.fillConvexPoly(f, np.array([[34, 270], [54, 290], [34, 310], [14, 290]]), (255, 180, 2))

    hit = targets.status(f)
    assert hit is not None
    assert 195 <= hit[1] <= 230

    hud_path = CONFIG.data / "produce/evidence/20261218-001833-初-legend-葛城リーリヤ_Agitato_/hud-097.png"
    if hud_path.is_file():
        img = cv2.imread(str(hud_path))
        arch_hit = targets.status(img)
        assert arch_hit is not None
        assert 175 <= arch_hit[1] <= 220


def test_read_statuses_scrolls_to_top_before_scanning(monkeypatch):
    calls: list[tuple] = []
    close = (480, 820)
    scroll_at = (close[0], round(.62 * close[1]))
    fake_frame = np.zeros((960, 540, 3), np.uint8)

    async def fake_poke(x, y):
        calls.append(("poke", x, y))

    async def fake_wheel(x, y, notches):
        calls.append(("wheel", x, y, notches))

    async def fake_nap(r, sec):
        calls.append(("nap", sec))

    async def fake_wait_round_x(r, *, shown=True, limit=2.5):
        calls.append(("wait_round_x", shown))
        return close

    async def fake_read_popup_texts(r, max_scrolls, at, to_end=False, notches=6):
        calls.append(("read_popup_texts", max_scrolls, at, to_end))
        return [[{"box": [0.1, 0.2, 0.3, 0.04], "text": "好調"}, {"box": [0.5, 0.2, 0.2, 0.04], "text": "12ターン"}]]

    async def fake_close_popup(r):
        calls.append(("close_popup",))

    async def fake_corroborate(r, frame, found):
        calls.append(("corroborate", list(found.keys())))

    monkeypatch.setattr(targets, "status", lambda frame: (31, 195))
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "_wait_round_x", fake_wait_round_x)
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup_texts)
    monkeypatch.setattr(road, "close_popup", fake_close_popup)
    monkeypatch.setattr(road, "parse_statuses", lambda pages: {"好調": {"line": "12ターン", "turns": 12, "n": 12}})
    monkeypatch.setattr(road, "corroborate_statuses", fake_corroborate)

    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=fake_frame),
        poke=fake_poke,
        wheel=fake_wheel,
    )
    out = asyncio.run(road._read_statuses(r))
    assert out == {"好調": {"line": "12ターン", "turns": 12, "n": 12}}
    assert calls == [
        ("poke", 31, 195),
        ("wait_round_x", True),
        ("wheel", *scroll_at, -30),
        ("nap", 0.25),
        ("read_popup_texts", 6, scroll_at, True),
        ("close_popup",),
        ("corroborate", ["好調"]),
    ]


def test_status_ignores_lesson_circular_event_icon(monkeypatch):
    from gk.agent import lesson_hud
    from gk.config import CONFIG

    # Synthetic lesson HUD: circular blue event icon at (39, 127) directly below
    # 残りターン数 (52, 49, 53, 36), and status diamonds starting at y=234.
    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (39, 127), 18, (255, 180, 2), -1)
    monkeypatch.setattr(lesson_hud, "lesson_boxes", lambda _frame: {"turn": (52, 49, 53, 36, 3, 1)})
    assert targets.status(f) is None

    cv2.fillConvexPoly(f, np.array([[31, 214], [51, 234], [31, 254], [11, 234]]), (255, 180, 2))
    cv2.fillConvexPoly(f, np.array([[31, 260], [51, 280], [31, 300], [11, 280]]), (255, 180, 2))
    hit = targets.status(f)
    assert hit is not None
    assert abs(hit[0] - 31) <= 3 and abs(hit[1] - 234) <= 3

    monkeypatch.undo()
    ev_dir = CONFIG.data / "produce/evidence/20261221-192321-初-legend-葛城リーリヤ_白線_"
    pre = ev_dir / "hud-006.png"
    post = ev_dir / "hud-007.png"
    if pre.is_file():
        assert targets.status(cv2.imread(str(pre))) is None
    if post.is_file():
        post_hit = targets.status(cv2.imread(str(post)))
        assert post_hit is not None
        assert 220 <= post_hit[1] <= 248


def _road24_lilja_choice_scene_payload() -> dict:
    """Exact saved scene payload from Idol Road Stage 24 (葛城リーリヤ) T2 選択 copy overlay."""
    return {
        "ms": 337,
        "size": [540, 960],
        "misses": 8,
        "ts": 1798520801.5421453,
        "elements": [
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "score": 0.933, "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.875, 0.3556, 0.0625], "text": "決定", "score": 0.953, "state": "dim"},
            {"kind": "text", "box": [0.663, 0.026, 0.3037, 0.0312], "text": "スルード確認", "score": 0.773},
            {"kind": "text", "box": [0.2333, 0.175, 0.5389, 0.024], "text": "スキルカードが選択されていません", "score": 1.0},
            {"kind": "text", "box": [0.3704, 0.4719, 0.1667, 0.0375], "text": "1291", "score": 0.998},
            {"kind": "badge", "box": [0.237, 0.3469, 0.0204, 0.0115], "score": 1.0},
            {"kind": "tile", "box": [0.3667, 0.4729, 0.2685, 0.1698], "detected": 0.984, "class": "card", "text": "エキサイト", "ref": {"kind": "card", "id": 50}, "score": 0.854},
            {"kind": "tile", "box": [0.113, 0.3115, 0.1648, 0.0927], "detected": 0.983, "class": "card", "text": "無自覚チャーム", "ref": {"kind": "card", "id": 315}, "score": 0.614},
        ],
    }


def test_choice_excludes_oversized_background_played_card_and_replays_road24(monkeypatch):
    import json
    from pathlib import Path
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    payload = _road24_lilja_choice_scene_payload()
    saved = Path("/tmp/road24_lilja_paused_scene.json")
    views = [View.parse(payload)]
    if saved.is_file():
        raw = json.loads(saved.read_text())
        views.append(View.parse(raw.get("payload", raw)))

    for v in views:
        hit = targets.choice_button(v, 0, 1, expected_names=["無自覚チャーム+"])
        assert hit is not None
        assert hit.text == "無自覚チャーム"
        assert hit.box == pytest.approx((0.113, 0.3115, 0.1648, 0.0927), abs=1e-4)

    # End-to-end pick_choice replay with expected hand ["無自覚チャーム+"].
    played = mk("エキサイト+", ["パラメータ+1"])
    charm = mk("無自覚チャーム+", ["パラメータ+2"])
    pre, _ = state((played, charm))
    pre.hand = [0, 1]
    key = sim.option_key(pre, 1)
    tapped: list[tuple[str, str]] = []
    after_select = View([
        El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "primary"),
        El("tile", (0.113, 0.3115, 0.1648, 0.0927), "無自覚チャーム", tile_class="card", ref={"kind": "card", "id": 315}),
    ], 11420)

    async def fake_tap(el, desc):
        tapped.append((el.text, desc))

    monkeypatch.setattr(road, "nap", lambda *_a, **_kw: asyncio.sleep(0))
    r = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 0),
        tap=fake_tap,
        scene=lambda: asyncio.sleep(0, result=after_select),
    )
    asyncio.run(road.pick_choice(r, views[0]))
    assert tapped == [
        ("無自覚チャーム", "choose card 1"),
        ("決定", "confirm the choice (tile 1)"),
    ]
    assert r.road_choices == []
    assert r.road_tapped == [0]


def test_choice_fails_closed_on_mismatched_ambiguous_or_background_only_tiles(monkeypatch):
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    v = View.parse(_road24_lilja_choice_scene_payload())

    # Mismatched expected card fails closed.
    assert targets.choice_button(v, 0, 1, expected_names=["祝福+"]) is None
    assert targets.choice_button(v, 0, 1, expected_names=["エキサイト+"]) is None

    # Oversized background played card alone (when choice tile is missing) must fail closed.
    bg_only = View([e for e in v.elements if e.text != "無自覚チャーム"], v.ts)
    assert targets.choice_button(bg_only, 0, 1) is None
    assert targets.choice_button(bg_only, 0, 1, expected_names=["エキサイト+"]) is None

    # Ambiguous extra normal-sized choice tile fails closed for count=1.
    extra_tile = El("tile", (0.315, 0.3115, 0.1648, 0.0927), "祝福", tile_class="card", ref={"kind": "card", "id": 1})
    ambiguous = View([*v.elements, extra_tile], v.ts)
    assert targets.choice_button(ambiguous, 0, 1, expected_names=["無自覚チャーム+"]) is None

    # Unlabeled tile fails closed when expected_names is provided.
    unlabeled = View([
        El("text", (0.2333, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3115, 0.1648, 0.0927), "", tile_class="card"),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "dim"),
    ], 1)
    assert targets.choice_button(unlabeled, 0, 1, expected_names=["無自覚チャーム+"]) is None

    # pick_choice must NOT pop road_choices when choice_button fails closed.
    played = mk("エキサイト+", ["パラメータ+1"])
    other = mk("祝福+", ["パラメータ+2"])
    pre, _ = state((played, other))
    pre.hand = [0, 1]
    key = sim.option_key(pre, 1)
    tapped: list[str] = []

    async def fake_tap(el, desc):
        tapped.append(desc)

    r = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 0),
        tap=fake_tap,
    )
    with pytest.raises(Failed, match="choice row does not match the expected hand"):
        asyncio.run(road.pick_choice(r, v))
    assert tapped == []
    assert r.road_choices == [("copy_hand_bottom", 0, key)]


def test_open_idol_dismisses_orphaned_choice_overlay_or_fails_closed(monkeypatch):
    v_choice = View.parse(_road24_lilja_choice_scene_payload())
    v_battle = View([
        El("text", (0.02, 0.02, 0.2, 0.03), "残りターン"),
        El("button", (0.8, 0.85, 0.15, 0.06), "SKIP"),
    ], 11421)

    monkeypatch.setattr(road, "nap", lambda *_a, **_kw: asyncio.sleep(0))
    monkeypatch.setattr(road, "cut_idol", lambda _r: "葛城リーリヤ")

    # Happy path: orphaned 選択 overlay is dismissed via キャンセル and battle resumes.
    scenes = iter([v_choice, v_battle, v_battle])
    taps: list[str] = []

    async def fake_tap(el, desc):
        taps.append(el.text)

    r = SimpleNamespace(
        scene=lambda *_a, **_kw: asyncio.sleep(0, result=next(scenes)),
        tap=fake_tap,
    )
    out = asyncio.run(road.open_idol(r, "葛城リーリヤ"))
    assert out is v_battle
    assert taps == ["×キャンセル"]

    # Fail-closed path: if キャンセル leaves 選択されていません on screen, raise Failed.
    scenes_stuck = iter([v_choice, v_choice])
    r_stuck = SimpleNamespace(
        scene=lambda *_a, **_kw: asyncio.sleep(0, result=next(scenes_stuck)),
        tap=fake_tap,
    )
    with pytest.raises(Failed, match="missing choice context or unverified choice layout"):
        asyncio.run(road.open_idol(r_stuck, "葛城リーリヤ"))


def _road24_lilja_t6_choice_scene_payload() -> dict:
    """Exact saved scene payload from Idol Road Stage 24 (葛城リーリヤ) T6 選択 copy overlay.

    Battle hand at the bottom is [深呼吸, シュプレヒコール+] while the choice overlay
    displays [シュプレヒコール, 深呼吸] left-to-right.
    """
    return {
        "ms": 340,
        "size": [540, 960],
        "misses": 9,
        "ts": 1798521200.0,
        "elements": [
            {"kind": "button", "box": [0.0, 0.0219, 0.3944, 0.0437], "text": "選択", "score": 0.99, "state": "secondary"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "score": 0.95, "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.875, 0.3556, 0.0625], "text": "決定", "score": 0.95, "state": "dim"},
            {"kind": "text", "box": [0.6648, 0.026, 0.3019, 0.0312], "text": "スルド確認", "score": 0.8},
            {"kind": "text", "box": [0.2296, 0.1729, 0.5444, 0.0271], "text": "スキルカードが選択されていません", "score": 1.0},
            {"kind": "text", "box": [0.3667, 0.4698, 0.1704, 0.0406], "text": "1211", "score": 0.99},
            {"kind": "text", "box": [0.5296, 0.6896, 0.1556, 0.0354], "text": "4931", "score": 0.99},
            {"kind": "tile", "box": [0.3167, 0.3104, 0.1667, 0.0938], "detected": 0.98, "class": "card", "text": "深呼吸", "ref": {"kind": "card", "id": 73}, "score": 0.7},
            {"kind": "tile", "box": [0.2167, 0.6906, 0.2667, 0.1698], "detected": 0.98, "class": "card", "text": "深呼吸", "ref": {"kind": "card", "id": 73}, "score": 0.7},
            {"kind": "tile", "box": [0.3667, 0.4729, 0.2704, 0.1792], "detected": 0.98, "class": "card", "text": "エキサイト", "ref": {"kind": "card", "id": 50}, "score": 0.85},
            {"kind": "tile", "box": [0.113, 0.3104, 0.1648, 0.0938], "detected": 0.98, "class": "card", "text": "シュプレヒコール", "ref": {"kind": "card", "id": 126}, "score": 0.67},
            {"kind": "tile", "box": [0.5185, 0.6917, 0.2667, 0.1688], "detected": 0.98, "class": "card", "text": "シュプレヒコール", "ref": {"kind": "card", "id": 126}, "score": 0.7},
        ],
    }


def test_choice_replays_road24_t6_reordered_overlay_and_hand_order(monkeypatch):
    import json
    from pathlib import Path
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    payload = _road24_lilja_t6_choice_scene_payload()
    saved = Path("/tmp/road24_lilja_paused2_scene.json")
    views = [View.parse(payload)]
    if saved.is_file():
        raw = json.loads(saved.read_text())
        views.append(View.parse(raw.get("payload", raw)))

    for v in views:
        # Battle-hand order [深呼吸, シュプレヒコール+] vs overlay order [シュプレヒコール, 深呼吸].
        hit_call = targets.choice_button(v, 1, 2, expected_names=["深呼吸", "シュプレヒコール+"])
        assert hit_call is not None
        assert hit_call.text == "シュプレヒコール"
        assert hit_call.box == pytest.approx((0.113, 0.3104, 0.1648, 0.0938), abs=1e-4)

        hit_breath = targets.choice_button(v, 0, 2, expected_names=["深呼吸", "シュプレヒコール+"])
        assert hit_breath is not None
        assert hit_breath.text == "深呼吸"
        assert hit_breath.box == pytest.approx((0.3167, 0.3104, 0.1667, 0.0938), abs=1e-4)

        # Already-aligned overlay order [シュプレヒコール+, 深呼吸].
        hit_aligned = targets.choice_button(v, 0, 2, expected_names=["シュプレヒコール+", "深呼吸"])
        assert hit_aligned is not None
        assert hit_aligned.text == "シュプレヒコール"
        assert hit_aligned.box == pytest.approx((0.113, 0.3104, 0.1648, 0.0938), abs=1e-4)

    # End-to-end pick_choice replay with pre.hand in battle-hand order [深呼吸, エキサイト+, シュプレヒコール+].
    breath = mk("深呼吸", ["パラメータ+1"])
    played = mk("エキサイト+", ["パラメータ+1"])
    call = mk("シュプレヒコール+", ["パラメータ+2"])
    pre, _ = state((breath, played, call))
    pre.hand = [0, 1, 2]
    key = sim.option_key(pre, 2)
    tapped: list[tuple[str, tuple[float, ...], str]] = []
    after_select = View([
        El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "primary"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0938), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
    ], 11430)

    async def fake_tap(el, desc):
        tapped.append((el.text, el.box, desc))

    monkeypatch.setattr(road, "nap", lambda *_a, **_kw: asyncio.sleep(0))
    r = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 1),
        tap=fake_tap,
        scene=lambda: asyncio.sleep(0, result=after_select),
    )
    asyncio.run(road.pick_choice(r, views[0]))
    assert len(tapped) == 2
    assert tapped[0][0] == "シュプレヒコール"
    assert tapped[0][1] == pytest.approx((0.113, 0.3104, 0.1648, 0.0938), abs=1e-4)
    assert tapped[1][0] == "決定"
    assert r.road_choices == []


def test_choice_fails_closed_on_ambiguous_base_plus_or_mismatched_reordered_row():
    v = View.parse(_road24_lilja_t6_choice_scene_payload())

    # Mismatched multiset fails closed even with order-independent matching.
    assert targets.choice_button(v, 0, 2, expected_names=["祝福+", "深呼吸"]) is None
    assert targets.choice_button(v, 1, 2, expected_names=["深呼吸", "祝福+"]) is None

    # Unlabelled base vs `+` of the same card is ambiguous and MUST fail closed.
    ambig_plus = View([
        El("text", (0.23, 0.17, 0.54, 0.03), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0938), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
        El("tile", (0.3167, 0.3104, 0.1667, 0.0938), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "dim"),
    ], 1)
    assert targets.choice_button(ambig_plus, 0, 2, expected_names=["シュプレヒコール", "シュプレヒコール+"]) is None
    assert targets.choice_button(ambig_plus, 1, 2, expected_names=["シュプレヒコール", "シュプレヒコール+"]) is None

    # Disambiguated base vs `+` (explicit `+` on left tile) resolves uniquely even when reordered.
    disambig_plus = View([
        El("text", (0.23, 0.17, 0.54, 0.03), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0938), "シュプレヒコール+", tile_class="card", ref={"kind": "card", "id": 126}),
        El("tile", (0.3167, 0.3104, 0.1667, 0.0938), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "dim"),
    ], 1)
    assert targets.choice_button(disambig_plus, 1, 2, expected_names=["シュプレヒコール", "シュプレヒコール+"]) is disambig_plus.elements[1]
    assert targets.choice_button(disambig_plus, 0, 2, expected_names=["シュプレヒコール", "シュプレヒコール+"]) is disambig_plus.elements[2]

    # Identical duplicate cards reordered with a distinct card resolve cleanly.
    dup_reordered = View([
        El("text", (0.23, 0.17, 0.54, 0.03), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0938), "シュプレヒコール", tile_class="card", ref={"kind": "card", "id": 126}),
        El("tile", (0.3167, 0.3104, 0.1667, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        El("tile", (0.5204, 0.3104, 0.1667, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "dim"),
    ], 1)
    assert targets.choice_button(dup_reordered, 1, 3, expected_names=["深呼吸", "シュプレヒコール+", "深呼吸"]) is dup_reordered.elements[1]
    assert targets.choice_button(dup_reordered, 0, 3, expected_names=["深呼吸", "シュプレヒコール+", "深呼吸"]) is dup_reordered.elements[2]
    assert targets.choice_button(dup_reordered, 2, 3, expected_names=["深呼吸", "シュプレヒコール+", "深呼吸"]) is dup_reordered.elements[3]

    # Disabled matched target fails closed.
    disabled_v = View([
        El("text", (0.23, 0.17, 0.54, 0.03), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0938), "シュプレヒコール", state="disabled", tile_class="card", ref={"kind": "card", "id": 126}),
        El("tile", (0.3167, 0.3104, 0.1667, 0.0938), "深呼吸", tile_class="card", ref={"kind": "card", "id": 73}),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "dim"),
    ], 1)
    assert targets.choice_button(disabled_v, 1, 2, expected_names=["深呼吸", "シュプレヒコール+"]) is None


def _road24_lilja_t7_choice_scene_payload() -> dict:
    """Saved Road stage 24 (葛城リーリヤ) T7 action 2 `選択` scene after playing `至高のエンタメ+`."""
    return {
        "ms": 363,
        "size": [540, 960],
        "misses": 6,
        "elements": [
            {"kind": "button", "box": [0.3741, 0.626, 0.2519, 0.0385], "text": "星高の", "score": 0.521, "state": "dim"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "×キャンセル", "score": 0.943, "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.875, 0.3556, 0.0625], "text": "決定", "score": 0.824, "state": "dim"},
            {"kind": "text", "box": [0.663, 0.024, 0.3019, 0.0344], "text": "スカド確認", "score": 0.845},
            {"kind": "text", "box": [0.2296, 0.1719, 0.5444, 0.0292], "text": "スキルカードが選択されていません", "score": 1.0},
            {"kind": "badge", "box": [0.237, 0.3469, 0.0204, 0.0115], "score": 1.0},
            {"kind": "tile", "box": [0.3667, 0.4729, 0.2667, 0.1688], "detected": 0.984, "class": "card", "text": "至高のエンタメ", "ref": {"kind": "card", "id": 231}, "score": 0.71},
            {"kind": "tile", "box": [0.3667, 0.6906, 0.2667, 0.1677], "detected": 0.984, "class": "card", "text": "夏夜に咲く思い出", "ref": {"kind": "card", "id": 416}, "score": 0.819},
            {"kind": "tile", "box": [0.113, 0.3115, 0.1648, 0.0927], "detected": 0.982, "class": "card", "text": "夏夜に咲く思い出", "ref": {"kind": "card", "id": 416}, "score": 0.68},
        ],
        "ts": 1798522060.3875248,
    }


def test_choice_t7_replay_and_transient_settle_retry(monkeypatch):
    import json
    from pathlib import Path
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    views = [View.parse(_road24_lilja_t7_choice_scene_payload())]
    saved = Path("/tmp/road24_lilja_paused3_scene.json")
    if saved.exists():
        raw = json.loads(saved.read_text())
        views.append(View.parse(raw.get("payload", raw)))

    for v in views:
        hit = targets.choice_button(v, 0, 1, expected_names=["夏夜に咲く思い出+"])
        assert hit is not None
        assert hit.text == "夏夜に咲く思い出"
        assert hit.box == pytest.approx((0.113, 0.3115, 0.1648, 0.0927), abs=1e-4)

    # Simulate transient T7 action 2 fade-in where the choice tile is absent on the first frame,
    # then appears on a fresh scene read after `pick_choice` advances `r.tapped_at`.
    settled = views[0]
    transient = View([e for e in settled.elements if not (e.kind == "tile" and e.w < 0.20)], settled.ts - 1.0)
    after_select = View([
        El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
        El("button", (0.5185, 0.875, 0.3556, 0.0625), "決定", "primary"),
        El("tile", (0.113, 0.3115, 0.1648, 0.0927), "夏夜に咲く思い出", tile_class="card", ref={"kind": "card", "id": 416}),
    ], settled.ts + 1.0)

    played = mk("至高のエンタメ+", ["パラメータ+1"])
    memory = mk("夏夜に咲く思い出+", ["パラメータ+2"])
    pre, _ = state((played, memory))
    pre.hand = [0, 1]
    key = sim.option_key(pre, 1)

    tapped: list[tuple[str, tuple[float, ...], str]] = []
    scene_tapped_at: list[float] = []
    queued = [settled, after_select]

    async def fake_tap(el, desc):
        tapped.append((el.text, el.box, desc))

    async def fake_scene():
        scene_tapped_at.append(r.tapped_at)
        return queued.pop(0)

    monkeypatch.setattr(road, "nap", lambda *_a, **_kw: asyncio.sleep(0))
    r = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 0),
        tapped_at=100.0,
        tap=fake_tap,
        scene=fake_scene,
    )
    asyncio.run(road.pick_choice(r, transient))
    assert scene_tapped_at[0] > 100.0
    assert len(tapped) == 2
    assert tapped[0][0] == "夏夜に咲く思い出"
    assert tapped[0][1] == pytest.approx((0.113, 0.3115, 0.1648, 0.0927), abs=1e-4)
    assert tapped[1][0] == "決定"
    assert r.road_choices == []
    assert r.road_tapped == [0]


def test_choice_settle_retry_fails_closed_on_persistent_mismatch_or_closed_overlay(monkeypatch):
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    settled = View.parse(_road24_lilja_t7_choice_scene_payload())
    transient = View([e for e in settled.elements if not (e.kind == "tile" and e.w < 0.20)], settled.ts)
    battle = View([El("button", (0.8, 0.85, 0.15, 0.06), "SKIP")], settled.ts + 1.0)

    played = mk("至高のエンタメ+", ["パラメータ+1"])
    memory = mk("夏夜に咲く思い出+", ["パラメータ+2"])
    pre, _ = state((played, memory))
    pre.hand = [0, 1]
    key = sim.option_key(pre, 1)

    monkeypatch.setattr(road, "nap", lambda *_a, **_kw: asyncio.sleep(0))

    # Persistent unsettled/mismatched overlay exhausts bounded retries and fails closed without popping road_choices.
    calls = 0
    tapped: list[str] = []

    async def fake_tap(el, desc):
        tapped.append(desc)

    async def always_transient():
        nonlocal calls
        calls += 1
        return transient

    r = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 0),
        tapped_at=100.0,
        tap=fake_tap,
        scene=always_transient,
    )
    with pytest.raises(Failed, match="choice row does not match the expected hand"):
        asyncio.run(road.pick_choice(r, transient))
    assert calls == road._CHOICE_SETTLE_RETRIES
    assert tapped == []
    assert r.road_choices == [("copy_hand_bottom", 0, key)]

    # If the overlay disappears mid-retry, stop retrying immediately and fail closed.
    disappear_calls = 0

    async def disappears():
        nonlocal disappear_calls
        disappear_calls += 1
        return battle

    r2 = SimpleNamespace(
        road_choices=[("copy_hand_bottom", 0, key)],
        road_pre=(pre, 0),
        tapped_at=100.0,
        tap=fake_tap,
        scene=disappears,
    )
    with pytest.raises(Failed, match="choice row does not match the expected hand"):
        asyncio.run(road.pick_choice(r2, transient))
    assert disappear_calls == 1
    assert tapped == []
    assert r2.road_choices == [("copy_hand_bottom", 0, key)]
