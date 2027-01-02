"""Waves 76U–77G hermetic saved-pause regression replays.

Pins trimmed detector payloads from live pauses 14, 15, 16, 17, 18, 23, 24, and 25
in `fixtures/pauses/scenes.json` without touching `/tmp/` or `/media/gakumas/data`.
"""
from __future__ import annotations

from dataclasses import replace
from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import account_guard, produce, training
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View
from tests.agent.pause_replay import Noise, fuzz_scene, pause

SEEDS = range(16)
READS = [None, *SEEDS]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch, no_masterdata_snapping):
    monkeypatch.setenv("GK_DATA", str(tmp_path))


def reread(view: View, seed: int | None, noise: Noise) -> View:
    return view if seed is None else fuzz_scene(view, Random(seed), noise)


def relabel(view: View, changes: dict[str, str]) -> View:
    assert changes.keys() <= {e.text for e in view.elements}
    return replace(view, elements=[replace(e, text=changes.get(e.text, e.text)) for e in view.elements])


def _synthetic_overflow_frame(view: View, checked_rows: tuple[int, ...]) -> np.ndarray:
    """Build a synthetic 960x540 BGR frame with orange checkboxes aligned to modal tiles."""
    frame = np.full((960, 540, 3), (235, 245, 250), dtype=np.uint8)
    confirm = view.find("残す")
    assert confirm is not None
    wide_btn = next(e for e in view.all("button") if e.box[2] > 0.7 and "体力回復" in e.text)
    bx, _by, bw, _bh = wide_btn.box
    cb_x = int(round((bx + bw * 0.94) * 540))
    confirm_y = confirm.box[1]
    modal_tiles = sorted(
        (t for t in view.all("tile") if t.tile_class == "drink" and t.cy < confirm_y),
        key=lambda t: t.cy,
    )
    assert len(modal_tiles) == 3
    for idx in checked_rows:
        cy = int(round(modal_tiles[idx].cy * 960))
        frame[cy - 12:cy + 12, cb_x - 12:cb_x + 12] = (55, 146, 253)  # BGR orange
    return frame


def _assert_guards_allow(view: View, report: dict, state: produce.ProduceState, expected_cap: str) -> None:
    tap = report["planned_tap"]
    assert tap is not None
    guard = ProduceGuard()
    assert not guard.classify(view).dangerous
    assert guard.check_tap(view, tap["label"], tap.get("reason", ""))["decision"] == "allow"
    tap_el = next(
        e for e in view.elements
        if e.text == tap["label"] and abs(e.cx - tap["point"][0]) < 1e-3 and abs(e.cy - tap["point"][1]) < 1e-3
    )
    cap = account_guard.capability_for(report, state)
    lease = account_guard.lease_for(state, report["screen"])
    assert cap == {"kind": expected_cap} and lease == "in_produce"
    ag = account_guard.authorize(view, tap_el, list(tap["point"]), None, cap, lease)
    assert ag["allowed"] is True, ag


def _live14_state() -> produce.ProduceState:
    offer_deck = ["笑顔の基本+", "笑顔の基本", "手拍子+", "思い出し笑い"]
    return produce.ProduceState(
        "live14-replay",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=2,
        p_points=100,
        deck=[*offer_deck, "励まし"],
        history=[
            {
                "ts": 100.0,
                "step": 127,
                "week": 2,
                "screen": "card_pick",
                "dry_run": False,
                "offer_deck": list(offer_deck),
                "recommendation": {"action": "confirm_card", "pick": "励まし"},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
            },
            {
                "ts": 101.0,
                "step": 128,
                "week": 2,
                "screen": "popup_reward",
                "dry_run": False,
                "recommendation": {
                    "action": "wait_reward_transition",
                    "cues": ["pitem_popup"],
                    "reason": "passive P-item trigger toast",
                },
                "planned_tap": None,
            },
        ],
    )


