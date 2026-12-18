"""Wave 15B offline regression tests: custom lift OCR, drink tile conflict, Legend Logic/Anomaly starter decks."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from gk.agent import battle_targets, produce, road, trained_hand
from gk.agent.scene import El, View
from gk.config import CONFIG
from gk.exam import sim


# ── Helpers for synthetic tooltip frames ───────────────────────────────────────

def _tooltip_frame(panel: tuple[int, int, int, int], w: int = 540, h: int = 960) -> np.ndarray:
    """Build a synthetic BGR frame whose `battle_targets.tooltip(frame)` detects `panel`."""
    frame = np.full((h, w, 3), 80, np.uint8)
    left, top, pw, ph = panel
    frame[top:top + ph, left:left + pw] = 245
    return frame


def _el_from_box(kind: str, text: str, box: tuple[float, float, float, float], state: str = "") -> El:
    return El(kind=kind, box=box, text=text, state=state)


def _master_add_record() -> dict:
    return {
        "effects": [
            {
                "kind": "add",
                "to": "手札をすべてレッスン中強化",
                "after": "スキルカード使用数追加+1",
            }
        ],
        "source": "master",
        "picks": ["スキルカード強化追加"],
        "pick_counts": [0, 1],
    }


# ── 1. Wave 14C lift OCR fixtures (5/5) ───────────────────────────────────────

_WAVE14C_LIFT_CASES = [
    # T3 (1797553291604047684): 存在感++ with blue '+' in-battle growth (集中+6) and 'M' flame icon glyph
    (
        "T3_sonzaikan_plus_plus_M_icon",
        "存在感+",
        107.514,
        (71, 438, 398, 190),
        [
            _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
            _el_from_box("text", "存在感++", (0.4074, 0.4635, 0.1852, 0.0292)),
            _el_from_box("text", "Mental", (0.4574, 0.4927, 0.0852, 0.0177)),
            _el_from_box("text", "好調消費1ターン", (0.2222, 0.5177, 0.2611, 0.025)),
            _el_from_box("text", "M", (0.2407, 0.551, 0.0407, 0.0156)),
            _el_from_box("text", "集中+6", (0.2889, 0.5458, 0.1204, 0.026)),
            _el_from_box("text", "スキルカード使用数追加+1", (0.2296, 0.576, 0.4796, 0.0208)),
            _el_from_box("text", "手札をすベて試験・ステージ中強化", (0.187, 0.6031, 0.6463, 0.024)),
            _el_from_box("text", "存在感++", (0.1352, 0.8396, 0.1278, 0.0219)),
            _el_from_box("text", "SELECT", (0.1352, 0.874, 0.1204, 0.0219)),
        ],
    ),
    # T4 (1797553372771650988): シュプレヒコール+ with cost badge '2' in title band
    (
        "T4_sprechchor_cost_badge_2",
        "シュプレヒコール+",
        269.487,
        (71, 411, 398, 217),
        [
            _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
            _el_from_box("text", "シュプレヒコール+", (0.3222, 0.4375, 0.3593, 0.0271)),
            _el_from_box("text", "2", (0.8204, 0.4406, 0.0167, 0.0115)),
            _el_from_box("text", "Active", (0.4611, 0.4646, 0.0796, 0.0177)),
            _el_from_box("text", "集中消費2", (0.2241, 0.4896, 0.163, 0.025)),
            _el_from_box("text", "スコア+6", (0.2222, 0.5198, 0.1537, 0.0219)),
            _el_from_box("text", "好調3ターン", (0.2315, 0.5458, 0.2519, 0.025)),
            _el_from_box("text", "スキルカード使用数追加+1", (0.2278, 0.575, 0.4796, 0.0208)),
            _el_from_box("text", "手札をすべて", (0.1907, 0.6052, 0.2481, 0.0208)),
            _el_from_box("text", "試験・ステージ中強化", (0.4259, 0.6031, 0.4074, 0.024)),
            _el_from_box("text", "シュプレヒコール+", (0.3722, 0.8406, 0.2556, 0.0208)),
            _el_from_box("text", "SELECT", (0.4352, 0.8698, 0.1259, 0.025)),
        ],
    ),
    # T8 (1797555087709999959): 存在感+ with 'M' flame icon glyph next to '集中+5'
    (
        "T8_sonzaikan_M_icon",
        "存在感+",
        454.491,
        (71, 438, 398, 190),
        [
            _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
            _el_from_box("text", "存在感+", (0.4167, 0.4594, 0.163, 0.0354)),
            _el_from_box("text", "Mental", (0.4574, 0.4927, 0.0852, 0.0177)),
            _el_from_box("text", "好調消費1ターン", (0.2222, 0.5177, 0.2611, 0.025)),
            _el_from_box("text", "M", (0.2444, 0.5531, 0.0333, 0.0125)),
            _el_from_box("text", "集中+5", (0.287, 0.5458, 0.1222, 0.026)),
            _el_from_box("text", "スキルカード使用数追加+1", (0.2278, 0.575, 0.4796, 0.0208)),
            _el_from_box("text", "手札をすべて", (0.1907, 0.6052, 0.2463, 0.0208)),
            _el_from_box("text", "試験・ステージ中強化", (0.4278, 0.6031, 0.4056, 0.024)),
            _el_from_box("text", "存在感+", (0.7778, 0.8396, 0.1278, 0.0219)),
            _el_from_box("text", "SELECT", (0.7778, 0.874, 0.1204, 0.0219)),
        ],
    ),
    # T11 (1797555223964722767): シュプレヒコール+ with cost badge '2' in title band
    (
        "T11_sprechchor_cost_badge_2",
        "シュプレヒコール+",
        432.0,
        (71, 411, 398, 217),
        [
            _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
            _el_from_box("text", "シュプレヒコール+", (0.3222, 0.4365, 0.3574, 0.0271)),
            _el_from_box("text", "2", (0.8185, 0.4396, 0.0222, 0.0177)),
            _el_from_box("text", "Active", (0.4611, 0.4646, 0.0796, 0.0177)),
            _el_from_box("text", "集中消費2", (0.2241, 0.4896, 0.163, 0.025)),
            _el_from_box("text", "スコア+6", (0.2222, 0.5198, 0.1537, 0.0219)),
            _el_from_box("text", "好調3ターン", (0.2796, 0.5458, 0.2037, 0.025)),
            _el_from_box("text", "スキルカード使用数追加+1", (0.2315, 0.575, 0.4759, 0.0208)),
            _el_from_box("text", "手札をすベて  試験・ステージ中強化", (0.1889, 0.6031, 0.6444, 0.024)),
            _el_from_box("text", "シュプレヒコール+", (0.6722, 0.8406, 0.2556, 0.0208)),
            _el_from_box("text", "SELECT", (0.7352, 0.8698, 0.1259, 0.025)),
        ],
    ),
    # T12 (1797555273479220359): シュプレヒコール+ with cost badge '2' in title band
    (
        "T12_sprechchor_cost_badge_2",
        "シュプレヒコール+",
        324.486,
        (71, 411, 398, 217),
        [
            _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
            _el_from_box("text", "シュプレヒコール+", (0.3222, 0.4365, 0.3574, 0.0281)),
            _el_from_box("text", "2", (0.8148, 0.4385, 0.0296, 0.0198)),
            _el_from_box("text", "Active", (0.4611, 0.4646, 0.0796, 0.0177)),
            _el_from_box("text", "集中消費2", (0.2241, 0.4896, 0.163, 0.025)),
            _el_from_box("text", "スコア+6", (0.2204, 0.5198, 0.1556, 0.0219)),
            _el_from_box("text", "好調3ターン", (0.2333, 0.5458, 0.25, 0.025)),
            _el_from_box("text", "スキルカード使用数追加+1", (0.2278, 0.575, 0.4796, 0.0208)),
            _el_from_box("text", "手札をすベて  試験・ステージ中強化", (0.1889, 0.6031, 0.6444, 0.024)),
            _el_from_box("text", "シュプレヒコール+", (0.487, 0.8375, 0.2574, 0.025)),
            _el_from_box("text", "SELECT", (0.5481, 0.8646, 0.1278, 0.026)),
        ],
    ),
]


@pytest.mark.parametrize("case_id,name,slot_x,panel,elements", _WAVE14C_LIFT_CASES, ids=[c[0] for c in _WAVE14C_LIFT_CASES])
def test_wave14c_lift_fixtures_parse_and_match(monkeypatch, case_id, name, slot_x, panel, elements):
    """All 5 saved Wave 14C lift OCR cases parse cleanly and match their master custom record."""
    frame = _tooltip_frame(panel)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _: panel)
    monkeypatch.setattr(battle_targets, "selected_card", lambda *_: True)
    view = View(list(elements), 1.0)
    assert trained_hand.preview_copy(frame, view, slot_x, name, _master_add_record()) is True


def test_lift_title_and_buff_gain_mismatch_guards(monkeypatch):
    """Corner cost-badge filtering and marked buff-gain matching must preserve real mismatch guards."""
    panel = (71, 411, 398, 217)
    frame = _tooltip_frame(panel)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _: panel)
    monkeypatch.setattr(battle_targets, "selected_card", lambda *_: True)
    rec = _master_add_record()

    # Wrong title in title band is still rejected even when corner cost badge is present.
    wrong_title_view = View([
        _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
        _el_from_box("text", "エキサイト+", (0.3222, 0.4375, 0.3593, 0.0271)),
        _el_from_box("text", "2", (0.8204, 0.4406, 0.0167, 0.0115)),
        _el_from_box("text", "集中消費2", (0.2241, 0.4896, 0.163, 0.025)),
        _el_from_box("text", "スコア+6", (0.2222, 0.5198, 0.1537, 0.0219)),
        _el_from_box("text", "好調3ターン", (0.2315, 0.5458, 0.2519, 0.025)),
        _el_from_box("text", "スキルカード使用数追加+1", (0.2278, 0.575, 0.4796, 0.0208)),
        _el_from_box("text", "手札をすべて試験・ステージ中強化", (0.1889, 0.6031, 0.6444, 0.024)),
    ], 1.0)
    assert trained_hand.preview_copy(frame, wrong_title_view, 270.0, "シュプレヒコール+", rec) is None

    # Centered extra digit in title band is NOT stripped as a corner cost badge.
    centered_digit_view = View([
        _el_from_box("button", "SKIP", (0.8704, 0.5813, 0.1037, 0.0583), state="secondary"),
        _el_from_box("text", "シュプレヒコール+", (0.3222, 0.4375, 0.3593, 0.0271)),
        _el_from_box("text", "2", (0.50, 0.4406, 0.02, 0.015)),
        _el_from_box("text", "集中消費2", (0.2241, 0.4896, 0.163, 0.025)),
        _el_from_box("text", "スコア+6", (0.2222, 0.5198, 0.1537, 0.0219)),
        _el_from_box("text", "好調3ターン", (0.2315, 0.5458, 0.2519, 0.025)),
        _el_from_box("text", "スキルカード使用数追加+1", (0.2278, 0.575, 0.4796, 0.0208)),
        _el_from_box("text", "手札をすべて試験・ステージ中強化", (0.1889, 0.6031, 0.6444, 0.024)),
    ], 1.0)
    assert trained_hand.preview_copy(frame, centered_digit_view, 270.0, "シュプレヒコール+", rec) is None

    # Buff-gain growth requires strictly higher value AND marked '++' title.
    assert trained_hand.battle_buff_gain(
        "存在感+", rec, "好調消費1ターン集中+6スキルカード使用数追加+1手札をすべて試験・ステージ中強化"
    ) == 6
    assert trained_hand.battle_buff_gain(
        "存在感+", rec, "好調消費1ターン集中+4スキルカード使用数追加+1手札をすべて試験・ステージ中強化"
    ) is None
    assert trained_hand.battle_buff_gain(
        "存在感+", rec, "好調消費2ターン集中+6スキルカード使用数追加+1手札をすべて試験・ステージ中強化"
    ) is None


# ── 2. Drink-bar icons vs tiles conflict arbitration ──────────────────────────

def _make_mirror(*drinks: str) -> road.Mirror:
    m = road.Mirror(
        ["表情の基本", "目線の基本", "ラブリーウインク", "目線の基本", "ポーズの基本"],
        [10.0] * 6,
        30,
        road.load_cards(),
        drinks=list(drinks),
    )
    m.s.turn = 2
    m.sync_hand(["表情の基本"])
    return m


def _make_tile(name: str, px: int, py: int, size: int = 50) -> El:
    w, h = size / road.W, size / road.H
    return El("tile", (px / road.W - w / 2, py / road.H - h / 2, w, h), name, tile_class="drink")


@pytest.mark.parametrize(
    "held,icons,tile_px,slot_idx,target_name",
    [
        # Wave 14C T7 09:24:56: icons match both held drinks, tile shadows slot 1 as ミックススムージー
        (
            ("ビタミンドリンク", "フレッシュビネガー"),
            [(0, "ビタミンドリンク", (46, 900)), (1, "フレッシュビネガー", (110, 900))],
            (116, 901),
            0,
            "ビタミンドリンク",
        ),
        # Wave 14C T7 09:50:59: icons match single held drink, tile shadows slot 0 as ミックススムージー
        (
            ("フレッシュビネガー",),
            [(0, "フレッシュビネガー", (46, 900))],
            (51, 901),
            0,
            "フレッシュビネガー",
        ),
    ],
)
def test_drink_bar_verified_icons_override_shadowing_tile_misclassification(
    monkeypatch, held, icons, tile_px, slot_idx, target_name
):
    """When circular-masked icons verify the complete 3-slot bar against expected, an overlapping
    square-tile misclassification on the same toolbar slot must not withhold the drink.
    """
    frame = np.zeros((960, 540, 3), np.uint8)
    m = _make_mirror(*held)
    a = sim.drink_action(slot_idx)
    hud = dict(turns_left=7, hand=[("表情の基本", 120.0)], hp=28, score=1000, genki=4, select=False, skip=True, frame=frame)

    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={}))
    monkeypatch.setattr(road, "reconcile_drink", AsyncMock())
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(road, "use_drink", confirm)

    orig_read = road.read_battle_drinks

    def fake_read(src, **kw):
        if isinstance(src, np.ndarray):
            return list(icons)
        return orig_read(src, **kw)

    monkeypatch.setattr(road, "read_battle_drinks", fake_read)

    tile = _make_tile("ミックススムージー", *tile_px)

    async def scene(*args):
        return View([tile], time.time())

    r = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert asyncio.run(road.play_ranked_drink(r, m, a, {a: (1.0, 1)}, hud, [], None)) is True
    assert confirm.await_count == 1
    assert confirm.await_args.args[1:3] == (slot_idx, target_name)


@pytest.mark.parametrize("reason", ["incomplete_bar", "non_overlapping_tile", "icons_mismatch"])
def test_drink_bar_conflict_still_withholds_when_unverified(monkeypatch, reason):
    """Real conflicts (incomplete bar, non-overlapping tile, or icon mismatch) must still withhold."""
    frame = np.zeros((960, 540, 3), np.uint8)
    m = _make_mirror("ビタミンドリンク", "フレッシュビネガー")
    a = sim.drink_action(0)
    hud = dict(turns_left=7, hand=[("表情の基本", 120.0)], hp=28, score=1000, genki=4, select=False, skip=True, frame=frame)

    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: reason != "incomplete_bar")
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(road, "use_drink", confirm)

    icons = (
        [(0, "ビタミンドリンク", (46, 900)), (1, "初星水", (110, 900))]
        if reason == "icons_mismatch"
        else [(0, "ビタミンドリンク", (46, 900)), (1, "フレッシュビネガー", (110, 900))]
    )
    orig_read = road.read_battle_drinks

    def fake_read(src, **kw):
        if isinstance(src, np.ndarray):
            return list(icons)
        return orig_read(src, **kw)

    monkeypatch.setattr(road, "read_battle_drinks", fake_read)

    # Non-overlapping tile sits on slot 2 (174, 900) rather than shadowing slot 0 or slot 1.
    tile_pos = (174, 900) if reason == "non_overlapping_tile" else (116, 901)
    tile = _make_tile("ミックススムージー", *tile_pos)

    async def scene(*args):
        return View([tile], time.time())

    r = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG), _scene=scene)
    assert asyncio.run(road.play_ranked_drink(r, m, a, {a: (1.0, 1)}, hud, [], None)) is False
    confirm.assert_not_awaited()


# ── 3. Legend starter decks for Logic, Anomaly, and Sense ─────────────────────

def test_legend_starter_decks_logic_anomaly_and_families():
    """`_starter_deck_for` matches Rust `legend_starter_deck` for Logic, Anomaly, and Sense."""
    # Logic default (好印象 / review)
    logic_review = produce._starter_deck_for("ロジック", "legend")
    assert logic_review == [
        "笑顔の基本",
        "笑顔の基本",
        "盛り上げの基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "眠気",
    ]
    assert "アピールの基本" not in logic_review
    assert "ポーズの基本" not in logic_review

    # Logic aggressive (やる気 / card_play_aggressive)
    expected_aggressive = [
        "距離感の基本",
        "距離感の基本",
        "意識の基本",
        "セルフケアの基本",
        "アイコンタクトの基本",
        "仕草の基本",
        "眠気",
    ]
    assert produce._starter_deck_for("ロジック", "legend", family="card_play_aggressive") == expected_aggressive
    assert produce._starter_deck_for("ロジック", "legend", family="やる気") == expected_aggressive

    # Anomaly default (強気 / concentration) and full_power (全力)
    assert produce._starter_deck_for("アノマリー", "legend") == [
        "挨拶の基本",
        "挨拶の基本",
        "魅せ方の基本",
        "スピーチの基本",
        "ブランディングの基本",
        "メントレの基本",
        "眠気",
    ]
    expected_fullpower = [
        "イメージの基本",
        "立ち回りの基本",
        "ウォームアップの基本",
        "自己管理の基本",
        "レスポンスの基本",
        "アドリブの基本",
        "眠気",
    ]
    assert produce._starter_deck_for("アノマリー", "legend", family="full_power") == expected_fullpower
    assert produce._starter_deck_for("アノマリー", "legend", family="全力") == expected_fullpower

    # Sense focus (集中 / lesson_buff) vs default (好調)
    assert produce._starter_deck_for("センス", "legend", family="集中") == [
        "パフォーマンスの基本",
        "パフォーマンスの基本",
        "落ち着きの基本",
        "思考の基本",
        "タイミングの基本",
        "リアクションの基本",
        "眠気",
    ]

    # Non-Legend Logic still uses DEFAULT_STARTER_DECKS["ロジック"] (8 cards, no 眠気)
    non_legend_logic = produce._starter_deck_for("ロジック", "master")
    assert len(non_legend_logic) == 8
    assert "アピールの基本" in non_legend_logic
    assert "眠気" not in non_legend_logic

    # ProduceState seeds the Legend Logic deck when plan="ロジック" and difficulty="legend"
    st = produce.ProduceState(run_id="t-leg-logic", plan="ロジック", difficulty="legend")
    assert st.deck == logic_review
