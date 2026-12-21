"""Rust vs Python parity tests for Phase 3a produce screen classifier & parsers (`gk_py` vs `produce.py`).

Cross-checks BOTH Python (`gk.agent.produce`) and Rust (`gk_py`, backed by `crates/gk-produce/src/screen.rs`)
across all 18 screen types and a comprehensive suite of real live OCR fixtures, asserting 100%
classification parity and parsed-field agreement.
"""
from __future__ import annotations

from typing import Any

import pytest

from gk.agent import produce
from gk.agent.scene import El, View
from gk.exam import _rust, produce_master


@pytest.fixture(scope="module")
def rust_mod() -> Any:
    return _rust.load()


@pytest.fixture(scope="module")
def rust_lib() -> Any:
    return _rust.library()


@pytest.fixture(scope="module")
def rust_master() -> Any:
    return produce_master._rust_master()


def _el(
    kind: str,
    text: str,
    x: float = 0.1,
    y: float = 0.1,
    w: float = 0.3,
    h: float = 0.05,
    state: str = "",
    tile_class: str = "",
) -> El:
    return El(kind=kind, box=(x, y, w, h), text=text, state=state, tile_class=tile_class)


def _view(*els: El, ts: float = 1000.0) -> View:
    return View(list(els), ts=ts)


def _from_raw(raw_items: list[tuple[Any, ...]], ts: float = 1000.0) -> View:
    els = []
    for row in raw_items:
        kind, text, box = row[0], row[1] or "", tuple(row[2])
        state = row[3] if len(row) > 3 else ""
        tile_class = row[4] if len(row) > 4 else ""
        els.append(El(kind=kind, box=box, text=text, state=state, tile_class=tile_class))
    return View(els, ts=ts)


# ───────────────────────────── live OCR fixtures ─────────────────────────────

LIVE_CLIPPED_HOME = _from_raw([
    ("button", "B 100/100", [0.415, 0.023, 0.269, 0.029]),
    ("button", "60 PI", [0.037, 0.021, 0.148, 0.083]),
    ("icon", "親爱度", [0.048, 0.327, 0.096, 0.075]),
    ("icon", "プレゼント", [0.832, 0.327, 0.143, 0.075]),
    ("button", "68%", [0.048, 0.449, 0.098, 0.02]),
    ("icon", "ミッション", [0.837, 0.418, 0.133, 0.076]),
    ("button", "完了", [0.048, 0.542, 0.098, 0.019]),
    ("button", "TAP", [0.235, 0.629, 0.118, 0.042]),
    ("icon", "NEW", [0.05, 0.604, 0.117, 0.09]),
    ("button", "×50", [0.667, 0.698, 0.104, 0.022]),
    ("button", "プロデュース中", [0.259, 0.747, 0.374, 0.086]),
    ("icon", "ショップ", [0.809, 0.69, 0.144, 0.101]),
    ("text", "38,390+", [0.78, 0.025, 0.176, 0.025]),
    ("text", "1回きりお得!", [0.631, 0.104, 0.22, 0.024]),
    ("text", "增量！", [0.631, 0.139, 0.154, 0.042]),
    ("text", "ジュエル", [0.639, 0.13, 0.128, 0.018]),
    ("text", "活動費", [0.044, 0.469, 0.098, 0.025]),
    ("text", "お仕事", [0.046, 0.56, 0.104, 0.025]),
    ("text", "パス", [0.807, 0.603, 0.135, 0.027]),
    ("text", "期間限定", [0.82, 0.645, 0.109, 0.022]),
    ("text", "18週目", [0.435, 0.808, 0.132, 0.03]),
    ("text", "ガシ", [0.819, 0.863, 0.08, 0.04]),
    ("text", "アイドル", [0.248, 0.9, 0.124, 0.04]),
    ("text", "ホー", [0.459, 0.926, 0.056, 0.016]),
    ("text", "コンテスト", [0.615, 0.898, 0.15, 0.043]),
    ("icon", "menu", [0.87, 0.929, 0.07, 0.04]),
])

LIVE_PITEM_POPUP = _from_raw([
    ("button", "中間まで 9 週", [0.044, 0.029, 0.222, 0.092]),
    ("button", "300 審查基準", [0.735, 0.029, 0.222, 0.092]),
    ("button", "の場合、", [0.106, 0.66, 0.189, 0.045]),
    ("button", "?美鈴からの贈り物", [0.294, 0.66, 0.602, 0.045]),
    ("button", "国", [0.72, 0.907, 0.111, 0.062]),
    ("text", "36/36", [0.45, 0.051, 0.159, 0.028]),
    ("text", "150", [0.509, 0.08, 0.107, 0.034]),
    ("text", "ボーカルSPレッスン終了時、ボーカルが400以上", [0.111, 0.713, 0.761, 0.027]),
    ("text", "ランダムなスキルカードを強化", [0.143, 0.771, 0.517, 0.024]),
    ("text", "寺叩の時小てんななの", [0.137, 0.802, 0.437, 0.017]),
])

LIVE_TROUBLE_CARD_POPUP = _from_raw([
    ("button", "授業", [0.044, 0.029, 0.222, 0.092]),
    ("button", "300 審查基準", [0.735, 0.029, 0.222, 0.092]),
    ("button", "レッスン中1回", [0.102, 0.658, 0.294, 0.092]),
    ("button", "眠気", [0.396, 0.658, 0.504, 0.092]),
    ("text", "36/36", [0.446, 0.051, 0.154, 0.028]),
    ("text", "150", [0.513, 0.082, 0.1, 0.031]),
    ("text", "NEW", [0.1, 0.629, 0.107, 0.029]),
    ("text", "眠気", [0.461, 0.621, 0.08, 0.027]),
    ("text", "……もしかしたら、新選組にも", [0.111, 0.766, 0.517, 0.024]),
    ("text", "詳しいかもしれませんね？", [0.104, 0.793, 0.446, 0.026]),
    ("tile", "", [0.344, 0.42, 0.317, 0.212]),
])

LIVE_SKILL_CARD_POPUP = _from_raw([
    ("button", "中間まで 9 週", [0.044, 0.029, 0.222, 0.092]),
    ("button", "300 審査基準", [0.735, 0.029, 0.222, 0.092]),
    ("text", "36/36", [0.446, 0.051, 0.154, 0.028]),
    ("text", "150", [0.513, 0.082, 0.1, 0.031]),
    ("tile", "", [0.344, 0.42, 0.317, 0.212]),
    ("text", "NEW", [0.10, 0.629, 0.107, 0.029]),
    ("text", "?魅惑の視線", [0.40, 0.621, 0.24, 0.030]),
    ("text", "レッスン中1回 好調+4", [0.12, 0.680, 0.60, 0.030]),
])

LIVE_HUD_ONLY = _from_raw([
    ("button", "中間まで 9 週", [0.044, 0.029, 0.222, 0.092]),
    ("button", "300 審査基準", [0.735, 0.029, 0.222, 0.092]),
    ("text", "36/36", [0.45, 0.051, 0.159, 0.028]),
    ("text", "150", [0.509, 0.08, 0.107, 0.034]),
    ("text", "次のレッスンに向けて体力を整えよう", [0.12, 0.74, 0.75, 0.03]),
])