@pytest.mark.parametrize("seed", READS)
def test_live14_wave76u_class_card_receipt_icon_header(seed):
    """Wave 76U: icon-noisy `授業 三` header + `因 励まし` banner dismisses confirmed card receipt."""
    noise = Noise(optional=("の詞子", "好印"), swap=("審查基准 300",), dy=0.005)
    view = reread(pause("live_14", ts=105.0), seed, noise)
    state = _live14_state()
    report = produce.scout_scene(view, state)
    assert report["screen"] == "popup_reward"
    assert report["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "励まし",
    }
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "因 励まし"
    assert state.deck.count("励まし") == 1
    assert produce._anchored_tap(view, tap)
    _assert_guards_allow(view, report, state, "advance_reward")


def test_live14_wave76u_fail_closed_negatives():
    """Wave 76U negatives: clause headers, unconfirmed history, and follow controls must fail closed."""
    base = pause("live_14", ts=105.0)

    bad_header = relabel(base, {"授業 三": "授業 終了"})
    assert produce.scout_scene(bad_header, _live14_state())["planned_tap"] is None

    unconfirmed = _live14_state()
    unconfirmed.history = []
    assert produce.scout_scene(base, unconfirmed)["planned_tap"] is None

    with_follow = replace(
        base,
        elements=[*base.elements, El("button", (0.52, 0.88, 0.35, 0.06), "フォローする", state="primary")],
    )
    assert produce.scout_scene(with_follow, _live14_state())["planned_tap"] is None
    with pytest.raises(GuardBlocked) as blocked:
        ProduceGuard().check_tap(with_follow, "フォローする")
    assert blocked.value.category == "rental_follow"


def _live15_state() -> produce.ProduceState:
    return produce.ProduceState(
        "live15-replay",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=9,
        p_points=430,
        tokubetsu_pending_confirm=("exit_scored", 99.0, 430),
        history=[
            {
                "ts": 99.0,
                "step": 220,
                "week": 9,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {
                    "best": {"kind": "exit", "reason": "no positive training gain", "scored": True},
                    "options": [],
                },
                "planned_tap": {"label": "×終了", "point": [0.8926, 0.84795]},
                "training": {"deals": 16, "budget": 430, "visible": ["オトメゴコロ+"], "candidates": []},
            },
        ],
    )


@pytest.mark.parametrize("seed", READS)
def test_live15_wave76v_blurred_exit_confirm_ppoints(seed):
    """Wave 76V: blurred top-HUD P-point misread (630 vs 430) on `特別指導終了確認` still confirms exit."""
    noise = Noise(optional=("まだカスタマイズ可能なスキルカードがあります",), dy=0.005)
    view = reread(pause("live_15", ts=102.0), seed, noise)
    state = _live15_state()
    cs = produce.parse_consult_screen(view)
    assert cs.is_exit_confirm and cs.p_points == 630
    assert training.exit_confirm_balance_ok(view, cs, 430)
    report = produce.scout_scene(view, state)
    assert report["screen"] == "consult"
    assert report["recommendation"]["best"]["kind"] == "confirm_exit"
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "終了する"
    assert state.p_points == 430
    assert produce._anchored_tap(view, tap)
    _assert_guards_allow(view, report, state, "exit_visit")


def test_live15_wave76v_fail_closed_negatives():
    """Wave 76V negatives: explicit Pポイント text, in-modal/button balance, and unrequested exit fail closed."""
    base = pause("live_15", ts=102.0)

    explicit = relabel(base, {"630": "所持Pポイント 630"})
    assert not training.exit_confirm_balance_ok(explicit, produce.parse_consult_screen(explicit), 430)
    assert produce.scout_scene(explicit, _live15_state())["planned_tap"] is None

    in_modal = replace(
        base,
        elements=[
            replace(e, box=(0.5278, 0.76, 0.0704, 0.02)) if e.text == "630" else e
            for e in base.elements
        ],
    )
    assert not training.exit_confirm_balance_ok(
        in_modal,
        replace(produce.parse_consult_screen(in_modal), p_points=630),
        430,
    )

    btn_hud = replace(
        base,
        elements=[
            replace(e, kind="button", state="secondary") if e.text == "630" else e
            for e in base.elements
        ],
    )
    assert not training.exit_confirm_balance_ok(btn_hud, produce.parse_consult_screen(btn_hud), 430)
    assert produce.scout_scene(btn_hud, _live15_state())["planned_tap"] is None

    unrequested = _live15_state()
    unrequested.tokubetsu_pending_confirm = None
    assert produce.scout_scene(base, unrequested)["planned_tap"] is None


def _live16_state() -> produce.ProduceState:
    return produce.ProduceState(
        "live16-replay",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=17,
        p_points=595,
        deck=["笑顔の基本+", "開花+", "冒険心+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        history=[
            {
                "ts": 200.0,
                "step": 269,
                "week": 17,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "confirm_exchange",
                        "item_kind": "buy_card",
                        "target": "冒険心+",
                        "slot": [8, 4],
                        "price": 110,
                    },
                    "options": [],
                },
                "planned_tap": {"label": "交換", "point": [0.69815, 0.90625]},
            },
            {
                "ts": 201.0,
                "step": 270,
                "week": 17,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {"action": "wait_shop_transition"},
                "planned_tap": None,
            },
        ],
    )


@pytest.mark.parametrize("seed", READS)
def test_live16_wave76w_consult_card_popup_dismiss(seed):
    """Wave 76W: W17 `相談` `card_popup` (`+ 冒険心+`) promotes and dismisses receipt cleanly."""
    noise = Noise(optional=("SALE",), swap=("審查基准 950",), dy=0.005)
    view = reread(pause("live_16", ts=205.0), seed, noise)
    info = produce.inspect_produce_screen(view)
    assert info.kind == "consult"
    assert "card_receipt" in info.cues
    assert info.acquired_card is None
    assert not info.danger.dangerous

    state = _live16_state()
    report = produce.scout_scene(view, state)
    assert report["screen"] == "popup_reward"
    assert report["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "冒険心+",
    }
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "+ 冒険心+"
    assert state.deck.count("冒険心+") == 1
    assert produce._anchored_tap(view, tap)
    _assert_guards_allow(view, report, state, "advance_reward")


def test_live16_wave76w_fail_closed_negatives():
    """Wave 76W negatives: unverified shop state and jewel/purchase cues must fail closed."""
    base = pause("live_16", ts=205.0)
    unverified = _live16_state()
    unverified.history = []
    rep = produce.scout_scene(base, unverified)
    assert rep["recommendation"]["action"] == "wait_shop"
    assert rep["planned_tap"] is None

    jewel = replace(
        base,
        elements=[*base.elements, El("text", (0.2, 0.5, 0.4, 0.03), "ジュエルを50消費して購入")],
    )
    assert produce.inspect_produce_screen(jewel).danger.dangerous
    assert produce.scout_scene(jewel, _live16_state())["planned_tap"] is None


def _live17_state() -> produce.ProduceState:
    return produce.ProduceState(
        "live17-replay",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=17,
        p_points=385,
        deck=["笑顔の基本+", "開花+", "リスタート+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        history=[
            {
                "ts": 300.0,
                "step": 13,
                "week": 17,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {
                    "best": {
                        "kind": "confirm_exchange",
                        "item_kind": "buy_card",
                        "target": "リスタート+",
                        "slot": [4, 4],
                        "price": 100,
                    },
                    "options": [],
                },
                "planned_tap": {"label": "交換", "point": [0.69815, 0.90625]},
            },
            {
                "ts": 301.0,
                "step": 14,
                "week": 17,
                "screen": "consult",
                "dry_run": False,
                "recommendation": {"action": "wait_shop_transition"},
                "planned_tap": None,
            },
        ],
    )


@pytest.mark.parametrize("seed", READS)
def test_live17_wave76x_cross_kind_tile_reveal_dismiss(seed):
    """Wave 76X: cross-kind `drink` ref on glowing `class='card'` reveal tile still dismisses `リスタート+`."""
    noise = Noise(optional=("SALE", "あと1回"), swap=("審查基準 950",), dy=0.005)
    view = reread(pause("live_17", ts=305.0), seed, noise)
    matched = produce._consult_card_receipt_layout(view, expected_name="リスタート+")
    assert matched is not None
    assert (matched[0].text, matched[1]) == ("リスタート+", "リスタート+")

    state = _live17_state()
    report = produce.scout_scene(view, state)
    assert report["screen"] == "popup_reward"
    assert report["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "リスタート+",
    }
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "リスタート+"
    assert state.deck.count("リスタート+") == 1
    assert produce._anchored_tap(view, tap)
    _assert_guards_allow(view, report, state, "advance_reward")