LIVE_CHANGE_PICK_UNSELECTED = _from_raw([
    ("button", "チェンジ", [0.0, 0.022, 0.396, 0.044], "secondary"),
    ("button", "チェンジ", [0.324, 0.876, 0.354, 0.062], "dim"),
    ("text", "スキルカードが選択されていません", [0.233, 0.177, 0.537, 0.021]),
    ("tile", "眠気", [0.113, 0.541, 0.165, 0.094]),
    ("tile", "ステップの基本", [0.317, 0.311, 0.165, 0.093]),
    ("tile", "思考の基本", [0.113, 0.426, 0.165, 0.094]),
    ("tile", "ステップの基本", [0.522, 0.311, 0.165, 0.093]),
    ("tile", "無自覚チャーム", [0.724, 0.426, 0.167, 0.093]),
    ("tile", "ステージングの基本", [0.113, 0.311, 0.165, 0.093]),
    ("tile", "存在感", [0.522, 0.426, 0.165, 0.094]),
    ("tile", "視線の基本", [0.726, 0.31, 0.165, 0.093]),
    ("tile", "タイミングの基本", [0.317, 0.426, 0.165, 0.094]),
])

LIVE_CHANGE_PICK_PLUS_SELECTED = _from_raw([
    ("button", "チェンジ", [0.0, 0.022, 0.396, 0.044], "secondary"),
    ("text", "無自覚チャーム+", [0.27, 0.09, 0.32, 0.03]),
    ("button", "チェンジ", [0.324, 0.876, 0.354, 0.062], "primary"),
    ("tile", "無自覚チャーム", [0.113, 0.541, 0.165, 0.094]),
    ("tile", "眠気", [0.317, 0.541, 0.165, 0.094]),
])