def test_live17_wave76x_fail_closed_negatives():
    """Wave 76X negatives: same-kind wrong card, no-ref label, and unverified history fail closed."""
    base = pause("live_17", ts=305.0)

    same_kind_wrong = replace(
        base,
        elements=[
            replace(e, text="冒険心", ref={"kind": "card", "id": 181})
            if e.kind == "tile" and e.text == "ルイボスティ一"
            else e
            for e in base.elements
        ],
    )
    assert produce._consult_card_receipt_layout(same_kind_wrong, expected_name="リスタート+") is None
    assert produce._consult_purchase_receipt(same_kind_wrong, _live17_state()) is None

    no_ref = replace(
        base,
        elements=[
            replace(e, ref=None) if e.kind == "tile" and e.text == "ルイボスティ一" else e
            for e in base.elements
        ],
    )
    assert produce._consult_card_receipt_layout(no_ref, expected_name="リスタート+") is None
    assert produce._consult_purchase_receipt(no_ref, _live17_state()) is None

    unverified = _live17_state()
    unverified.history = []
    rep = produce.scout_scene(base, unverified)
    assert rep["recommendation"]["action"] == "wait_shop"
    assert rep["planned_tap"] is None


@pytest.mark.parametrize("seed", READS)
def test_live18_wave76z_lesson_clear_dial_not_hp_shadow(seed):
    """Wave 76Z: standalone `CLEARまで` resolves enclosing `60` dial, never trailing HP `32`."""
    noise = Noise(optional=("止められない想い",), dy=0.004)
    view = reread(pause("live_18", ts=400.0), seed, noise)
    hud = produce.parse_battle_hud(view)
    assert hud["is_lesson_cue"] is True
    assert hud["turns_left"] == 8
    assert hud["clear_score"] == 60.0

    info = produce.inspect_produce_screen(view)
    assert info.kind == "lesson_or_exam"
    assert info.lesson_clear_target == 60.0


def test_live18_wave76z_missing_dial_fails_closed_without_hp_grab():
    """Wave 76Z negative: removing the `60` dial never falls back to trailing HP `32`."""
    base = pause("live_18", ts=400.0)
    no_dial = replace(base, elements=[e for e in base.elements if not (e.kind == "button" and e.text == "60")])
    hud = produce.parse_battle_hud(no_dial)
    assert hud["clear_score"] is None
    assert produce.inspect_produce_screen(no_dial).lesson_clear_target is None


def _overflow_state(run_id: str) -> produce.ProduceState:
    return produce.ProduceState(
        run_id,
        scenario="初",
        difficulty="legend",
        idol="藤田ことね【ガラクタロード】",
        plan="ロジック",
        week=14,
        drinks=["センブリソーダ", "ミックススムージー", "初星スペシャル青汁"],
    )


@pytest.mark.parametrize("seed", READS)
def test_live23_wave77e_5row_clipped_sliver_drop_visible(seed, monkeypatch):
    """Wave 77E: 5-row clipped `D` sliver reconstructs 4 rows and swaps visible Row 1 (`センブリソーダ`)."""
    noise = Noise(optional=("Ｐドリンク所持数が上限に達しています。",), dy=0.002)
    view = reread(pause("live_23", ts=500.0), seed, noise)
    raw_dp = produce.parse_drink_offers(view)
    assert len(raw_dp.overflow_rows) == 5

    desired = ("特製ハツボシエキス", "ミックススムージー", "初星スペシャル青汁")
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=desired)],
    )
    frame = _synthetic_overflow_frame(view, checked_rows=(1, 2))
    state = _overflow_state("live23-replay")
    report = produce.scout_scene(view, state, training_frame=frame)
    assert report["screen"] == "drink_pick"
    assert report["recommendation"]["action"] == "select_overflow_drink"
    assert report["recommendation"]["pick"] == "センブリソーダ"
    assert report["recommendation"]["deselect"] is True
    tap = report["planned_tap"]
    assert tap is not None and tap["overflow_row"] == 1
    assert produce._anchored_tap(view, tap)
    assert ProduceGuard().check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"


def test_live23_wave77e_multi_step_confirm_and_fail_closed(monkeypatch):
    """Wave 77E: Steps 2-3 complete via pigeonhole deduction; missing frame or bad inventory fails closed."""
    base = pause("live_23", ts=500.0)
    desired = ("特製ハツボシエキス", "ミックススムージー", "初星スペシャル青汁")
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=desired)],
    )

    # Step 2: Row 1 unchecked -> `あと1個選択` + dim `残す`, selects Row 0 (`特製ハツボシエキス`).
    v2_re = relabel(base, {"あと0個選択": "あと1個選択"})
    v2 = replace(
        v2_re,
        elements=[replace(e, state="dim") if e.text == "残す" else e for e in v2_re.elements],
    )
    rep2 = produce.scout_scene(v2, _overflow_state("live23-step2"), training_frame=_synthetic_overflow_frame(v2, (2,)))
    assert rep2["recommendation"]["action"] == "select_overflow_drink"
    assert rep2["recommendation"]["pick"] == "特製ハツボシエキス"
    assert rep2["recommendation"]["deselect"] is False
    assert produce._anchored_tap(v2, rep2["planned_tap"])

    # Step 3: Row 0 & Row 2 checked (+ clipped Row 3) -> confirms `残す` with both guards allowing.
    st3 = _overflow_state("live23-step3")
    rep3 = produce.scout_scene(base, st3, training_frame=_synthetic_overflow_frame(base, (0, 2)))
    assert rep3["recommendation"]["action"] == "confirm_overflow"
    tap3 = rep3["planned_tap"]
    assert tap3 is not None and tap3["label"] == "残す"
    assert produce._anchored_tap(base, tap3)
    _assert_guards_allow(base, rep3, st3, "confirm_offer")

    # Negatives: missing frame and wrong inventory length stay strictly fail-closed.
    assert produce.scout_scene(base, _overflow_state("live23-noframe"), training_frame=None)["planned_tap"] is None
    short_inv = _overflow_state("live23-short")
    short_inv.drinks = ["センブリソーダ", "ミックススムージー"]
    assert produce.scout_scene(base, short_inv, training_frame=_synthetic_overflow_frame(base, (1, 2)))["planned_tap"] is None


@pytest.mark.parametrize("seed", READS)
def test_live24_wave77f_bounded_scroll_for_clipped_row3(seed, monkeypatch):
    """Wave 77F: dropping clipped Row 3 (`初星スペシャル青汁`) emits bounded anchor-relative scroll down."""
    noise = Noise(optional=("Ｐドリンク所持数が上限に達しています。",), dy=0.002)
    view = reread(pause("live_24", ts=600.0), seed, noise)
    desired = ("特製ハツボシエキス", "センブリソーダ", "ミックススムージー")
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=desired)],
    )
    frame = _synthetic_overflow_frame(view, checked_rows=(1, 2))
    state = _overflow_state("live24-replay")
    report = produce.scout_scene(view, state, training_frame=frame)
    assert report["screen"] == "drink_pick"
    assert report["recommendation"]["action"] == "scroll_overflow_drinks"
    assert report["recommendation"]["direction"] == "down"
    assert report["recommendation"]["target"] == "初星スペシャル青汁"
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "手持ちのドリンク"
    assert tap["drag_to"] is not None
    assert tap["point"][0] == tap["drag_to"][0]
    assert tap["point"][1] > tap["drag_to"][1]
    assert account_guard.capability_for(report, state) == {"kind": "select_offer"}
    assert ProduceGuard().check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"


def test_live24_wave77f_scroll_cap_fails_closed(monkeypatch):
    """Wave 77F negative: after exhausting bounded scroll cap, fails closed without tapping Row 3."""
    view = pause("live_24", ts=600.0)
    desired = ("特製ハツボシエキス", "センブリソーダ", "ミックススムージー")
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_drink_picks",
        lambda *a, **kw: [SimpleNamespace(resulting_drinks=desired)],
    )
    frame = _synthetic_overflow_frame(view, checked_rows=(1, 2))
    state = _overflow_state("live24-cap")
    for attempt in range(produce.OVERFLOW_DRINK_MAX_CONSECUTIVE_SCROLLS):
        rep = produce.scout_scene(view, state, training_frame=frame)
        assert rep["recommendation"]["action"] == "scroll_overflow_drinks", attempt
        assert rep["recommendation"]["scroll"] == attempt + 1
    stuck = produce.scout_scene(view, state, training_frame=frame)
    assert stuck["recommendation"]["action"] == "wait_drink"
    assert stuck["planned_tap"] is None