LIVE_GENERATED_MEMORY_DETAIL = _from_raw([
    ("button", "10", [0.002, 0.202, 0.144, 0.053]),
    ("button", "メモリー変換", [0.032, 0.327, 0.243, 0.038]),
    ("button", "プロデュース", [0.132, 0.467, 0.367, 0.04]),
    ("button", "ステージ", [0.504, 0.467, 0.367, 0.04]),
    ("button", "中間試験/1次オーディション後に獲得", [0.42, 0.526, 0.517, 0.025]),
    ("button", "センスのみ", [0.328, 0.597, 0.232, 0.026]),
    ("icon", "再生成", [0.111, 0.83, 0.126, 0.088]),
    ("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
    ("text", "B+", [0.03, 0.019, 0.169, 0.083]),
    ("text", "Agitato", [0.161, 0.381, 0.135, 0.026]),
    ("text", "プロデュース履歴", [0.72, 0.389, 0.235, 0.026]),
    ("text", "葛城リーリヤ", [0.163, 0.403, 0.287, 0.031]),
    ("text", "獲得可能スキルカード", [0.061, 0.524, 0.335, 0.021]),
    ("text", "エキサイト+", [0.274, 0.555, 0.23, 0.028]),
    ("text", "アビリティ", [0.057, 0.714, 0.174, 0.027]),
    ("text", "あと1回可能", [0.03, 0.86, 0.174, 0.022]),
    ("text", "メモリーー覧", [0.726, 0.894, 0.183, 0.025]),
])

LIVE_PRODUCE_COMPLETE = _from_raw([
    ("text", "プロデュース", [0.541, 0.008, 0.385, 0.066]),
    ("text", "完了", [0.683, 0.047, 0.135, 0.044]),
    ("text", "PLv", [0.541, 0.085, 0.069, 0.023]),
    ("text", "60", [0.572, 0.11, 0.08, 0.032]),
    ("text", "あと51,730", [0.796, 0.135, 0.174, 0.029]),
    ("text", "961,452", [0.739, 0.208, 0.194, 0.031]),
    ("text", "獲得アイテム", [0.539, 0.41, 0.237, 0.028]),
    ("text", "イベント", [0.544, 0.466, 0.144, 0.028]),
    ("text", "プロデュース", [0.552, 0.581, 0.2, 0.024]),
    ("text", "プロデース履歴", [0.713, 0.895, 0.239, 0.025]),
])

LIVE_SELECT_ACQUIRE_5CARD = _view(
    _el("button", "SELECT 獲得", 0.02, 0.02, 0.30, 0.04),
    _el("text", "国民的アイドル+", 0.25, 0.14, 0.35, 0.03),
    _el("text", "以降、ターンスキップ時、好調+2", 0.15, 0.20, 0.70, 0.03),
    _el("tile", "国民的アイドル+", 0.10, 0.36, 0.18, 0.10),
    _el("tile", "魅惑の視線+", 0.30, 0.36, 0.18, 0.10),
    _el("tile", "エキサイト+", 0.50, 0.36, 0.18, 0.10),
    _el("tile", "至高のエンタメ", 0.70, 0.36, 0.18, 0.10),
    _el("tile", "存在感", 0.10, 0.50, 0.18, 0.10),
    _el("button", "獲得", 0.35, 0.85, 0.30, 0.06, state="primary"),
)

LIVE_DRINK_OVERFLOW = _view(
    _el("text", "Pドリンク所持上限", 0.25, 0.06, 0.50, 0.04),
    _el("text", "保持しておくドリンクを選んでください", 0.12, 0.12, 0.76, 0.04),
    _el("text", "あと2個選択", 0.35, 0.18, 0.30, 0.04),
    _el("text", "受け取ったドリンク", 0.08, 0.26, 0.35, 0.03),
    _el("text", "スキルカード使用数追加+1", 0.24, 0.34, 0.55, 0.05),
    _el("text", "手持ちのドリンク", 0.08, 0.44, 0.35, 0.03),
    _el("button", "ブーストエキス パラメータ上昇量増加", 0.08, 0.50, 0.82, 0.08),
    _el("text", "センブリソーダ 体力消費", 0.24, 0.64, 0.55, 0.05),
    _el("text", "初星水 元気+5", 0.24, 0.76, 0.55, 0.05),
    _el("button", "残す", 0.35, 0.87, 0.30, 0.06, state="dim"),
)

LIVE_DRINK_CAP_BLOCKED = _view(
    _el("text", "受け取るPドリンクを選んでください", 0.15, 0.22, 0.70, 0.04),
    _el("text", "ブーストエキス", 0.32, 0.38, 0.36, 0.04),
    _el("text", "受け取らない", 0.42, 0.77, 0.20, 0.03),
    _el("button", "受け取る", 0.35, 0.84, 0.30, 0.05, state="dim"),
    _el("text", "Pドリンク所持上限", 0.35, 0.90, 0.30, 0.03),
)

LIVE_CONSULT_SHOP = _view(
    _el("button", "相談", 0.044, 0.019, 0.222, 0.092),
    _el("text", "所持Pポイント 240", 0.58, 0.04, 0.35, 0.04),
    _el("text", "国民的アイドル+", 0.25, 0.14, 0.35, 0.03),
    _el("button", "魅惑の視線", 0.10, 0.36, 0.22, 0.06),
    _el("text", "100", 0.12, 0.44, 0.08, 0.03),
    _el("text", "70", 0.19, 0.44, 0.06, 0.03),
    _el("button", "アピールの基本", 0.40, 0.36, 0.22, 0.06, state="dim"),
    _el("button", "ブーストエキス", 0.70, 0.36, 0.22, 0.06),
    _el("text", "50P", 0.72, 0.44, 0.14, 0.03),
    _el("button", "スキルカード強化 100", 0.10, 0.70, 0.35, 0.06),
    _el("button", "スキルカード削除 75", 0.55, 0.70, 0.35, 0.06),
    _el("button", "交換する", 0.335, 0.819, 0.332, 0.058, state="primary"),
    _el("button", "相談終了", 0.785, 0.817, 0.215, 0.062),
)


# ───────────────────────────── 1. 100% classification parity suite ─────────────────────────────

CLASSIFICATION_PARITY_CASES: list[tuple[str, View, bool, str]] = [
    ("clipped_home_lobby", LIVE_CLIPPED_HOME, False, "lobby"),
    (
        "bare_home_lobby",
        _view(
            _el("button", "プロデュース", 0.5, 0.78),
            _el("button", "ミッション", 0.8, 0.12),
            _el("button", "プレゼント", 0.8, 0.20),
        ),
        False,
        "lobby",
    ),
    (
        "hajime_rpm_p_eval_rank_exclusion",
        _view(
            _el("text", "定期公演『初』", 0.15, 0.06, 0.5, 0.05),
            _el("text", "P評価ランク実績", 0.15, 0.22, 0.4, 0.04),
            _el("button", "レギュラー", 0.20, 0.50, 0.2, 0.05),
            _el("button", "マスター", 0.70, 0.50, 0.2, 0.05),
        ),
        False,
        "scenario_select",
    ),
    (
        "setup_step1_idol",
        _view(_el("text", "1. アイドル選択", 0.05, 0.03), _el("button", "次へ", 0.35, 0.83)),
        False,
        "setup_wizard",
    ),
    (
        "setup_step2_support",
        _view(
            _el("text", "2. サポート選択", 0.05, 0.03),
            _el("button", "レンタルのみ", 0.65, 0.42),
            _el("button", "次へ", 0.35, 0.83),
        ),
        False,
        "setup_wizard",
    ),
    (
        "setup_step3_memory",
        _view(_el("text", "3. メモリー選択", 0.05, 0.03), _el("button", "次へ", 0.35, 0.83)),
        False,
        "setup_wizard",
    ),
    (
        "setup_step4_confirm",
        _view(
            _el("text", "4. 開始確認", 0.05, 0.03),
            _el("text", "AP 100 → 80", 0.35, 0.75),
            _el("button", "プロデュース開始", 0.35, 0.83),
        ),
        False,
        "setup_wizard",
    ),
    (
        "setup_rental_picker",
        _view(
            _el("text", "レンタルサポート選択", 0.10, 0.03),
            _el("button", "フォロー", 0.10, 0.12),
            _el("button", "決定", 0.55, 0.86),
        ),
        False,
        "setup_wizard",
    ),
    (
        "setup_modal_rental_possible",
        _view(
            _el("dialog", "レンタル可能", 0.10, 0.30, 0.80, 0.45),
            _el("button", "キャンセル", 0.12, 0.84, 0.35, 0.06),
            _el("button", "次へ", 0.52, 0.84, 0.35, 0.06, state="primary"),
        ),
        False,
        "setup_modal",
    ),
    (
        "setup_modal_turn_end_ocr_kata",
        _view(
            _el("dialog", "夕ーン終了", 0.10, 0.35, 0.80, 0.06),
            _el("text", "本当にターン終了しますか？", 0.12, 0.46, 0.76, 0.04),
            _el("button", "キャンセル", 0.12, 0.82, 0.35, 0.06),
            _el("button", "はい", 0.52, 0.82, 0.35, 0.06, state="primary"),
        ),
        False,
        "setup_modal",
    ),
    (
        "setup_modal_memory_photo_save",
        _view(
            _el("dialog", "確認", 0.10, 0.35, 0.80, 0.06),
            _el("text", "選択したフォトをメモリーとして保存しますか？", 0.10, 0.46, 0.80, 0.05),
            _el("button", "キャンセル", 0.12, 0.82, 0.35, 0.06),
            _el("button", "決定", 0.52, 0.82, 0.35, 0.06, state="primary"),
        ),
        True,
        "setup_modal",
    ),
    (
        "setup_modal_retry_confirm",
        _view(
            _el("dialog", "再挑戦確認", 0.10, 0.32, 0.80, 0.45),
            _el("text", "再挑戦が可能ですが本当に終了しますか？", 0.12, 0.45, 0.76, 0.05),
            _el("button", "プロデュース終了", 0.52, 0.82, 0.35, 0.06, state="primary"),
        ),
        False,
        "setup_modal",
    ),
    (
        "week_schedule_legend",
        _view(
            _el("text", "最終試験まであと5週", 0.05, 0.04),
            _el("text", "体力 34/42", 0.62, 0.04),
            _el("text", "所持Pポイント 210", 0.62, 0.10),
            _el("button", "レジェンドレッスン", 0.10, 0.72),
            _el("button", "特別指導", 0.45, 0.72),
            _el("button", "休む", 0.75, 0.72),
        ),
        False,
        "week_schedule",
    ),
    ("hud_only_not_week_schedule", LIVE_HUD_ONLY, False, "unknown"),
    ("live_pitem_popup", LIVE_PITEM_POPUP, False, "popup_reward"),
    ("live_trouble_card_popup", LIVE_TROUBLE_CARD_POPUP, False, "popup_reward"),
    ("live_skill_card_popup", LIVE_SKILL_CARD_POPUP, False, "popup_reward"),
    (
        "popup_katsudo_shikyu",
        _view(
            _el("text", "活動支給", 0.05, 0.04, 0.22, 0.04),
            _el("text", "審査基準", 0.70, 0.04, 0.22, 0.04),
            _el("text", "30/36", 0.45, 0.05, 0.15, 0.03),
        ),
        False,
        "popup_reward",
    ),
    (
        "popup_post_exam_judgement",
        _view(
            _el("text", "判定", 0.40, 0.30, 0.20, 0.05),
            _el("text", "合格", 0.40, 0.40, 0.20, 0.06),
            _el("text", "TAPで次へ", 0.35, 0.88, 0.30, 0.04),
        ),
        False,
        "popup_reward",
    ),
    ("live_change_pick_unselected", LIVE_CHANGE_PICK_UNSELECTED, False, "change_pick"),
    ("live_change_pick_plus_selected", LIVE_CHANGE_PICK_PLUS_SELECTED, False, "change_pick"),
    (
        "delete_pick_consult_grid",
        _view(
            _el("button", "削除", 0.0, 0.022, 0.394, 0.044),
            _el("text", "スキルカードが選択されていません", 0.232, 0.175, 0.541, 0.024),
            _el("tile", "アピールの基本", 0.12, 0.35, 0.16, 0.09),
            _el("tile", "ポーズの基本", 0.32, 0.35, 0.16, 0.09),
            _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062),
            _el("button", "削除", 0.518, 0.877, 0.356, 0.058, state="dim"),
            _el("button", "P 100", 0.6, 0.925, 0.193, 0.025),
        ),
        False,
        "delete_pick",
    ),
    (
        "upgrade_pick_consult_grid",
        _view(
            _el("button", "強化", 0.0, 0.022, 0.394, 0.044),
            _el("text", "スキルカードが選択されていません", 0.232, 0.175, 0.541, 0.024),
            _el("tile", "アピールの基本", 0.12, 0.35, 0.16, 0.09),
            _el("button", "キャンセル", 0.126, 0.875, 0.356, 0.062),
            _el("button", "強化", 0.518, 0.877, 0.356, 0.058, state="dim"),
            _el("button", "P 100", 0.6, 0.925, 0.193, 0.025),
        ),
        False,
        "upgrade_pick",
    ),
    (
        "card_pick_3card_receive",
        _view(
            _el("text", "受け取るスキルカードを選んでください", 0.12, 0.22, 0.76, 0.04),
            _el("button", "国民的アイドル+", 0.10, 0.50, 0.24, 0.06),
            _el("button", "魅惑の視線+", 0.38, 0.50, 0.24, 0.06),
            _el("button", "アピールの基本", 0.66, 0.50, 0.24, 0.06),
            _el("button", "受け取る", 0.35, 0.85, 0.30, 0.06, state="dim"),
            _el("button", "再抽選", 0.72, 0.85, 0.20, 0.06),
        ),
        False,
        "card_pick",
    ),
    ("card_pick_5card_select_acquire", LIVE_SELECT_ACQUIRE_5CARD, False, "card_pick"),
    ("drink_pick_overflow", LIVE_DRINK_OVERFLOW, False, "drink_pick"),
    ("drink_pick_cap_blocked", LIVE_DRINK_CAP_BLOCKED, False, "drink_pick"),
    (
        "pitem_3pick",
        _view(
            _el("text", "受け取るPアイテムを選んでください", 0.15, 0.22, 0.70, 0.04),
            _el("text", "はつぼしメダル(橙)", 0.30, 0.38, 0.40, 0.04),
            _el("button", "受け取る", 0.35, 0.84, 0.30, 0.06, state="primary"),
        ),
        False,
        "drink_pick",
    ),
    ("consult_shop_live", LIVE_CONSULT_SHOP, False, "consult"),
    (
        "lesson_or_exam_garbled_clear",
        _view(
            _el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
            _el("text", "CLEARまて 140", 0.35, 0.05, 0.30, 0.04),
            _el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
        ),
        False,
        "lesson_or_exam",
    ),
    (
        "exam_ranking_fail",
        _view(
            _el("text", "1st 32,000 Pt", 0.15, 0.30, 0.70, 0.04),
            _el("text", "2nd 28,400 Pt", 0.15, 0.38, 0.70, 0.04),
            _el("text", "4th 19,200 Pt", 0.15, 0.54, 0.70, 0.04),
            _el("text", "不合格", 0.35, 0.16, 0.30, 0.06),
            _el("button", "再挑戦", 0.12, 0.86, 0.30, 0.06),
            _el("button", "次へ", 0.52, 0.86, 0.35, 0.06),
        ),
        False,
        "exam_ranking",
    ),
    (
        "result_final_eval",
        _view(
            _el("text", "最終プロデュース評価", 0.20, 0.10, 0.60, 0.05),
            _el("text", "S+", 0.44, 0.28, 0.12, 0.08),
            _el("text", "18,420", 0.35, 0.40, 0.30, 0.05),
            _el("button", "次へ", 0.35, 0.86, 0.30, 0.06),
        ),
        True,
        "result",
    ),
    (
        "result_memory_photo_select",
        _view(
            _el("text", "メモリーにするフォトを選んでください", 0.10, 0.08, 0.80, 0.04),
            _el("button", "次へ", 0.35, 0.86, 0.30, 0.06, state="primary"),
        ),
        True,
        "result",
    ),
    (
        "result_memory_generate",
        _view(
            _el("text", "MEMORY", 0.38, 0.10, 0.24, 0.05),
            _el("button", "生成", 0.35, 0.84, 0.30, 0.06, state="primary"),
        ),
        True,
        "result",
    ),
    (
        "result_memory_reveal_bottom_tap",
        _view(
            _el("text", "パラメータボーナス +5.0%", 0.18, 0.55, 0.64, 0.04),
            _el("text", "TAP", 0.45, 0.88, 0.10, 0.04),
        ),
        True,
        "result",
    ),
    ("result_generated_memory_detail", LIVE_GENERATED_MEMORY_DETAIL, True, "result"),
    ("result_produce_complete", LIVE_PRODUCE_COMPLETE, True, "result"),
    (
        "dialogue_speaker_tag",
        _view(
            _el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
            _el("button", "スキップ", 0.82, 0.04, 0.14, 0.04),
            _el("button", "リーリヤ", 0.06, 0.71, 0.22, 0.04),
            _el("text", "プロデューサーさん、頑張ります！", 0.08, 0.78, 0.84, 0.06),
        ),
        False,
        "event_choice",
    ),
    (
        "event_choice_with_tooltip",
        _view(
            _el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
            _el("button", "特定のPドリンクを選択して獲得", 0.30, 0.45, 0.60, 0.04),
            _el("button", "体力を回復する", 0.08, 0.52, 0.84, 0.06, state="primary"),
            _el("button", "ボーカルを伸ばす", 0.08, 0.62, 0.84, 0.06),
        ),
        False,
        "event_choice",
    ),
    (
        "danger_jewel_spend",
        _view(
            _el("dialog", "消費確認", 0.10, 0.25, 0.80, 0.06),
            _el("text", "無償ジュエルを50消費しますか？", 0.10, 0.42, 0.80, 0.05),
            _el("button", "決定", 0.55, 0.68, 0.30, 0.06),
        ),
        False,
        "danger",
    ),
    (
        "bare_home_missing_produce_not_popup_reward",
        _view(
            _el("button", "B 100/100", 0.415, 0.023, 0.269, 0.029),
            _el("icon", "親爱度", 0.048, 0.327, 0.096, 0.075),
            _el("icon", "プレゼント", 0.832, 0.327, 0.143, 0.075),
            _el("icon", "ミッション", 0.837, 0.418, 0.133, 0.076),
            _el("button", "完了", 0.048, 0.542, 0.098, 0.019),
            _el("text", "活動費", 0.044, 0.469, 0.098, 0.025),
            _el("text", "お仕事", 0.046, 0.560, 0.104, 0.025),
            _el("text", "アイドル", 0.248, 0.900, 0.124, 0.040),
            _el("text", "コンテスト", 0.615, 0.898, 0.150, 0.043),
        ),
        False,
        "lobby",
    ),
    (
        "oshigoto_subscreen_not_popup_reward",
        _view(
            _el("text", "お仕事", 0.050, 0.025, 0.180, 0.035),
            _el("text", "親愛度", 0.120, 0.380, 0.160, 0.030),
            _el("button", "完了", 0.650, 0.520, 0.220, 0.050),
            _el("icon", "home", 0.082, 0.925, 0.078, 0.046),
            _el("icon", "back", 0.374, 0.925, 0.082, 0.046),
        ),
        False,
        "unknown",
    ),
    (
        "tokubetsu_shido_exit_confirm",
        _view(
            _el("button", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049, state="dim"),
            _el("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, state="secondary"),
            _el("button", "終了する", 0.520, 0.878, 0.354, 0.058, state="primary"),
            _el("text", "特別指導を終了してよろしいですか？", 0.080, 0.812, 0.569, 0.024),
        ),
        False,
        "consult",
    ),
]


@pytest.mark.parametrize(
    "case_name,view,post_produce,expected_kind",
    CLASSIFICATION_PARITY_CASES,
    ids=[c[0] for c in CLASSIFICATION_PARITY_CASES],
)
def test_inspect_produce_screen_parity(
    rust_mod: Any,
    rust_lib: Any,
    case_name: str,
    view: View,
    post_produce: bool,
    expected_kind: str,
) -> None:
    py_info = produce.inspect_produce_screen(view, post_produce=post_produce)
    rs_info = rust_mod.inspect_produce_screen(view, lib=rust_lib, post_produce=post_produce)

    assert py_info.kind == expected_kind, f"{case_name}: python got {py_info.kind}"
    assert rs_info["kind"] == py_info.kind, f"{case_name}: rust={rs_info['kind']} != py={py_info.kind}"
    assert rs_info["dangerous"] == py_info.danger.dangerous
    assert rs_info["in_consult_shop"] == py_info.danger.in_consult_shop
    assert rs_info["cues"] == list(py_info.cues), f"{case_name}: cues mismatch"


def test_screen_info_extracted_metadata(rust_mod: Any, rust_lib: Any) -> None:
    pitem = rust_mod.inspect_produce_screen(LIVE_PITEM_POPUP, lib=rust_lib)
    assert pitem["kind"] == "popup_reward"
    assert pitem["acquired_item"] == "美鈴からの贈り物"

    trouble = rust_mod.inspect_produce_screen(LIVE_TROUBLE_CARD_POPUP, lib=rust_lib)
    assert trouble["kind"] == "popup_reward"
    assert trouble["acquired_card"] == "眠気"

    skill = rust_mod.inspect_produce_screen(LIVE_SKILL_CARD_POPUP, lib=rust_lib)
    assert skill["kind"] == "popup_reward"
    assert skill["acquired_card"] == "魅惑の視線"

    complete = rust_mod.inspect_produce_screen(LIVE_PRODUCE_COMPLETE, lib=rust_lib, post_produce=True)
    assert complete["kind"] == "result"
    assert complete["is_produce_complete"] is True

    gen_detail = rust_mod.inspect_produce_screen(
        LIVE_GENERATED_MEMORY_DETAIL, lib=rust_lib, post_produce=True
    )
    assert gen_detail["kind"] == "result"
    assert gen_detail["is_generated_memory_detail"] is True


# ───────────────────────────── 2. Structured parser parity ─────────────────────────────

def test_parse_week_status_parity(rust_mod: Any) -> None:
    scenes = [
        _view(
            _el("text", "最終試験まであと5週", 0.05, 0.04, 0.35, 0.04),
            _el("text", "体力 34/42", 0.62, 0.04, 0.25, 0.04),
            _el("text", "所持Pポイント 210", 0.62, 0.10, 0.28, 0.04),
            _el("text", "Vo 520", 0.12, 0.20, 0.18, 0.04),
            _el("text", "Da 480", 0.42, 0.20, 0.18, 0.04),
            _el("text", "Vi 610", 0.72, 0.20, 0.18, 0.04),
            _el("text", "SP", 0.14, 0.66, 0.08, 0.03),
            _el("button", "ボーカルレッスン", 0.10, 0.72, 0.25, 0.06),
            _el("button", "特別指導", 0.40, 0.72, 0.22, 0.06),
            _el("button", "休む", 0.70, 0.72, 0.20, 0.06),
        ),
        # 3-column /3000 stat ring layout + top-center P-points + "中間まで 8週"
        _view(
            _el("text", "中間まで 8週", 0.05, 0.04, 0.25, 0.03),
            _el("text", "36/36", 0.45, 0.05, 0.15, 0.03),
            _el("text", "150", 0.50, 0.085, 0.10, 0.02),
            _el("text", "205", 0.24, 0.42, 0.08, 0.03),
            _el("text", "/3000", 0.24, 0.47, 0.10, 0.02),
            _el("text", "312", 0.46, 0.42, 0.08, 0.03),
            _el("text", "/3000", 0.46, 0.47, 0.10, 0.02),
            _el("text", "190", 0.68, 0.42, 0.08, 0.03),
            _el("text", "/3000", 0.68, 0.47, 0.10, 0.02),
            _el("button", "ダンスレッスン", 0.20, 0.74, 0.25, 0.06),
            _el("button", "相談", 0.60, 0.74, 0.20, 0.06),
        ),
        # Tomorrow exam inference
        _view(
            _el("text", "明日は最終試験だ。", 0.10, 0.20, 0.60, 0.04),
            _el("text", "体力 28/40", 0.08, 0.04, 0.22, 0.03),
            _el("button", "追い込みレッスン", 0.20, 0.70, 0.30, 0.08),
            _el("button", "休む", 0.65, 0.70, 0.25, 0.08),
        ),
    ]
    for v in scenes:
        py_ws = produce.parse_week_status(v).to_dict()
        rs_ws = rust_mod.parse_week_status(v)

        for key in (
            "week",
            "total_weeks",
            "midterm_week",
            "weeks_remaining",
            "weeks_to_exam",
            "phase",
            "stamina",
            "max_stamina",
            "p_points",
            "stats",
            "next_is_oikomi",
            "next_is_exam",
        ):
            assert rs_ws[key] == py_ws[key], f"week_status[{key}]: rust={rs_ws[key]} != py={py_ws[key]}"

        assert len(rs_ws["options"]) == len(py_ws["options"])
        for ro, po in zip(rs_ws["options"], py_ws["options"], strict=True):
            assert ro["kind"] == po["kind"]
            assert ro["stat"] == po["stat"]
            assert ro["sp"] == po["sp"]
            assert ro["label"] == po["label"]
            assert ro["point"] == pytest.approx(po["point"], abs=1e-3)


def test_parse_card_offers_and_deck_picker_parity(rust_mod: Any, rust_lib: Any) -> None:
    for v in (LIVE_SELECT_ACQUIRE_5CARD, LIVE_CHANGE_PICK_UNSELECTED, LIVE_CHANGE_PICK_PLUS_SELECTED):
        py_cp = produce.parse_card_offers(v).to_dict()
        rs_cp = rust_mod.parse_card_offers(v, lib=rust_lib)

        assert [c["name"] for c in rs_cp["candidates"]] == [c["name"] for c in py_cp["candidates"]]
        assert rs_cp["selected_name"] == py_cp["selected_name"]
        assert rs_cp["can_skip"] == py_cp["can_skip"]
        assert rs_cp["has_confirm"] == py_cp["has_confirm"]
        assert rs_cp["confirm_enabled"] == py_cp["confirm_enabled"]
        assert rs_cp["has_reroll"] == py_cp["has_reroll"]
        assert rs_cp["has_recommended"] == py_cp["has_recommended"]

    # Deck picker (`change_pick`) filters trouble card `眠気` & strips `+` from `無自覚チャーム+`
    dp_unsel = rust_mod.parse_deck_picker(LIVE_CHANGE_PICK_UNSELECTED, kind="change_pick", lib=rust_lib)
    assert len(dp_unsel["candidates"]) == 9
    assert len(dp_unsel["selectable_candidates"]) == 8
    assert dp_unsel["trouble_candidates"] == ["眠気"]
    assert dp_unsel["confirm_enabled"] is False

    dp_plus = rust_mod.parse_deck_picker(LIVE_CHANGE_PICK_PLUS_SELECTED, kind="change_pick", lib=rust_lib)
    assert dp_plus["selected_name"] == "無自覚チャーム+"
    assert dp_plus["selected_base_name"] == "無自覚チャーム"
    assert dp_plus["confirm_enabled"] is True
    assert [c["name"] for c in dp_plus["selectable_candidates"]] == ["無自覚チャーム"]


def test_parse_drink_offers_parity(rust_mod: Any, rust_lib: Any) -> None:
    pitem_pick = _view(
        _el("text", "受け取るPアイテムを選んでください", 0.15, 0.22, 0.70, 0.04),
        _el("text", "はつぼしメダル(橙)", 0.30, 0.38, 0.40, 0.04),
        _el("button", "受け取る", 0.35, 0.84, 0.30, 0.06, state="primary"),
    )
    for v in (LIVE_DRINK_OVERFLOW, LIVE_DRINK_CAP_BLOCKED, pitem_pick):
        py_dp = produce.parse_drink_offers(v).to_dict()
        rs_dp = rust_mod.parse_drink_offers(v, lib=rust_lib)

        assert [c["name"] for c in rs_dp["candidates"]] == [c["name"] for c in py_dp["candidates"]]
        for key in (
            "can_skip",
            "has_confirm",
            "confirm_enabled",
            "replace_slots",
            "slot_count",
            "is_pitem",
            "selected_name",
            "is_overflow",
            "remaining_select",
            "receive_blocked_by_cap",
        ):
            assert rs_dp[key] == py_dp[key], f"drink_offers[{key}]: rust={rs_dp[key]} != py={py_dp[key]}"

        assert len(rs_dp["overflow_rows"]) == len(py_dp["overflow_rows"])
        for rr, pr in zip(rs_dp["overflow_rows"], py_dp["overflow_rows"], strict=True):
            assert rr["section"] == pr["section"]
            assert rr["selected"] == pr["selected"]
            assert rr["text"] == pr["text"]
            assert rr["drink_name"] == pr["drink_name"]
            assert rr["point"] == pytest.approx(pr["point"], abs=1e-3)


def test_parse_consult_shop_parity(rust_mod: Any, rust_lib: Any, rust_master: Any) -> None:
    # Include both explicit prices and missing-price masterdata fallback cases.
    fallback_shop = _view(
        _el("button", "相談", 0.044, 0.019, 0.222, 0.092),
        _el("text", "所持Pポイント 300", 0.58, 0.04, 0.35, 0.04),
        _el("button", "国民的アイドル", 0.10, 0.36, 0.22, 0.06),
        _el("button", "ブーストエキス", 0.70, 0.36, 0.22, 0.06),
        _el("button", "スキルカード強化", 0.10, 0.70, 0.35, 0.06),
        _el("button", "スキルカード削除", 0.55, 0.70, 0.35, 0.06),
        _el("button", "相談を終了", 0.65, 0.85, 0.25, 0.06),
    )
    for scene in (LIVE_CONSULT_SHOP, fallback_shop):
        py_cs = produce.parse_consult_screen(scene).to_dict()
        rs_cs = rust_mod.parse_consult_shop(scene, lib=rust_lib, master=rust_master)

        for key in (
            "p_points",
            "can_upgrade",
            "can_delete",
            "can_exchange",
            "can_exit",
            "has_confirm",
            "confirm_enabled",
            "selected_name",
            "is_exchange_confirm",
            "is_exit_confirm",
            "upgrade_cost",
            "delete_cost",
        ):
            assert rs_cs[key] == py_cs[key], f"consult[{key}]: rust={rs_cs[key]} != py={py_cs[key]}"

        assert [(c["name"], c["price"]) for c in rs_cs["cards"]] == [
            (c["name"], c["price"]) for c in py_cs["cards"]
        ]
        assert [(d["name"], d["price"]) for d in rs_cs["drinks"]] == [
            (d["name"], d["price"]) for d in py_cs["drinks"]
        ]


def test_parse_event_choices_parity(rust_mod: Any) -> None:
    scenes = [
        _view(
            _el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
            _el("button", "スキップ", 0.82, 0.04, 0.14, 0.04),
            _el("button", "リーリヤ", 0.06, 0.71, 0.22, 0.04),
            _el("text", "プロデューサーさん、頑張ります！", 0.08, 0.78, 0.84, 0.06),
        ),
        _view(
            _el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
            _el("button", "特定のPドリンクを選択して獲得", 0.30, 0.45, 0.60, 0.04),
            _el("button", "体力を回復する", 0.08, 0.52, 0.84, 0.06, state="primary"),
            _el("button", "ボーカルを伸ばす", 0.08, 0.62, 0.84, 0.06),
        ),
    ]
    for v in scenes:
        py_ev = produce.parse_event_screen(v).to_dict()
        rs_ev = rust_mod.parse_event_choices(v)

        assert [c["text"] for c in rs_ev["choices"]] == py_ev["choices"]
        assert (
            rs_ev["selected_choice"]["text"] if rs_ev["selected_choice"] else None
        ) == py_ev["selected_choice"]
        assert rs_ev["choice_tooltips"] == py_ev["choice_tooltips"]
        assert rs_ev["tooltip_text"] == py_ev["tooltip_text"]
        assert rs_ev["has_skip"] == py_ev["has_skip"]
        assert rs_ev["has_fast_forward"] == py_ev["has_fast_forward"]
        assert rs_ev["has_advance"] == py_ev["has_advance"]


def test_parse_result_screen_parity(rust_mod: Any) -> None:
    scenes = [
        _view(
            _el("text", "最終プロデュース評価", 0.20, 0.10, 0.60, 0.05),
            _el("text", "S+", 0.44, 0.28, 0.12, 0.08),
            _el("text", "18,420", 0.35, 0.40, 0.30, 0.05),
            _el("button", "次へ", 0.35, 0.86, 0.30, 0.06),
        ),
        LIVE_GENERATED_MEMORY_DETAIL,
        LIVE_PRODUCE_COMPLETE,
        _view(
            _el("text", "MEMORY", 0.38, 0.10, 0.24, 0.05),
            _el("button", "生成", 0.35, 0.84, 0.30, 0.06, state="primary"),
        ),
        _view(
            _el("text", "パラメータボーナス +5.0%", 0.18, 0.55, 0.64, 0.04),
            _el("text", "TAP", 0.45, 0.88, 0.10, 0.04),
        ),
    ]
    for v in scenes:
        py_res = produce.parse_result_screen(v)
        rs_res = rust_mod.parse_result_screen(v)

        assert rs_res["rank"] == py_res["rank"]
        assert rs_res["score"] == py_res["score"]
        assert rs_res["memory_generated"] == py_res["memory_generated"]
        assert rs_res["is_produce_complete"] == py_res["is_produce_complete"]
        assert rs_res["is_terminal_text"] == py_res["is_terminal_text"]
        py_done = py_res["done_el"].text if py_res["done_el"] is not None else None
        rs_done = rs_res["done_el"]["text"] if rs_res["done_el"] is not None else None
        assert rs_done == py_done


def test_extract_bottom_bar_drinks_parity_and_input_formats(rust_mod: Any, rust_lib: Any) -> None:
    bar = _view(
        _el("tile", "初星水", 0.04, 0.91, 0.08, 0.07, tile_class="drink"),
        _el("tile", "ブーストエキス", 0.16, 0.91, 0.08, 0.07, tile_class="drink"),
        _el("tile", "ブーストエキス", 0.28, 0.91, 0.08, 0.07, tile_class="card"),
        _el("tile", "センブリソーダ", 0.50, 0.40, 0.10, 0.10, tile_class="drink"),
    )
    py_drinks = produce.extract_bottom_bar_drinks(bar)
    rs_drinks = rust_mod.extract_bottom_bar_drinks(bar, lib=rust_lib)
    assert rs_drinks == py_drinks == ["初星水", "ブーストエキス"]

    # Also verify 5-tuple & dict scene formats work identically in PyO3.
    tuples_5 = [(e.text, e.kind, e.state, e.box, e.tile_class) for e in bar.elements]
    assert rust_mod.extract_bottom_bar_drinks(tuples_5, lib=rust_lib) == py_drinks

    scene_dict = {
        "elements": [
            {"text": e.text, "kind": e.kind, "state": e.state, "box": list(e.box), "class": e.tile_class}
            for e in bar.elements
        ]
    }
    assert rust_mod.extract_bottom_bar_drinks(scene_dict, lib=rust_lib) == py_drinks


def test_battle_skip_d_and_turn_typos_rust_classification() -> None:
    """Midterm T1 with `SKIP D` and Lesson with `残り夕 数` classify as `lesson_or_exam`, never `event_choice`."""
    midterm_skip_d = _view(
        _el("text", "3rd", 0.30, 0.05, 0.08, 0.03),
        _el("text", "1245%", 0.25, 0.09, 0.14, 0.03),
        _el("button", "SKIP D", 0.87, 0.581, 0.104, 0.058),
    )
    info = produce.inspect_produce_screen(midterm_skip_d)
    assert info.kind == "lesson_or_exam"

    lesson_typo = _view(
        _el("text", "残り夕 数", 0.02, 0.02, 0.18, 0.03),
        _el("text", "10", 0.80, 0.02, 0.08, 0.04),
        _el("text", "CLEARまで 120", 0.32, 0.03, 0.30, 0.04),
        _el("button", "SKIP D", 0.87, 0.581, 0.104, 0.058),
    )
    info2 = produce.inspect_produce_screen(lesson_typo)
    assert info2.kind == "lesson_or_exam"
    assert info2.battle_turns_left == 10
    assert info2.lesson_clear_target == 120


def test_upgraded_card_reveal_popup_seq343_and_seq351_and_split_week_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    from gk.config import CONFIG

    data = CONFIG.data
    assert (data / "master/produce_hajime_legend.json").is_file()
    monkeypatch.setenv("GK_DATA", str(data))

    ev_path = data / "produce/evidence/20261214-200911-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    archived: dict[int, View] = {}
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") in (311, 343, 351):
                archived[int(row["seq"])] = produce._as_view(row["scene"])

    seq311 = archived.get(311) or _view(
        _el("button", "300 審查基準", 0.7352, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("text", "中間まで", 0.0944, 0.0281, 0.1222, 0.0219),
        _el("text", "45/45", 0.4111, 0.0385, 0.1907, 0.0292),
        _el("text", "6週", 0.1037, 0.0604, 0.1130, 0.0448),
    )
    ws311 = produce.parse_week_status(seq311, total_weeks=18, midterm_week=10)
    assert ws311.week == 4
    assert ws311.weeks_to_exam == 6

    seq351 = archived.get(351) or _view(
        _el("button", "中間まで 6週", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "300 審查基準", 0.7352, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "なりきりデビル+", 0.1056, 0.6604, 0.7907, 0.0448, state="primary"),
        _el("text", "45/45", 0.4556, 0.0500, 0.1426, 0.0281),
        _el("text", "30", 0.5389, 0.0833, 0.0722, 0.0292),
        _el("text", "なりきりデビル+", 0.3759, 0.6188, 0.2519, 0.0240),
        _el("text", "集中消費2", 0.1796, 0.7146, 0.1685, 0.0250),
        _el("text", "3ターン目以降の場合、使用可", 0.1167, 0.7427, 0.4611, 0.0240),
        _el("text", "好調増加量追加+2(3ターン)", 0.1889, 0.7698, 0.5130, 0.0271),
        _el("text", "好調4ターン", 0.3889, 0.7990, 0.2500, 0.0250),
        _el("text", "重複不可レッスン中1回", 0.1148, 0.8271, 0.3741, 0.0250),
        _el("tile", "なりきりデビル", 0.3500, 0.4250, 0.3037, 0.1906),
    )
    seq343 = archived.get(343) or View(
        [
            _el("button", "なりきりデビル+", 0.3519, 0.6031, 0.3000, 0.0458, state="secondary")
            if e.kind == "text" and produce._clean(e.text) == "なりきりデビル+"
            else e
            for e in seq351.elements
        ],
        ts=343.0,
    )

    for tag, scene in (("seq351", seq351), ("seq343", seq343)):
        st = produce.ProduceState(run_id=f"w4-reveal-{tag}", week=3, plan="センス", dry_run=False)
        guard = produce.ProduceGuard()
        rep = produce.scout_scene(scene, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert "card_popup" in rep["screen_info"]["cues"]
        assert rep["parsed"]["acquired_card"] == "なりきりデビル+"
        assert st.week == 4
        assert st.deck.count("なりきりデビル+") == 1
        assert rep["planned_tap"] is not None
        assert "なりきりデビル+" in rep["planned_tap"]["label"]
        assert produce._anchored_tap(scene, rep["planned_tap"])
        assert guard.check_tap(scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

        st.history.append({**rep, "week": st.week})
        rep2 = produce.scout_scene(
            View(scene.elements, ts=scene.ts + 1.0),
            st,
            guard=guard,
        )
        assert rep2["screen"] == "popup_reward"
        assert rep2["recommendation"]["action"] == "wait_reward_transition"
        assert rep2["planned_tap"] is None
        assert st.deck.count("なりきりデビル+") == 1


def test_w9_special_training_honban_zenya_not_pitem_popup(rust_mod: Any, rust_lib: Any) -> None:
    """Exact saved W9 `特別指導` scene (`blocker_w9_special_scene.json`) where selecting
    `本番前夜+` shows `レッスン開始時手札に入る` must classify as `consult` (with
    `is_tokubetsu_shido=True`), never `popup_reward` (`pitem_popup`).
    """
    scene = _view(
        _el("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基準 300", 0.7333, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("button", "120", 0.3889, 0.0729, 0.2222, 0.0333, state="dim"),
        _el("button", "コスト値- P 20", 0.0593, 0.3865, 0.2741, 0.0708, state="primary"),
        _el("button", "やる気+ P 40", 0.363, 0.3865, 0.2741, 0.0708, state="primary"),
        _el("button", "好印象+ P 40", 0.6667, 0.3865, 0.2741, 0.0708, state="primary"),
        _el("button", "カスタマイズ", 0.3259, 0.8187, 0.35, 0.0583, state="primary"),
        _el("button", "終了", 0.7852, 0.8167, 0.2148, 0.0625, state="secondary"),
        _el("button", "国", 0.5852, 0.9167, 0.1111, 0.0625, state="dim"),
        _el("text", "45/45", 0.4611, 0.0427, 0.1352, 0.025),
        _el("text", "本番前夜+", 0.2648, 0.1375, 0.1907, 0.0281),
        _el("text", "レッスン開始時手札に入る", 0.2704, 0.1771, 0.4, 0.024),
        _el("text", "好印象+5", 0.3926, 0.2042, 0.1574, 0.025),
        _el("text", "やる気+4", 0.3907, 0.2323, 0.1611, 0.025),
        _el("text", "レッスン中1回", 0.2685, 0.2604, 0.2278, 0.026),
        _el("text", "カスタマイズメニュー", 0.3519, 0.3573, 0.2944, 0.0177),
        _el("text", "カスタマイズ可能スキルカードあと1枚", 0.2463, 0.7854, 0.5111, 0.0177),
        _el("tile", "本番前夜", 0.05, 0.1417, 0.2037, 0.1146),
        _el("tile", "幸せのおまじない", 0.0667, 0.6208, 0.2, 0.1125),
        _el("tile", "手拍子", 0.0667, 0.4958, 0.2, 0.1125),
        _el("tile", "励まし", 0.7333, 0.6208, 0.2019, 0.1125),
        _el("tile", "冒険心", 0.7333, 0.4958, 0.2, 0.1125),
        _el("tile", "成長痛", 0.2889, 0.6208, 0.2019, 0.1125),
        _el("tile", "ファンシーチャーム", 0.5111, 0.4958, 0.2, 0.1125),
        _el("tile", "みんな大好き", 0.2889, 0.4958, 0.2, 0.1125),
        _el("tile", "本番前夜", 0.5111, 0.6208, 0.2019, 0.1125),
    )
    py_info = produce.inspect_produce_screen(scene)
    rs_info = rust_mod.inspect_produce_screen(scene, lib=rust_lib)
    assert py_info.kind == "consult"
    assert rs_info["kind"] == "consult"
    assert "pitem_popup" not in py_info.cues
    assert "pitem_popup" not in rs_info["cues"]
    assert produce.parse_consult_screen(scene).is_tokubetsu_shido is True


def test_w11_outing_nemuke_merged_banner_popup_reward_and_dismiss(rust_mod: Any, rust_lib: Any) -> None:
    """Exact saved W11 `おでかけ` `眠気` scene (`blocker_w11_nemuke_scene.json`) where the
    merged banner button `眠気 レッスン中1回` previously triggered `event_choice` must
    classify as `popup_reward` (`card_popup`) and plan a safe anchored dismiss tap.
    """
    scene = _view(
        _el("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "審查基准 950", 0.7333, 0.0292, 0.2222, 0.0917, state="secondary"),
        _el("button", "10", 0.337, 0.3354, 0.1111, 0.0688, state="dim"),
        _el("button", "眠気 レッスン中1回", 0.1, 0.6573, 0.7981, 0.0917, state="secondary"),
        _el("text", "25/45", 0.4463, 0.0479, 0.1537, 0.0312),
        _el("text", "10", 0.5389, 0.0833, 0.0704, 0.0281),
        _el("text", "0", 0.5722, 0.5813, 0.0389, 0.0177),
        _el("text", "眠気", 0.4667, 0.6073, 0.0685, 0.0229),
        _el("tile", "", 0.3667, 0.4375, 0.2685, 0.1646),
        ts=100.0,
    )
    py_info = produce.inspect_produce_screen(scene)
    rs_info = rust_mod.inspect_produce_screen(scene, lib=rust_lib)
    assert py_info.kind == "popup_reward"
    assert rs_info["kind"] == "popup_reward"
    assert "card_popup" in py_info.cues
    assert "card_popup" in rs_info["cues"]
    assert py_info.acquired_card == "眠気"
    assert rs_info["acquired_card"] == "眠気"

    st = produce.ProduceState(run_id="w11-nemuke-reveal", week=11, plan="ロジック", dry_run=False)
    guard = produce.ProduceGuard()
    rep = produce.scout_scene(scene, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["parsed"]["acquired_card"] == "眠気"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "眠気"
    assert produce._anchored_tap(scene, rep["planned_tap"])
    assert guard.check_tap(scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    st.history.append({**rep, "week": st.week})
    rep2 = produce.scout_scene(View(scene.elements, ts=scene.ts + 1.0), st, guard=guard)
    assert rep2["screen"] == "popup_reward"
    assert rep2["recommendation"]["action"] == "wait_reward_transition"
    assert rep2["planned_tap"] is None


@pytest.mark.parametrize("banner_text", ["輝くキミへ+", "£ 輝くキミヘ+"])
def test_w13_supply_ssr_card_reveal_popup_reward_and_dismiss(
    banner_text: str,
    rust_mod: Any,
    rust_lib: Any,
) -> None:
    """Exact saved W13 `活動支給` SSR reveal (`blocker_w13_cardreveal_scene.json`)
    must classify as `popup_reward` (`card_popup`) and plan a safe anchored dismiss tap
    for both `"輝くキミへ+"` and icon-prefixed `"£ 輝くキミヘ+"`.
    """
    scene = _view(
        _el("button", "審查基準", 0.7333, 0.0187, 0.2241, 0.1083, state="secondary"),
        _el("button", "獲得ガイド", 0.7444, 0.326, 0.1778, 0.0312, state="dim"),
        _el("button", banner_text, 0.1056, 0.6594, 0.7889, 0.0448, state="primary"),
        _el("button", "国", 0.5852, 0.9167, 0.1111, 0.0833, state="dim"),
        _el("button", "+", 0.7185, 0.9167, 0.113, 0.0625, state="dim"),
        _el("text", "活動支給", 0.0963, 0.0281, 0.1204, 0.0219),
        _el("text", "45/45", 0.4537, 0.0396, 0.1593, 0.0302),
        _el("text", "270", 0.5074, 0.0719, 0.1, 0.0312),
        _el("text", "950", 0.7481, 0.0667, 0.063, 0.0187),
        _el("text", "やる", 0.2259, 0.4344, 0.0648, 0.0187),
        _el("text", "の50%", 0.1574, 0.5177, 0.1, 0.0229),
        _el("text", "輝くキミヘ+", 0.4019, 0.6208, 0.1963, 0.025),
        _el("text", "やる気消費4", 0.1815, 0.7135, 0.2, 0.025),
        _el("text", "スキルカード使用数追加+1", 0.187, 0.7396, 0.4815, 0.0281),
        _el("text", "以降、スキルカード使用時、", 0.1444, 0.7708, 0.463, 0.024),
        _el("text", "好印象の", 0.6796, 0.7698, 0.1463, 0.025),
        _el("text", "50％分パラメータ上昇", 0.1185, 0.799, 0.35, 0.024),
        _el("text", "重複不可レッスン中1回", 0.1148, 0.826, 0.3722, 0.025),
        _el("tile", "輝くキ三へ", 0.3407, 0.4188, 0.3167, 0.2),
        ts=200.0,
    )
    py_info = produce.inspect_produce_screen(scene)
    rs_info = rust_mod.inspect_produce_screen(scene, lib=rust_lib)
    assert py_info.kind == "popup_reward"
    assert rs_info["kind"] == "popup_reward"
    assert "card_popup" in py_info.cues
    assert "card_popup" in rs_info["cues"]
    assert py_info.acquired_card == "輝くキミへ+"
    assert rs_info["acquired_card"] == "輝くキミへ+"

    st = produce.ProduceState(run_id="w13-ssr-reveal", week=13, plan="ロジック", dry_run=False)
    guard = produce.ProduceGuard()
    rep = produce.scout_scene(scene, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["parsed"]["acquired_card"] == "輝くキミへ+"
    assert st.deck.count("輝くキミへ+") == 1
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "輝くキミヘ+"
    assert produce._anchored_tap(scene, rep["planned_tap"])
    assert guard.check_tap(scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    st.history.append({**rep, "week": st.week})
    rep2 = produce.scout_scene(View(scene.elements, ts=scene.ts + 1.0), st, guard=guard)
    assert rep2["screen"] == "popup_reward"
    assert rep2["recommendation"]["action"] == "wait_reward_transition"
    assert rep2["planned_tap"] is None
    assert st.deck.count("輝くキミへ+") == 1