def _live25_confirmed_retry_state() -> produce.ProduceState:
    return produce.ProduceState(
        "live25-replay",
        scenario="初",
        difficulty="legend",
        idol="藤田ことね【ガラクタロード】",
        plan="ロジック",
        week=18,
        total_weeks=18,
        prior_history=[
            {
                "ts": 690.0,
                "step": 118,
                "week": 18,
                "screen": "lesson_or_exam",
                "dry_run": False,
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
            },
            {
                "ts": 700.0,
                "step": 119,
                "week": 18,
                "screen": "exam_ranking",
                "dry_run": False,
                "recommendation": {"action": "retry_final", "payment": {"currency": "retry_allowance", "amount": 1}},
                "planned_tap": {"label": "再挑戦", "point": [0.16, 0.88], "final_retry": True},
            },
            {
                "ts": 701.0,
                "step": 120,
                "week": 18,
                "screen": "setup_modal",
                "dry_run": False,
                "recommendation": {"action": "confirm_final_ticket"},
                "planned_tap": {"label": "決定", "point": [0.70, 0.91], "final_retry": True},
            },
            {
                "ts": 702.0,
                "step": 121,
                "week": 18,
                "screen": "exam_ranking",
                "dry_run": False,
                "recommendation": {"action": "wait_exam_transition"},
                "planned_tap": None,
            },
        ],
    )


@pytest.mark.parametrize("seed", READS)
def test_live25_wave77g_post_retry_w18_turn1_turns_and_entry(seed):
    """Wave 77G: standalone `残りターン` resolves `12` (not `4th`), and confirmed final retry verifies entry."""
    noise = Noise(optional=("5%", "2タ"), dy=0.004)
    view = reread(pause("live_25", ts=710.0), seed, noise)
    hud = produce.parse_battle_hud(view)
    assert hud["turns_left"] == 12
    assert hud["is_lesson_cue"] is False

    info = produce.inspect_produce_screen(view)
    assert info.kind == "lesson_or_exam"
    assert not info.danger.dangerous

    state = _live25_confirmed_retry_state()
    pending = produce._pending_campaign_battle_entry(state, include_current_history=True)
    assert pending is not None
    assert pending["kind"] == "exam"
    assert pending["exam_kind"] == "final"
    assert pending["final_retry"] is True
    assert not produce._has_cleared_final_exam(state)
    verified = produce._verify_pending_campaign_battle_entry(view, state, guard=ProduceGuard())
    assert verified is not None and verified["exam_kind"] == "final"


def test_live25_wave77g_fail_closed_negatives():
    """Wave 77G negatives: missing dial never grabs `4th`; unconfirmed or kept finals fail closed."""
    base = pause("live_25", ts=710.0)
    no_dial = replace(base, elements=[e for e in base.elements if not (e.kind == "text" and e.text == "12")])
    assert produce.parse_battle_hud(no_dial)["turns_left"] is None

    unconfirmed = _live25_confirmed_retry_state()
    unconfirmed.prior_history = unconfirmed.prior_history[:2]  # retry_final without confirm_final_ticket
    assert produce._pending_campaign_battle_entry(unconfirmed, include_current_history=True) is None

    kept = _live25_confirmed_retry_state()
    kept.prior_history = [
        kept.prior_history[0],
        {
            "ts": 700.0,
            "step": 119,
            "week": 18,
            "screen": "exam_ranking",
            "dry_run": False,
            "recommendation": {"action": "keep_final"},
            "planned_tap": {"label": "次へ", "point": [0.5, 0.89]},
        },
    ]
    assert produce._pending_campaign_battle_entry(kept, include_current_history=True) is None
