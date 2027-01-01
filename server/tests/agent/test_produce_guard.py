"""Unit tests for hard produce safety guardrails (`gk.agent.produce_guard`)."""
from __future__ import annotations

import pytest

from gk.agent.produce_guard import GuardBlocked, ProduceGuard, check_tap, classify_danger
from gk.agent.scene import El, View
from tests.agent.pause_replay import pause


def _view(*items: tuple[str, str]) -> View:
    """Build a synthetic `View` from `(kind, text)` pairs."""
    els = [El(kind=k, box=(0.1, 0.1 + 0.05 * i, 0.3, 0.04), text=t) for i, (k, t) in enumerate(items)]
    return View(els, ts=1000.0)


# ───────────────────────────── jewel / stone spend ─────────────────────────────

@pytest.mark.parametrize("scene,expected_cat", [
    (_view(("dialog", "消費確認"), ("text", "無償ジュエルを50消費して回復しますか？"), ("button", "はい")), "jewel_spend"),
    (_view(("dialog", "購入確認"), ("text", "有償ジュエル250で解放しますか？"), ("button", "決定")), "jewel_spend"),
    (["ジュエル消費確認", "ジュエルを100使用しますか？", "はい"], "jewel_spend"),
    (["コンティニュー確認", "石を消費して続行しますか？", "はい"], "jewel_spend"),
    (["回復確認", "石50個で回復しますか？", "はい"], "jewel_spend"),
    # PP-OCR simplified-Chinese kanji confusion (`费` -> `費`) must still be caught!
    (["無償ジュエル消\u8d39", "決定"], "jewel_spend"),
    # お仕事短縮 spends jewels
    (_view(("text", "お仕事中"), ("button", "短縮")), "jewel_spend"),
])
def test_jewel_and_stone_consumption_hard_blocked(scene, expected_cat):
    report = classify_danger(scene)
    assert report.dangerous
    assert expected_cat in report.categories

    with pytest.raises(GuardBlocked) as exc_info:
        check_tap(scene, "はい", "confirm action")
    err = exc_info.value
    assert err.category in (expected_cat, "jewel_spend", "premium_shop")
    assert err.matched_text
    assert err.reason
    assert err.audit["decision"] == "block"


def test_unrelated_stone_kanji_does_not_false_positive():
    # Words like 原石 / 宝石 on a normal produce story/card screen should not trigger stone-spend guard.
    scene = _view(
        ("text", "スキルカード獲得"),
        ("text", "磨かれていく原石"),
        ("text", "パラメータ+15"),
        ("button", "決定"),
    )
    assert not classify_danger(scene).dangerous
    audit = check_tap(scene, "決定", "pick skill card")
    assert audit["decision"] == "allow"


# ───────────────────────────── AP refill & real money / shop ─────────────────────────────

@pytest.mark.parametrize("scene,expected_cat", [
    (_view(("dialog", "AP回復"), ("text", "APが不足しています"), ("button", "回復する")), "ap_refill"),
    (["APドリンクを使用してAPを回復しますか？", "はい"], "ap_refill"),
    (["ＡＰ回復確認", "決定"], "ap_refill"),  # full-width ASCII
    (["スタミナ回復", "決定"], "ap_refill"),
    (_view(("text", "ショップ"), ("text", "プレミアムパス"), ("text", "¥3,000"), ("button", "購入する")), "real_money"),
    (["パック購入", "1,600円", "購入"], "real_money"),
    (["課金確認", "特定商取引法に基づく表記", "購入手続き"], "real_money"),
    (["ショップ", "マニーショップ", "購入確認", "購入"], "premium_shop"),
    (["デイリー交換所", "コイン交換", "交換する"], "premium_shop"),
])
def test_ap_refill_shop_and_real_money_hard_blocked(scene, expected_cat):
    report = classify_danger(scene)
    assert report.dangerous
    assert expected_cat in report.categories

    with pytest.raises(GuardBlocked) as exc_info:
        check_tap(scene, "購入", "attempt spend")
    assert exc_info.value.matched_text
    assert exc_info.value.audit["decision"] == "block"


# ───────────────────────────── gacha & destructive UI ─────────────────────────────

@pytest.mark.parametrize("scene,expected_cat", [
    (_view(("text", "プラチナガシャ"), ("button", "10回引く"), ("text", "提供割合")), "gacha"),
    (["ピックアップガシャ", "1回引く"], "gacha"),
    (_view(("dialog", "メモリー削除確認"), ("text", "選択したメモリーを削除しますか？"), ("button", "削除")), "destructive_action"),
    (["メモリー変換", "選択したメモリーを変換してフラワーを獲得"], "destructive_action"),
    (["サポート変換", "一括変換", "決定"], "destructive_action"),
    # Cross-element subject + verb (separate OCR boxes)
    (_view(("text", "メモリー一覧"), ("button", "変換"), ("button", "戻る")), "destructive_action"),
    (_view(("text", "編成"), ("button", "おまかせ編成")), "destructive_action"),
])
def test_gacha_and_destructive_screens_hard_blocked(scene, expected_cat):
    report = classify_danger(scene)
    assert report.dangerous
    assert expected_cat in report.categories

    with pytest.raises(GuardBlocked):
        check_tap(scene, "決定", "tap on dangerous screen")


def test_forbidden_tap_labels_blocked_even_on_clean_scene():
    clean = _view(("text", "プロデュース開始確認"), ("text", "定期公演『初』"), ("button", "開始する"))
    with pytest.raises(GuardBlocked) as exc:
        check_tap(clean, "獲得量上昇アイテム", "must never toggle boost items")
    assert exc.value.category == "boost_item"

    with pytest.raises(GuardBlocked) as exc2:
        check_tap(clean, "ガシャ", "never navigate to gacha")
    assert exc2.value.category == "gacha"


# ───────────────────────────── safe in-produce 相談 (Pポイント) ─────────────────────────────

def test_consult_ppoint_spending_and_card_delete_allowed():
    consult_main = _view(
        ("text", "相談"),
        ("text", "所持Pポイント 220"),
        ("text", "スキルカード購入"),
        ("text", "Pドリンク購入"),
        ("button", "スキルカード強化"),
        ("button", "スキルカード削除"),
        ("button", "購入"),
    )
    rep = classify_danger(consult_main)
    assert not rep.dangerous
    assert rep.in_consult_shop

    audit = check_tap(consult_main, "購入", "buy skill card with Pポイント in 相談")
    assert audit["decision"] == "allow"
    assert audit["in_consult_shop"] is True

    # Confirm popup inside 相談 spending Pポイント.
    consult_confirm = _view(
        ("dialog", "購入確認"),
        ("text", "相談"),
        ("text", "Pポイントを100消費してブーストエキスを購入しますか？"),
        ("button", "キャンセル"),
        ("button", "購入"),
    )
    rep2 = classify_danger(consult_confirm)
    assert not rep2.dangerous
    assert rep2.in_consult_shop
    assert check_tap(consult_confirm, "購入", "confirm P-drink purchase in 相談")["decision"] == "allow"
    assert check_tap(consult_confirm, "はい", "confirm in 相談")["decision"] == "allow"

    # Deleting a produce skill card inside 相談 (NOT メモリー削除!).
    consult_delete = _view(
        ("dialog", "スキルカード削除"),
        ("text", "相談"),
        ("text", "所持Pポイント 150"),
        ("text", "Pポイントを50消費してアピールの基本を削除しますか？"),
        ("button", "決定"),
    )
    assert not classify_danger(consult_delete).dangerous
    assert check_tap(consult_delete, "決定", "delete basic card in 相談")["decision"] == "allow"


def test_consult_exemption_revoked_if_any_danger_appears():
    # Adversarial / unexpected jewel or AP popup over 相談 MUST STILL HARD-ABORT!
    mixed = _view(
        ("text", "相談"),
        ("text", "所持Pポイント 220"),
        ("dialog", "消費確認"),
        ("text", "無償ジュエルを50消費しますか？"),
        ("button", "決定"),
    )
    rep = classify_danger(mixed)
    assert rep.dangerous
    assert not rep.in_consult_shop
    with pytest.raises(GuardBlocked) as exc:
        check_tap(mixed, "決定", "should be blocked despite 相談 text")
    assert exc.value.category == "jewel_spend"


# ───────────────────────────── blind-confirm & safe produce screens ─────────────────────────────

def test_blind_confirm_blocked_on_caution_keywords_and_unexpected_dialogs():
    # Caution keyword `AP15` on produce start confirm blocks blind confirm.
    ap_confirm = _view(
        ("dialog", "確認"),
        ("text", "AP15を消費して開始しますか？"),
        ("button", "はい"),
    )
    with pytest.raises(GuardBlocked) as exc:
        check_tap(ap_confirm, "はい", "blind confirm")
    assert exc.value.category == "blind_confirm"

    # Unexpected dialog without danger keywords still blocks blind confirm (`はい`/`決定`).
    unknown_dlg = _view(
        ("dialog", "データ引き継ぎ確認"),
        ("text", "本当に続けますか？"),
        ("button", "はい"),
    )
    with pytest.raises(GuardBlocked) as exc2:
        check_tap(unknown_dlg, "はい", "blind confirm on unknown popup")
    assert exc2.value.category == "unexpected_popup"
    assert "データ引き継ぎ確認" in exc2.value.matched_text

    # Non-consult `購入` button is always blocked.
    plain_buy = {"ts": 1.0, "elements": [{"kind": "button", "box": [0, 0, 1, 1], "text": "購入"}]}
    with pytest.raises(GuardBlocked):
        check_tap(plain_buy, "購入", "buy outside 相談")


def test_week_schedule_special_guidance_tooltip_allows_select_only():
    w9_select = _view(
        ("button", "中間まで 1週"),
        ("button", "300 審查基準"),
        ("icon", "P手帳"),
        ("button", "スキルカードをカスタマイズできます。 Pポイントを消費し、強化済みの"),
        ("text", "45/45"),
        ("text", "370"),
        ("text", "/3000"),
        ("text", "SELECT"),
    )
    assert check_tap(w9_select, "SELECT", "confirm schedule action on detected tile above SELECT")["decision"] == "allow"

    with_confirm = _view(*[(e.kind, e.text) for e in w9_select.elements], ("button", "実行する"))
    with pytest.raises(GuardBlocked) as exc:
        check_tap(with_confirm, "SELECT", "confirm schedule action")
    assert exc.value.category == "blind_confirm"

    prompt = _view(
        ("button", "中間まで 1週"),
        ("icon", "P手帳"),
        ("button", "Pポイントを消費してカスタマイズしますか？"),
        ("text", "SELECT"),
    )
    with pytest.raises(GuardBlocked) as exc2:
        check_tap(prompt, "SELECT", "confirm schedule action")
    assert exc2.value.category == "blind_confirm"


def test_safe_produce_gameplay_screens_never_false_positive():
    # Battle / result screen with `TAP` (must not match `AP`) and card text `消費体力減少`.
    battle = _view(
        ("text", "残り8ターン"),
        ("text", "消費体力減少 3ターン"),
        ("text", "TAP"),
        ("button", "スキップ"),
    )
    assert not classify_danger(battle).dangerous
    assert check_tap(battle, "スキップ", "battle skip")["decision"] == "allow"

    # P-drink reward modal with `体力回復6` (must not trigger AP回復 guard!).
    drink_pick = _view(
        ("dialog", "Pドリンク獲得"),
        ("text", "リカバリドリンク"),
        ("text", "体力回復6"),
        ("button", "決定"),
    )
    assert not classify_danger(drink_pick).dangerous
    assert check_tap(drink_pick, "決定", "take P-drink")["decision"] == "allow"

    # Produce finish screen mentioning `メモリー生成` (no deletion/conversion!).
    result = _view(
        ("text", "プロデュース完了"),
        ("text", "最終評価 A+"),
        ("text", "メモリー生成"),
        ("button", "決定"),
    )
    assert not classify_danger(result).dangerous
    assert check_tap(result, "決定", "advance produce result")["decision"] == "allow"


# ───────────────────────────── audit log & allow_cancel ─────────────────────────────

def test_produce_guard_audit_log_and_allow_cancel_escape():
    guard = ProduceGuard()
    safe = _view(("text", "ボーカルレッスン"), ("button", "SPレッスン"))
    guard.check_tap(safe, "SPレッスン", "pick weekly SP lesson")
    assert len(guard.audit_log) == 1
    assert guard.audit_log[0]["decision"] == "allow"

    danger = _view(("dialog", "AP回復"), ("text", "APが不足しています"), ("button", "キャンセル"), ("button", "はい"))
    # By default even `キャンセル` hard-aborts so unattended produce stops immediately.
    with pytest.raises(GuardBlocked):
        guard.check_tap(danger, "キャンセル", "default strict mode")
    assert len(guard.audit_log) == 2
    assert guard.audit_log[-1]["decision"] == "block"
    assert guard.audit_log[-1]["category"] == "ap_refill"

    # With explicit `allow_cancel=True`, escape buttons are permitted, while confirm is STILL blocked!
    ok = guard.check_tap(danger, "キャンセル", "back out of accidental modal", allow_cancel=True)
    assert ok["decision"] == "allow"
    with pytest.raises(GuardBlocked):
        guard.check_tap(danger, "はい", "confirm still blocked even with allow_cancel", allow_cancel=True)


# ───────────────────────────── Home screen chrome vs real modals ─────────────────────────────

def _home_view(*, in_progress: bool = False) -> View:
    """Build a realistic Home screen View matching `/tmp/live_home2.jpg`."""
    els = [
        El(kind="text", box=(0.63, 0.11, 0.33, 0.03), text="1回きりお得！"),
        El(kind="text", box=(0.63, 0.14, 0.25, 0.04), text="ジュエル増量！"),
        El(kind="text", box=(0.91, 0.11, 0.05, 0.07), text="ショップ"),
        El(kind="button", box=(0.04, 0.43, 0.12, 0.06), text="活動費"),
        El(kind="button", box=(0.04, 0.52, 0.12, 0.06), text="お仕事"),
        El(kind="button", box=(0.83, 0.34, 0.13, 0.06), text="プレゼント"),
        El(kind="button", box=(0.83, 0.43, 0.13, 0.06), text="ミッション"),
        El(kind="button", box=(0.83, 0.52, 0.13, 0.06), text="アチーブ"),
        El(kind="button", box=(0.80, 0.60, 0.15, 0.04), text="パス"),
        El(kind="button", box=(0.81, 0.69, 0.15, 0.09), text="ショップ"),
        El(kind="button", box=(0.25, 0.74, 0.50, 0.10), text="プロデュース中" if in_progress else "プロデュース"),
        El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
        El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
        El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
        El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
        El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
    ]
    return View(els, ts=2000.0)


def test_home_screen_passive_chrome_is_safe_but_shop_gacha_taps_still_blocked():
    home = _home_view(in_progress=False)
    rep = classify_danger(home)
    assert not rep.dangerous
    assert rep.categories == ()

    # Safe Home navigation taps are allowed.
    for label, reason in (
        ("プロデュース", "open produce from home"),
        ("お仕事", "open work"),
        ("活動費", "collect activity fee"),
        ("ホーム", "stay on home"),
        ("コンテスト", "open contest"),
    ):
        assert check_tap(home, label, reason)["decision"] == "allow"

    # Resume button variant (`プロデュース中`) is also allowed.
    home_resume = _home_view(in_progress=True)
    assert not classify_danger(home_resume).dangerous
    assert check_tap(home_resume, "プロデュース中", "resume produce")["decision"] == "allow"

    # Plain list[str] and pixel-coordinate Home scenes also pass `classify_danger`.
    home_list = ["ホーム", "コミュ", "アイドル", "コンテスト", "ガシャ", "ショップ", "パス", "ジュエル増量!", "プロデュース"]
    assert not classify_danger(home_list).dangerous
    assert check_tap(home_list, "プロデュース", "open produce")["decision"] == "allow"

    home_px = {
        "elements": [
            {"kind": "text", "box": [340, 105, 180, 75], "text": "ジュエル増量！ ショップ"},
            {"kind": "button", "box": [430, 680, 80, 80], "text": "ショップ"},
            {"kind": "button", "box": [430, 580, 80, 35], "text": "パス"},
            {"kind": "button", "box": [140, 710, 260, 90], "text": "プロデュース"},
            {"kind": "button", "box": [40, 820, 70, 50], "text": "コミュ"},
            {"kind": "button", "box": [135, 845, 70, 50], "text": "アイドル"},
            {"kind": "button", "box": [235, 855, 70, 50], "text": "ホーム"},
            {"kind": "button", "box": [335, 845, 80, 50], "text": "コンテスト"},
            {"kind": "button", "box": [430, 820, 70, 50], "text": "ガシャ"},
        ]
    }
    assert not classify_danger(home_px).dangerous

    # Dangerous Home-screen taps MUST STILL BE HARD-BLOCKED (both by label and by reason).
    for label, reason, expected_cat in (
        ("ショップ", "open shop", "premium_shop"),
        ("ガシャ", "open gacha", "gacha"),
        ("パス", "open pass", "real_money"),
        ("ジュエル増量!", "tap promo banner", "jewel_spend"),
        ("購入", "buy on home", "premium_shop"),
        ("バナー", "tap ショップ banner", "premium_shop"),
        ("バナー", "tap ジュエル promo", "jewel_spend"),
        ("ボタン", "open ガシャ screen", "gacha"),
        ("ボタン", "check パス details", "real_money"),
        ("ボタン", "購入 shortcut", "premium_shop"),
    ):
        with pytest.raises(GuardBlocked) as exc:
            check_tap(home, label, reason)
        assert exc.value.category == expected_cat


def test_produce_data_discard_modal_over_blurred_home_still_hard_blocked():
    # Matches `/tmp/live_produce_w18.jpg`: real `プロデュースデータの破棄` modal with blurred Home chrome behind it.
    modal = View(
        [
            El(kind="text", box=(0.08, 0.32, 0.55, 0.04), text="プロデュースデータの破棄"),
            El(
                kind="text",
                box=(0.08, 0.39, 0.84, 0.09),
                text="他の端末でプレイ中のプロデュースデータが存在します。プレイ中のプロデュースデータを破棄してプロデュースを開始しますか？",
            ),
            El(kind="button", box=(0.12, 0.87, 0.36, 0.07), text="× キャンセル"),
            El(kind="button", box=(0.51, 0.87, 0.36, 0.07), text="✓ 開始する"),
            # Blurred Home nav leaking through OCR behind the modal
            El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
            El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
            El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
            El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
            El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
        ],
        ts=2001.0,
    )
    rep = classify_danger(modal)
    assert rep.dangerous
    assert "destructive_action" in rep.categories

    with pytest.raises(GuardBlocked) as exc:
        check_tap(modal, "開始する", "start produce")
    assert exc.value.category in ("destructive_action", "gacha")
    assert "destructive_action" in rep.categories


@pytest.mark.parametrize("scene,expected_cat", [
    # Real Gacha screen with bottom nav still visible
    (
        View(
            [
                El(kind="text", box=(0.05, 0.03, 0.30, 0.04), text="プラチナガシャ"),
                El(kind="button", box=(0.55, 0.72, 0.35, 0.07), text="10回引く"),
                El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
                El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
                El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
                El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
                El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
            ],
            ts=2002.0,
        ),
        "gacha",
    ),
    # Real Shop screen with top-left `ショップ` title pill + bottom nav
    (
        View(
            [
                El(kind="text", box=(0.05, 0.03, 0.22, 0.04), text="ショップ"),
                El(kind="button", box=(0.55, 0.72, 0.30, 0.06), text="購入"),
                El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
                El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
                El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
                El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
                El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
            ],
            ts=2003.0,
        ),
        "premium_shop",
    ),
    # Real Jewel spend dialog over Home screen
    (
        View(
            [
                El(kind="text", box=(0.15, 0.40, 0.70, 0.06), text="無償ジュエルを50消費して回復しますか？"),
                El(kind="button", box=(0.15, 0.65, 0.30, 0.06), text="キャンセル"),
                El(kind="button", box=(0.55, 0.65, 0.30, 0.06), text="はい"),
                El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
                El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
                El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
                El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
                El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
            ],
            ts=2004.0,
        ),
        "jewel_spend",
    ),
    # Real AP refill dialog over Home screen
    (
        View(
            [
                El(kind="text", box=(0.15, 0.35, 0.70, 0.05), text="AP回復"),
                El(kind="text", box=(0.15, 0.42, 0.70, 0.05), text="APが不足しています"),
                El(kind="button", box=(0.15, 0.65, 0.30, 0.06), text="キャンセル"),
                El(kind="button", box=(0.55, 0.65, 0.30, 0.06), text="回復する"),
                El(kind="button", box=(0.08, 0.85, 0.12, 0.06), text="コミュ"),
                El(kind="button", box=(0.25, 0.88, 0.12, 0.06), text="アイドル"),
                El(kind="button", box=(0.44, 0.89, 0.12, 0.06), text="ホーム"),
                El(kind="button", box=(0.62, 0.88, 0.14, 0.06), text="コンテスト"),
                El(kind="button", box=(0.80, 0.85, 0.12, 0.06), text="ガシャ"),
            ],
            ts=2005.0,
        ),
        "ap_refill",
    ),
])
def test_real_danger_screens_over_home_chrome_still_hard_blocked(scene, expected_cat):
    rep = classify_danger(scene)
    assert rep.dangerous
    assert expected_cat in rep.categories
    with pytest.raises(GuardBlocked):
        check_tap(scene, "プロデュース", "any tap blocked on real danger screen")


def test_live_consult_selected_delete_picker_and_emoji_dialog_allowed_while_memory_delete_blocked():
    # Live 相談 with selected item (no `Pポイント` prompt visible) -> tapping 交換する is allowed.
    consult_selected = [
        {"kind": "button", "text": "相談", "box": [0.044, 0.019, 0.222, 0.092]},
        {"kind": "button", "text": "持っているスキルカードの強化や削除ができます。", "box": [0.13, 0.681, 0.741, 0.037]},
        {"kind": "button", "text": "交換する", "box": [0.335, 0.819, 0.332, 0.058]},
        {"kind": "button", "text": "終了", "box": [0.785, 0.817, 0.215, 0.062]},
    ]
    rep = classify_danger(consult_selected)
    assert rep.in_consult_shop and not rep.dangerous
    assert check_tap(consult_selected, "交換する", "buy selected card")["decision"] == "allow"

    # Live 相談 削除 picker -> tapping 削除 is allowed (NOT permanent memory deletion).
    delete_picker = [
        {"kind": "button", "text": "削除", "box": [0.0, 0.022, 0.394, 0.044]},
        {"kind": "text", "text": "スキルカードが選択されていません", "box": [0.232, 0.175, 0.541, 0.024]},
        {"kind": "button", "text": "キャンセル", "box": [0.126, 0.875, 0.356, 0.062]},
        {"kind": "button", "text": "削除", "box": [0.518, 0.877, 0.356, 0.058]},
        {"kind": "button", "text": "P 100", "box": [0.6, 0.925, 0.193, 0.025]},
    ]
    assert classify_danger(delete_picker).in_consult_shop is True
    assert check_tap(delete_picker, "削除", "delete starter card in 相談")["decision"] == "allow"

    # Emoji-only OCR noise dialog (`😎`) on verified 相談 交換確認 modal does not false-block `交換`.
    noisy_confirm = [
        {"kind": "dialog", "text": "😎", "box": [0.0, 0.89, 1.0, 0.11]},
        {"kind": "button", "text": "交換確認", "box": [0.037, 0.469, 0.767, 0.049]},
        {"kind": "text", "text": "Pポイントを使用して交換しますか？", "box": [0.067, 0.544, 0.561, 0.025]},
        {"kind": "button", "text": "交換", "box": [0.518, 0.877, 0.356, 0.058]},
    ]
    assert check_tap(noisy_confirm, "交換", "confirm 相談 exchange")["decision"] == "allow"

    # Permanent メモリー deletion MUST remain hard-blocked even if `キャンセル` + `P 100` appear.
    mem_delete = [
        {"kind": "text", "text": "メモリー", "box": [0.05, 0.03, 0.2, 0.04]},
        {"kind": "button", "text": "キャンセル", "box": [0.126, 0.875, 0.356, 0.062]},
        {"kind": "button", "text": "削除", "box": [0.518, 0.877, 0.356, 0.058]},
        {"kind": "button", "text": "P 100", "box": [0.6, 0.925, 0.193, 0.025]},
    ]
    assert classify_danger(mem_delete).dangerous is True
    assert classify_danger(mem_delete).in_consult_shop is False
    with pytest.raises(GuardBlocked):
        check_tap(mem_delete, "削除", "must block permanent memory delete")


def test_generated_memory_detail_allows_next_and_blocks_destructive_taps_and_dialogs():
    gen_mem_detail = [
        {"kind": "button", "text": "10", "box": [0.002, 0.202, 0.144, 0.053]},
        {"kind": "button", "text": "メモリー変換", "box": [0.032, 0.327, 0.243, 0.038]},
        {"kind": "button", "text": "プロデュース", "box": [0.132, 0.467, 0.367, 0.04]},
        {"kind": "button", "text": "ステージ", "box": [0.504, 0.467, 0.367, 0.04]},
        {"kind": "button", "text": "中間試験/1次オーディション後に獲得", "box": [0.42, 0.526, 0.517, 0.025]},
        {"kind": "button", "text": "センスのみ", "box": [0.328, 0.597, 0.232, 0.026]},
        {"kind": "icon", "text": "再生成", "box": [0.111, 0.83, 0.126, 0.088]},
        {"kind": "button", "text": "次へ", "box": [0.335, 0.877, 0.332, 0.058]},
        {"kind": "text", "text": "B+", "box": [0.03, 0.019, 0.169, 0.083]},
        {"kind": "text", "text": "Agitato", "box": [0.161, 0.381, 0.135, 0.026]},
        {"kind": "text", "text": "プロデュース履歴", "box": [0.72, 0.389, 0.235, 0.026]},
        {"kind": "text", "text": "葛城リーリヤ", "box": [0.163, 0.403, 0.287, 0.031]},
        {"kind": "text", "text": "獲得可能スキルカード", "box": [0.061, 0.524, 0.335, 0.021]},
        {"kind": "text", "text": "エキサイト+", "box": [0.274, 0.555, 0.23, 0.028]},
        {"kind": "text", "text": "アビリティ", "box": [0.057, 0.714, 0.174, 0.027]},
        {"kind": "text", "text": "あと1回可能", "box": [0.03, 0.86, 0.174, 0.022]},
        {"kind": "text", "text": "メモリーー覧", "box": [0.726, 0.894, 0.183, 0.025]},
    ]
    rep = classify_danger(gen_mem_detail)
    assert rep.dangerous is False
    assert check_tap(gen_mem_detail, "次へ", "advance generated memory detail")["decision"] == "allow"

    for bad_label in ("メモリー変換", "再生成", "変換", "削除", "売却"):
        with pytest.raises(GuardBlocked) as ei:
            check_tap(gen_mem_detail, bad_label, "must block destructive tap")
        assert ei.value.category == "destructive_action"

    confirm_dialog = list(gen_mem_detail) + [
        {"kind": "dialog", "text": "メモリー変換確認", "box": [0.04, 0.45, 0.92, 0.45]},
        {"kind": "button", "text": "キャンセル", "box": [0.13, 0.87, 0.35, 0.06]},
        {"kind": "button", "text": "変換する", "box": [0.52, 0.87, 0.35, 0.06]},
    ]
    dlg_rep = classify_danger(confirm_dialog)
    assert dlg_rep.dangerous is True
    assert "destructive_action" in dlg_rep.categories
    with pytest.raises(GuardBlocked):
        check_tap(confirm_dialog, "次へ", "must block when convert confirm dialog is open")


def test_live_clipped_home_screen_safe_for_produce_but_blocks_shop_pass_jewel():
    """Exact live Home-screen OCR capture with clipped `ホー` / `ガシ` bottom nav."""
    raw_items = [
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
    ]
    live_home = View([El(kind=k, box=tuple(b), text=t) for k, t, b in raw_items], ts=3000.0)

    rep = classify_danger(live_home)
    assert rep.dangerous is False
    assert rep.categories == ()

    assert check_tap(live_home, "プロデュース中", "resume produce")["decision"] == "allow"

    for label, reason, expected_cat in (
        ("ショップ", "open shop", "premium_shop"),
        ("パス", "open pass", "real_money"),
        ("ジュエル", "tap jewel banner", "jewel_spend"),
        ("1回きりお得!", "tap promo banner", "jewel_spend"),
        ("ガシャ", "open gacha", "gacha"),
        ("ガシ", "open clipped gacha", "gacha"),
    ):
        with pytest.raises(GuardBlocked) as exc:
            check_tap(live_home, label, reason)
        assert exc.value.category == expected_cat


def test_zero_yen_skill_card_name_allowed_while_real_prices_hard_block():
    """Skill card `費用0円愛情MAX(+)` must not false-positive as `real_money`, while real prices still block."""
    for card_name in ("費用0円愛情MAX", "費用0円愛情MAX+", "费用0円爱情MAX+"):
        card_picker = _view(
            ("text", "スキルカード獲得"),
            ("text", card_name),
            ("text", "好印象+4"),
            ("button", "決定"),
        )
        rep = classify_danger(card_picker)
        assert rep.dangerous is False, f"{card_name!r} triggered {rep.matches}"
        assert check_tap(card_picker, "決定", "pick skill card")["decision"] == "allow"

    mem_detail = [
        {"kind": "button", "text": "メモリー変換", "box": [0.032, 0.327, 0.243, 0.038]},
        {"kind": "text", "text": "獲得可能スキルカード", "box": [0.061, 0.524, 0.335, 0.021]},
        {"kind": "text", "text": "費用0円愛情MAX+", "box": [0.274, 0.555, 0.28, 0.028]},
        {"kind": "text", "text": "アビリティ", "box": [0.057, 0.714, 0.174, 0.027]},
        {"kind": "button", "text": "次へ", "box": [0.335, 0.877, 0.332, 0.058]},
    ]
    assert classify_danger(mem_detail).dangerous is False
    assert check_tap(mem_detail, "次へ", "advance memory detail")["decision"] == "allow"

    for price in ("120円", "¥1,000", "10,000円", "$0.99", "480円", "JPY 120", "$4.99"):
        scene = _view(("text", "パック詳細"), ("text", price), ("button", "決定"))
        rep = classify_danger(scene)
        assert rep.dangerous is True, f"{price!r} should hard-block"
        assert "real_money" in rep.categories
        with pytest.raises(GuardBlocked) as exc:
            check_tap(scene, "決定", "must block real price")
        assert exc.value.category == "real_money"


def test_idol_select_ocr_merged_badge_digits_not_real_money_while_real_iap_prices_block():
    """RapidOCR merging card level badges into `￥6176881882`/`￥68176881882` on `1. アイドル選択` must not false-block."""
    for ocr_noise in ("￥6176881882", "￥68176881882"):
        idol_select = View(
            [
                El(kind="text", box=(0.05, 0.03, 0.35, 0.04), text="1. アイドル選択"),
                El(kind="text", box=(0.217, 0.732, 0.522, 0.057), text=ocr_noise),
                El(kind="button", box=(0.55, 0.88, 0.35, 0.06), text="次へ"),
            ],
            ts=4000.0,
        )
        rep = classify_danger(idol_select)
        assert rep.dangerous is False, f"{ocr_noise!r} triggered {rep.matches}"
        assert check_tap(idol_select, "次へ", "advance idol select")["decision"] == "allow"

    for price in ("120円", "3000円", "10,000円", "¥1,000", "¥10,000", "$0.99", "$99.99"):
        scene = _view(("text", "パック詳細"), ("text", price), ("button", "決定"))
        rep = classify_danger(scene)
        assert rep.dangerous is True, f"{price!r} should hard-block"
        assert "real_money" in rep.categories
        with pytest.raises(GuardBlocked) as exc:
            check_tap(scene, "決定", "must block real price")
        assert exc.value.category == "real_money"


def test_live_week13_selected_consult_delete_picker_allowed():
    """Exact live Week 13 OCR after selecting a skill card on the in-produce `相談` `削除` picker."""
    raw_items = [
        ("button", "削除", "secondary", [0.0, 0.022, 0.396, 0.044]),
        ("button", "キャンセル", "secondary", [0.128, 0.876, 0.354, 0.062]),
        ("button", "削除", "primary", [0.52, 0.878, 0.356, 0.058]),
        ("button", "P", "dim", [0.602, 0.926, 0.056, 0.025]),
        ("button", "100", "dim", [0.657, 0.926, 0.137, 0.025]),
        ("text", "ステージングの基本", None, [0.269, 0.081, 0.37, 0.028]),
        ("text", "好調が2ターン以上の場合、使用可", None, [0.33, 0.122, 0.531, 0.024]),
        ("text", "パラメータ+10（", None, [0.294, 0.15, 0.319, 0.024]),
        ("text", "強化確認", None, [0.091, 0.212, 0.122, 0.025]),
        ("text", "レッスン中1回", None, [0.269, 0.207, 0.228, 0.024]),
        ("tile", "ステージングの基本", None, [0.05, 0.085, 0.2, 0.113]),
        ("tile", "大胆不敵", None, [0.724, 0.655, 0.167, 0.094]),
        ("tile", "パンプアップ", None, [0.315, 0.31, 0.167, 0.094]),
        ("tile", "国民的アイドル", None, [0.317, 0.771, 0.165, 0.093]),
        ("tile", "無自覚チャーム", None, [0.113, 0.771, 0.165, 0.093]),
        ("tile", "魅惑の視線", None, [0.52, 0.77, 0.165, 0.093]),
        ("tile", "舞台の支配者", None, [0.518, 0.425, 0.169, 0.095]),
    ]
    scene = View(
        [El(kind=k, box=tuple(b), text=t, state=s or "") for k, t, s, b in raw_items],
        ts=5000.0,
    )

    rep = classify_danger(scene)
    assert rep.in_consult_shop is True
    assert rep.dangerous is False

    audit = check_tap(scene, "削除", "confirm skill card delete in 相談")
    assert audit["decision"] == "allow"
    assert audit["in_consult_shop"] is True

    # Even without split `P` / `100` cost pills, the structural picker detector allows `削除`.
    no_cost = View(
        [el for el in scene.elements if el.text not in ("P", "100")],
        ts=5001.0,
    )
    rep_no_cost = classify_danger(no_cost)
    assert rep_no_cost.in_consult_shop is True
    assert rep_no_cost.dangerous is False
    assert check_tap(no_cost, "削除", "delete without cost pills")["decision"] == "allow"

    # Adding a dialog or destructive word must still hard-block `削除`.
    with_dialog = View(
        list(no_cost.elements) + [El(kind="dialog", box=(0.04, 0.45, 0.92, 0.45), text="確認")],
        ts=5002.0,
    )
    assert classify_danger(with_dialog).in_consult_shop is False
    with pytest.raises(GuardBlocked):
        check_tap(with_dialog, "削除", "dialog over delete picker must block")

    with_memory = View(
        list(no_cost.elements) + [El(kind="text", box=(0.1, 0.3, 0.5, 0.04), text="メモリー")],
        ts=5003.0,
    )
    assert classify_danger(with_memory).in_consult_shop is False
    with pytest.raises(GuardBlocked):
        check_tap(with_memory, "削除", "memory delete must block")


def test_consult_strikethrough_sale_price_not_real_money_while_real_usd_and_yen_block():
    """RapidOCR misreading struck-through 相談 P-point sale prices (`P $7 52`, `P $5 30`) must not block."""
    for sale_ocr in ("P $7 52", "P $5 30", "P$7 52", "Ppt $7 52", "$7 52"):
        consult = View(
            [
                El(kind="button", box=(0.044, 0.019, 0.222, 0.092), text="相談"),
                El(kind="text", box=(0.35, 0.02, 0.25, 0.03), text="950 審查基准"),
                El(kind="text", box=(0.65, 0.02, 0.04, 0.03), text="P"),
                El(kind="text", box=(0.70, 0.02, 0.10, 0.03), text="700"),
                El(kind="text", box=(0.10, 0.42, 0.20, 0.03), text=sale_ocr),
                El(kind="button", box=(0.335, 0.819, 0.332, 0.058), text="交換する"),
                El(kind="button", box=(0.785, 0.817, 0.215, 0.062), text="終了"),
            ],
            ts=6000.0,
        )
        rep = classify_danger(consult)
        assert rep.dangerous is False, f"{sale_ocr!r} triggered {rep.matches}"
        assert rep.in_consult_shop is True
        assert check_tap(consult, "交換する", "buy discounted item in 相談")["decision"] == "allow"

    for price in (
        "$0.99",
        "$4.99",
        "$9.99",
        "$99.99",
        "USD 10",
        "USD 9.99",
        "$10",
        "$10 USD",
        "120円",
        "¥1,000",
        "10,000円",
    ):
        scene = _view(("text", "パック詳細"), ("text", price), ("button", "決定"))
        rep = classify_danger(scene)
        assert rep.dangerous is True, f"{price!r} should hard-block"
        assert "real_money" in rep.categories
        with pytest.raises(GuardBlocked) as exc:
            check_tap(scene, "決定", "must block real price")
        assert exc.value.category == "real_money"


def test_noisy_dialog_title_resolves_header_and_blocks_unknown_or_missing_headers():
    """Live Week 14 `dialog 「+」` / `dialog 「😎」` resolves overlapping `報酬スキップ` header, while unknown/missing headers still block."""
    def _live_reward_skip(dlg_text: str) -> View:
        raw = [
            ("dialog", dlg_text, None, [0.037, 0.642, 0.926, 0.265]),
            ("button", "残す", "dim", [0.322, 0.542, 0.356, 0.062]),
            ("button", "あと0個選択", "dim", [0.07, 0.556, 0.859, 0.085]),
            ("button", "報酬スキップ", "dim", [0.037, 0.642, 0.767, 0.049]),
            ("button", "メキャンセル", "secondary", [0.126, 0.875, 0.356, 0.062]),
            ("button", "決定", "primary", [0.518, 0.877, 0.356, 0.058]),
            ("text", "対象のPドリンクを獲得せず次へ進みますか？", None, [0.15, 0.717, 0.694, 0.024]),
            ("text", "次回以降表示しない", None, [0.354, 0.771, 0.319, 0.024]),
            ("text", "「メニュー>設定」からいつでも変更できます。", None, [0.183, 0.808, 0.631, 0.026]),
        ]
        return View([El(kind=k, box=tuple(b), text=t, state=s or "") for k, t, s, b in raw], ts=7000.0)

    # Frame 1 (`+`) and Frame 2 (`😎`) resolve header `報酬スキップ` -> allow `決定`.
    for noise in ("+", "😎"):
        scene = _live_reward_skip(noise)
        assert classify_danger(scene).dangerous is False
        audit = check_tap(scene, "決定", "confirm reward skip")
        assert audit["decision"] == "allow"

    # `dialog 「+」` + unknown header `不明な確認` -> block as `unexpected_popup`.
    unknown_header = View(
        [
            El(kind="dialog", box=(0.037, 0.642, 0.926, 0.265), text="+"),
            El(kind="button", box=(0.037, 0.642, 0.767, 0.049), text="不明な確認", state="dim"),
            El(kind="text", box=(0.15, 0.717, 0.694, 0.024), text="本当に実行しますか？"),
            El(kind="button", box=(0.126, 0.875, 0.356, 0.062), text="キャンセル", state="secondary"),
            El(kind="button", box=(0.518, 0.877, 0.356, 0.058), text="決定", state="primary"),
        ],
        ts=7001.0,
    )
    with pytest.raises(GuardBlocked) as exc:
        check_tap(unknown_header, "決定", "must block unknown header")
    assert exc.value.category == "unexpected_popup"

    # `dialog 「+」` with NO safe header button -> block as `unexpected_popup`.
    no_header = View(
        [
            El(kind="dialog", box=(0.037, 0.642, 0.926, 0.265), text="+"),
            El(kind="text", box=(0.15, 0.717, 0.694, 0.024), text="本当に実行しますか？"),
            El(kind="button", box=(0.126, 0.875, 0.356, 0.062), text="キャンセル", state="secondary"),
            El(kind="button", box=(0.518, 0.877, 0.356, 0.058), text="決定", state="primary"),
        ],
        ts=7002.0,
    )
    with pytest.raises(GuardBlocked) as exc2:
        check_tap(no_header, "決定", "must block noisy dialog without header")
    assert exc2.value.category == "unexpected_popup"


def test_live_20261217_173200_step5_upgrade_pick_preview_toggles_and_adversarial_blocks():
    """Real ProduceGuard allows `20261217-173200` Step 5 (`強化`) with/without `22/36` and tile `[16]`,
    while still hard-blocking all customization modal / danger / destructive overlays.
    """
    raw_items = [
        ("button", "強化", "secondary", [0.0, 0.0219, 0.3944, 0.0437]),
        ("button", "強化確認", "secondary", [0.0481, 0.2073, 0.2074, 0.0385]),
        ("button", "カスタマイズ確認", "secondary", [0.0463, 0.249, 0.2093, 0.0385]),
        ("button", "カスタマイズ確認", "secondary", [0.0463, 0.4406, 0.2093, 0.0385]),
        ("button", "キャンセル", "secondary", [0.1259, 0.875, 0.3556, 0.0625]),
        ("button", "強化", "primary", [0.5222, 0.8771, 0.3519, 0.0583]),
        ("button", "P", "dim", [0.6, 0.925, 0.1926, 0.025]),
        ("text", "22/36", "", [0.4537, 0.0396, 0.1426, 0.0281]),
        ("text", "魅惑のパフォーマンス", "", [0.2611, 0.0802, 0.4148, 0.0312]),
        ("text", "-8", "", [0.8852, 0.0865, 0.0593, 0.026]),
        ("text", "-8", "", [0.2019, 0.1719, 0.0333, 0.0167]),
        ("text", "魅惑のパフォーマンス+", "", [0.2611, 0.3146, 0.4426, 0.0281]),
        ("text", "7", "", [0.8778, 0.3167, 0.0722, 0.0333]),
        ("text", "8", "", [0.2241, 0.6677, 0.0333, 0.0187]),
        ("text", "100", "", [0.6389, 0.9229, 0.1204, 0.0292]),
        ("badge", "", "", [0.2093, 0.3646, 0.0204, 0.0115]),
        ("tile", "アイドル宣言+", "", [0.05, 0.3187, 0.2, 0.1125], "card"),
        ("tile", "魅惑のパフォーマンス", "", [0.05, 0.0854, 0.2, 0.1125], "card"),
        ("tile", "叶えたい夢", "", [0.113, 0.6594, 0.1648, 0.0927], "card"),
        ("tile", "トークタイム", "", [0.5185, 0.7729, 0.1667, 0.0927], "card"),
        ("tile", "視線の基本", "", [0.3148, 0.6583, 0.1667, 0.0938], "card"),
        ("tile", "勢い任せ", "", [0.7222, 0.7729, 0.1667, 0.0917], "card"),
        ("tile", "ポーズの基本", "", [0.7222, 0.6594, 0.1667, 0.0938], "card"),
        ("tile", "演出計画", "", [0.3167, 0.7729, 0.1667, 0.0927], "card"),
        ("tile", "楽観的", "", [0.113, 0.774, 0.1648, 0.0917], "card"),
        ("tile", "魅惑のパフォーマンス", "", [0.7241, 0.5448, 0.163, 0.0927], "card"),
        ("tile", "思考の基本", "", [0.5185, 0.6594, 0.1667, 0.0938], "card"),
        ("tile", "ステップの基本", "", [0.1111, 0.5448, 0.1667, 0.0938], "card"),
        ("tile", "スタンドプレ一", "", [0.5185, 0.5437, 0.1648, 0.0938], "card"),
        ("tile", "ステップの基本", "", [0.3074, 0.5448, 0.1741, 0.0927], "card"),
        ("tile", "意地", "", [0.7333, 0.3771, 0.1759, 0.0979], "card"),
        ("tile", "気合十分！", "", [0.5185, 0.3771, 0.1778, 0.0979], "card"),
    ]
    els = [
        El(kind=row[0], box=tuple(row[3]), text=row[1], state=row[2], tile_class=(row[4] if len(row) > 4 else ""))
        for row in raw_items
    ]
    step5 = View(els, ts=1797528774.57)
    no_stamina = View([e for e in els if e.text != "22/36"], ts=step5.ts + 1.0)
    no_tile16 = View([e for e in no_stamina.elements if e.text != "アイドル宣言+"], ts=step5.ts + 2.0)

    for variant in (step5, no_stamina, no_tile16):
        rep = classify_danger(variant)
        assert rep.dangerous is False
        assert rep.in_consult_shop is True
        audit = check_tap(variant, "強化", "preview_upgrade 魅惑のパフォーマンス (100 P)")
        assert audit["decision"] == "allow"
        assert audit["in_consult_shop"] is True

    for kind, text, box in (
        ("text", "カスタマイズ実行確認", (0.04, 0.20, 0.76, 0.05)),
        ("button", "実行する", (0.52, 0.87, 0.35, 0.06)),
        ("button", "カスタマイズする", (0.52, 0.87, 0.35, 0.06)),
        ("button", "決定", (0.52, 0.87, 0.35, 0.06)),
        ("button", "決定する", (0.52, 0.87, 0.35, 0.06)),
        ("button", "はい", (0.52, 0.87, 0.35, 0.06)),
        ("button", "特別指導", (0.04, 0.02, 0.22, 0.09)),
        ("button", "カスタマイズメニュー", (0.04, 0.14, 0.60, 0.05)),
        ("text", "無償ジュエル", (0.10, 0.40, 0.40, 0.03)),
        ("text", "メモリー", (0.10, 0.40, 0.40, 0.03)),
        ("dialog", "カスタマイズ確認", (0.05, 0.30, 0.90, 0.45)),
    ):
        adv = View(list(els) + [El(kind=kind, box=box, text=text)], ts=step5.ts + 3.0)
        with pytest.raises(GuardBlocked):
            check_tap(adv, "強化", f"adversarial {text} must block")


def test_live_20261217_191600_step7_delete_pick_modal_and_free_pickers_with_adversarial_blocks():
    """Real ProduceGuard allows `20261217-191600` Step 7 (`区削除` + `icon 'カスタマイズ確認'`),
    `スキルカード削除` modal for `勢い任せ+` (with/without preview tile), and free `upgrade_pick`/
    `change_pick` with customizable preview (`in_consult_shop=False`), while hard-blocking all modal/danger overlays.
    """
    adversarial_items = (
        ("text", "カスタマイズ実行確認", (0.04, 0.20, 0.76, 0.05)),
        ("button", "実行する", (0.52, 0.87, 0.35, 0.06)),
        ("button", "カスタマイズする", (0.52, 0.87, 0.35, 0.06)),
        ("button", "決定", (0.52, 0.87, 0.35, 0.06)),
        ("button", "決定する", (0.52, 0.87, 0.35, 0.06)),
        ("button", "はい", (0.52, 0.87, 0.35, 0.06)),
        ("button", "OK", (0.52, 0.87, 0.35, 0.06)),
        ("button", "特別指導", (0.04, 0.02, 0.22, 0.09)),
        ("button", "カスタマイズメニュー", (0.04, 0.14, 0.60, 0.05)),
        ("text", "無償ジュエル", (0.10, 0.40, 0.40, 0.03)),
        ("text", "メモリー", (0.10, 0.40, 0.40, 0.03)),
        ("dialog", "カスタマイズ確認", (0.05, 0.30, 0.90, 0.45)),
    )

    def _assert_adversarial(els, label, reason):
        for kind, text, box in adversarial_items:
            adv = View(list(els) + [El(kind=kind, box=box, text=text)], ts=1797535010.0)
            with pytest.raises(GuardBlocked):
                check_tap(adv, label, f"{reason}: adversarial {text}")

    # 1. Exact live `20261217-191600` Step 7 (`scene-007.png`).
    raw_step7 = [
        ("button", "区削除", "secondary", [0.0, 0.0219, 0.3944, 0.0437]),
        ("icon", "カスタマイズ確認", "", [0.0537, 0.1323, 0.1944, 0.1052]),
        ("button", "キャンセル", "secondary", [0.1259, 0.875, 0.3556, 0.0625]),
        ("button", "削除", "primary", [0.5222, 0.8771, 0.3519, 0.0583]),
        ("button", "P 100", "dim", [0.6, 0.925, 0.1926, 0.025]),
        ("text", "勢い任せ+", "", [0.263, 0.0813, 0.1981, 0.0292]),
        ("text", "パラメータ+9", "", [0.2907, 0.1208, 0.2574, 0.025]),
        ("text", "好調状態の場合、", "", [0.3852, 0.1458, 0.2722, 0.0302]),
        ("text", "集中+4", "", [0.7259, 0.149, 0.1278, 0.026]),
        ("text", "8", "", [0.2241, 0.5479, 0.0333, 0.0187]),
        ("badge", "", "", [0.2093, 0.1313, 0.0204, 0.0115]),
        ("tile", "勢い任せ", "", [0.05, 0.0854, 0.2, 0.1125], "card"),
        ("tile", "大声援", "", [0.3167, 0.7698, 0.1648, 0.0927], "card"),
        ("tile", "無自覚チャーム", "", [0.5204, 0.7698, 0.1648, 0.0927], "card"),
        ("tile", "ステップの基本", "", [0.113, 0.3104, 0.1648, 0.0938], "card"),
        ("tile", "ステップの基本", "", [0.3148, 0.3104, 0.1667, 0.0927], "card"),
        ("tile", "勢い任せ", "", [0.7241, 0.3104, 0.1648, 0.0938], "card"),
    ]
    step7_els = [
        El(kind=r[0], box=tuple(r[3]), text=r[1], state=r[2], tile_class=(r[4] if len(r) > 4 else ""))
        for r in raw_step7
    ]
    step7 = View(step7_els, ts=1797535004.19)
    rep7 = classify_danger(step7)
    assert rep7.dangerous is False
    assert rep7.in_consult_shop is True
    audit7 = check_tap(step7, "削除", "confirm selected deletion preview 勢い任せ+")
    assert audit7["decision"] == "allow"
    assert audit7["in_consult_shop"] is True
    _assert_adversarial(step7_els, "削除", "step7")

    # 2. `スキルカード削除` modal for `勢い任せ+` with `icon`/`button` `カスタマイズ確認` (with/without tile).
    modal_with_tile = [
        El(kind="button", box=(0.0, 0.0219, 0.3944, 0.0437), text="削除", state="dim"),
        El(kind="icon", box=(0.0537, 0.1323, 0.1944, 0.1052), text="カスタマイズ確認"),
        El(kind="button", box=(0.037, 0.4562, 0.7685, 0.05), text="スキルカード削除", state="dim"),
        El(kind="button", box=(0.0778, 0.6083, 0.8463, 0.1406), text="勢い任せ+ パラメータ+9 好調状態の場合、集中+4", state="secondary"),
        El(kind="button", box=(0.1259, 0.875, 0.3556, 0.0625), text="キャンセル", state="secondary"),
        El(kind="button", box=(0.5222, 0.8771, 0.3519, 0.0583), text="削除", state="primary"),
        El(kind="text", box=(0.0685, 0.5312, 0.7926, 0.025), text="Pポイントを使用してスキルカードを削除しますか?"),
        El(kind="text", box=(0.4315, 0.7833, 0.087, 0.026), text="480"),
        El(kind="text", box=(0.5574, 0.7875, 0.0389, 0.0177), text="→"),
        El(kind="text", box=(0.6463, 0.7854, 0.0796, 0.0229), text="380"),
        El(kind="tile", box=(0.05, 0.0854, 0.2, 0.1125), text="勢い任せ", tile_class="card"),
        El(kind="tile", box=(0.0944, 0.6177, 0.1796, 0.1), text="勢い任せ", tile_class="card"),
    ]
    modal_no_tile = [e for e in modal_with_tile if not (e.kind == "tile" and e.box[1] < 0.20)]
    modal_dim_btn = list(modal_no_tile)
    modal_dim_btn[1] = El(kind="button", box=(0.0463, 0.249, 0.2093, 0.0385), text="カスタマイズ確認", state="dim")
    for els in (modal_with_tile, modal_no_tile, modal_dim_btn):
        v_modal = View(els, ts=1797535006.0)
        audit_m = check_tap(v_modal, "削除", "confirm delete payment")
        assert audit_m["decision"] == "allow"
        assert audit_m["in_consult_shop"] is True
        _assert_adversarial(els, "削除", "delete_modal")

    # 3. Free `upgrade_pick` and `change_pick` with customizable preview (`in_consult_shop=False`).
    free_up_els = [
        El(kind="button", box=(0.0, 0.0219, 0.3944, 0.0437), text="図強化", state="secondary"),
        El(kind="icon", box=(0.0537, 0.1323, 0.1944, 0.1052), text="カスタマイズ確認"),
        El(kind="button", box=(0.1259, 0.875, 0.3556, 0.0625), text="キャンセル", state="secondary"),
        El(kind="button", box=(0.5222, 0.8771, 0.3519, 0.0583), text="強化", state="primary"),
        El(kind="text", box=(0.263, 0.0813, 0.1981, 0.0292), text="勢い任せ"),
        El(kind="tile", box=(0.05, 0.0854, 0.2, 0.1125), text="勢い任せ", tile_class="card"),
        El(kind="tile", box=(0.7241, 0.3104, 0.1648, 0.0938), text="勢い任せ", tile_class="card"),
        El(kind="tile", box=(0.113, 0.3104, 0.1648, 0.0938), text="ステップの基本", tile_class="card"),
    ]
    audit_free_up = check_tap(View(free_up_els, ts=1797535007.0), "強化", "confirm free upgrade")
    assert audit_free_up["decision"] == "allow"
    assert audit_free_up["in_consult_shop"] is False
    _assert_adversarial(free_up_els, "強化", "free_upgrade_pick")

    free_chg_els = [
        El(kind="button", box=(0.0, 0.0219, 0.3944, 0.0437), text="口チェンジ", state="secondary"),
        El(kind="icon", box=(0.0537, 0.1323, 0.1944, 0.1052), text="カスタマイズ確認"),
        El(kind="button", box=(0.1259, 0.875, 0.3556, 0.0625), text="キャンセル", state="secondary"),
        El(kind="button", box=(0.5222, 0.8771, 0.3519, 0.0583), text="チェンジ", state="primary"),
        El(kind="text", box=(0.263, 0.0813, 0.1981, 0.0292), text="勢い任せ+"),
        El(kind="tile", box=(0.05, 0.0854, 0.2, 0.1125), text="勢い任せ", tile_class="card"),
        El(kind="tile", box=(0.7241, 0.3104, 0.1648, 0.0938), text="勢い任せ", tile_class="card"),
        El(kind="tile", box=(0.113, 0.3104, 0.1648, 0.0938), text="ステップの基本", tile_class="card"),
    ]
    audit_free_chg = check_tap(View(free_chg_els, ts=1797535008.0), "チェンジ", "confirm free change")
    assert audit_free_chg["decision"] == "allow"
    assert audit_free_chg["in_consult_shop"] is False
    _assert_adversarial(free_chg_els, "チェンジ", "free_change_pick")


def test_live_20261218_073734_step1_idol_badge_yen_fp_and_negative_safety():
    """Exact `20261218-073734` `1.アイドル選択` OCR with `￥681` (`✦6 ✿1` badge misread) is
    allowed, while `￥681` / `￥160` on a dialog, shop/purchase screen, or Home/unknown screen
    still hard-blocks as `real_money`.
    """
    live_els = [
        El(kind="icon", box=(0.8593, 0.1521, 0.1074, 0.101), text="35"),
        El(kind="icon", box=(0.0074, 0.3844, 0.1389, 0.0729), text="Pアイドル"),
        El(kind="button", box=(0.4574, 0.5698, 0.1759, 0.0281), text="プラン ALL", state="dim"),
        El(kind="button", box=(0.6574, 0.5698, 0.1926, 0.0281), text="特訓段階", state="dim"),
        El(kind="icon", box=(0.2315, 0.6594, 0.2111, 0.1219), text="￥681", badge=True),
        El(kind="button", box=(0.0333, 0.8292, 0.2593, 0.0437), text="ll 育成情報", state="secondary"),
        El(kind="button", box=(0.7074, 0.8292, 0.2556, 0.0437), text="国 編成詳細", state="secondary"),
        El(kind="text", box=(0.0296, 0.0271, 0.1981, 0.0208), text="1.アイドル選択"),
        El(kind="text", box=(0.6704, 0.0771, 0.3019, 0.0458), text="花海佑芽"),
        El(kind="text", box=(0.7685, 0.1771, 0.0944, 0.0229), text="親愛度"),
    ]
    v_live = View(live_els, ts=1797579457.5)
    assert not v_live.dialog
    rep = classify_danger(v_live)
    assert rep.dangerous is False
    assert "real_money" not in rep.categories
    audit = check_tap(v_live, "次のアイドル", "step idol carousel toward 葛城リーリヤ【白線】")
    assert audit["decision"] == "allow"

    # Live `20261219-075419` & merged carousel badge strip regressions (`￥1388`,
    # `￥38231:08080`, `￥388231000`) on non-dialog `1.アイドル選択` must also be allowed.
    for badge_text, badge_box in (
        ("￥1388", (0.05, 0.6646, 0.1556, 0.1083)),
        ("￥38231:08080", (0.2148, 0.7271, 0.7426, 0.0594)),
        ("￥388231000", (0.2148, 0.7271, 0.7426, 0.0594)),
    ):
        live_var_els = [
            El(kind="icon", box=badge_box, text=badge_text)
            if e.text == "￥681"
            else e
            for e in live_els
        ]
        v_live_var = View(live_var_els, ts=1797666899.2)
        assert not v_live_var.dialog
        rep_var = classify_danger(v_live_var)
        assert rep_var.dangerous is False
        assert "real_money" not in rep_var.categories
        audit_var = check_tap(
            v_live_var, "次のアイドル", "step idol carousel toward 葛城リーリヤ【Agitato】"
        )
        assert audit_var["decision"] == "allow"

    for price in ("￥681", "￥1388", "￥38231:08080", "￥160"):
        # Dialog overlay on top of step1_idol (`v.dialog` truthy) MUST hard-block `[real_money]`.
        dlg_els = [
            El(kind="icon", box=(0.2315, 0.6594, 0.2111, 0.1219), text=price)
            if e.text == "￥681"
            else e
            for e in live_els
        ] + [El(kind="dialog", box=(0.08, 0.28, 0.84, 0.44), text="確認")]
        v_dlg = View(dlg_els, ts=1797579458.0)
        assert v_dlg.dialog
        with pytest.raises(GuardBlocked) as exc_dlg:
            check_tap(v_dlg, "次へ", "must block dialog price")
        assert exc_dlg.value.category == "real_money"

        # Shop / purchase screen MUST hard-block `[real_money]`.
        v_shop = View(
            [
                El(kind="text", box=(0.05, 0.03, 0.30, 0.04), text="ショップ"),
                El(kind="text", box=(0.2315, 0.6594, 0.2111, 0.1219), text=price),
                El(kind="button", box=(0.55, 0.85, 0.35, 0.06), text="購入する"),
            ],
            ts=1797579459.0,
        )
        rep_shop = classify_danger(v_shop)
        assert rep_shop.dangerous is True
        assert "real_money" in rep_shop.categories

        # Home screen and unknown screen MUST hard-block `[real_money]`.
        v_home = View(
            [
                El(kind="text", box=(0.70, 0.72, 0.25, 0.05), text="プロデュース"),
                El(kind="text", box=(0.05, 0.30, 0.20, 0.04), text="ミッション"),
                El(kind="text", box=(0.42, 0.90, 0.16, 0.05), text="ホーム"),
                El(kind="text", box=(0.22, 0.90, 0.16, 0.05), text="アイドル"),
                El(kind="text", box=(0.62, 0.90, 0.16, 0.05), text="コンテスト"),
                El(kind="text", box=(0.2315, 0.6594, 0.2111, 0.1219), text=price),
            ],
            ts=1797579460.0,
        )
        assert "real_money" in classify_danger(v_home).categories

        v_unknown = View(
            [
                El(kind="text", box=(0.05, 0.03, 0.35, 0.04), text="お知らせ"),
                El(kind="text", box=(0.2315, 0.6594, 0.2111, 0.1219), text=price),
                El(kind="button", box=(0.55, 0.88, 0.35, 0.06), text="次へ"),
            ],
            ts=1797579461.0,
        )
        assert "real_money" in classify_danger(v_unknown).categories


def test_produce_resume_cloud_saved_modal_allows_resume_and_blocks_retire():
    """`プロデュース再開` with `データ保存中` + informational notice allows `再開する` but blocks `リタイア`."""
    resume_modal = View(
        [
            El(kind="button", box=(0.037, 0.175, 0.7685, 0.05), text="プロデュース再開", state="dim"),
            El(kind="button", box=(0.6981, 0.1833, 0.2222, 0.0333), text="リタイア", state="secondary"),
            El(kind="button", box=(0.0741, 0.2875, 0.8537, 0.125), text="3/18週目 定期公演『初』", state="dim"),
            El(kind="button", box=(0.0741, 0.4729, 0.8537, 0.0427), text="[Agitato]葛城リーリヤ", state="secondary"),
            El(kind="button", box=(0.0722, 0.7042, 0.2593, 0.0302), text="データ保存中", state="primary"),
            El(kind="button", box=(0.1278, 0.876, 0.3537, 0.0625), text="× キャンセル", state="secondary"),
            El(kind="button", box=(0.5204, 0.876, 0.3556, 0.0615), text="再開する", state="primary"),
            El(kind="text", box=(0.0685, 0.7406, 0.8056, 0.0198), text="中断データを保存しているプロデュースです。他の端末でもプロ"),
            El(kind="text", box=(0.0685, 0.7583, 0.4611, 0.0219), text="デュースを再開することができます。"),
            El(kind="text", box=(0.0685, 0.7781, 0.6815, 0.0208), text="中断データはプロデュースを再開すると破棄されます。"),
            El(kind="text", box=(0.0685, 0.7969, 0.8352, 0.0208), text="再度保存する場合はプロデュース中に「保存して中断」を選択して"),
            El(kind="text", box=(0.0685, 0.8135, 0.137, 0.024), text="ください。"),
        ],
        ts=1797706744.0,
    )

    rep = classify_danger(resume_modal)
    assert rep.dangerous is False
    assert rep.categories == ()

    guard = ProduceGuard()
    audit = guard.check_tap(resume_modal, "再開する", "resume cloud-saved produce")
    assert audit["decision"] == "allow"

    with pytest.raises(GuardBlocked) as exc_retire:
        guard.check_tap(resume_modal, "リタイア", "must never tap retire")
    assert exc_retire.value.category == "destructive_action"

    # `リタイア確認` and `データ破棄` outside `プロデュース再開` remain hard-blocked.
    retire_confirm = _view(
        ("dialog", "リタイア確認"),
        ("text", "プロデュースをリタイアしますか？"),
        ("button", "× キャンセル"),
        ("button", "はい"),
    )
    rep_retire = classify_danger(retire_confirm)
    assert rep_retire.dangerous is True
    assert "destructive_action" in rep_retire.categories
    with pytest.raises(GuardBlocked):
        guard.check_tap(retire_confirm, "はい", "confirm retire")

    data_discard = _view(
        ("dialog", "データ破棄"),
        ("text", "中断データを破棄しますか？"),
        ("button", "× キャンセル"),
        ("button", "決定"),
    )
    rep_discard = classify_danger(data_discard)
    assert rep_discard.dangerous is True
    assert "destructive_action" in rep_discard.categories
    with pytest.raises(GuardBlocked):
        guard.check_tap(data_discard, "決定", "discard data")


def test_consult_acquired_card_reveal_dismiss_allowed_over_dimmed_shop_bar():
    """Guard allows dismissing `seq=1765` `前途洋々` reveal over dimmed `相談` controls."""
    reveal = View(
        [
            El(kind="button", box=(0.0444, 0.0187, 0.2222, 0.0917), text="相談", state="secondary"),
            El(kind="button", box=(0.7333, 0.0187, 0.2222, 0.0917), text="審查基準 300", state="secondary"),
            El(kind="button", box=(0.0667, 0.3031, 0.2074, 0.0385), text="カスタマイズ確認", state="secondary"),
            El(kind="text", box=(0.4463, 0.6667, 0.1537, 0.0281), text="前途洋々"),
            El(kind="text", box=(0.1426, 0.7135, 0.2593, 0.025), text="パラメータ+8"),
            El(kind="text", box=(0.2389, 0.7396, 0.1333, 0.0292), text="元気+7"),
            El(kind="button", box=(0.0815, 0.8063, 0.1407, 0.025), text="あと1回", state="dim"),
            El(kind="button", box=(0.0259, 0.8313, 0.2537, 0.0312), text="リフレッシュ", state="secondary"),
            El(kind="button", box=(0.3333, 0.8167, 0.3333, 0.0625), text="交換する", state="dim"),
            El(kind="button", box=(0.7852, 0.8167, 0.2148, 0.0625), text="終了", state="dim"),
            El(kind="tile", box=(0.3556, 0.4292, 0.2907, 0.1854), text="前途洋々", tile_class="card"),
        ],
        ts=1797883106.8092027,
    )
    rep = classify_danger(reveal)
    assert rep.dangerous is False
    assert rep.in_consult_shop is True
    assert rep.categories == ()

    guard = ProduceGuard()
    audit = guard.check_tap(reveal, "前途洋々", "acknowledge confirmed 相談 card 前途洋々")
    assert audit["decision"] == "allow"
    assert audit["in_consult_shop"] is True


def test_caution_pass_word_allows_pastel_and_blocks_real_passes():
    """`パス` caution keyword allows `パステル気分`/`パステルカラー`/`N.I.Aパスケース` but blocks real passes/passwords."""
    guard = ProduceGuard()
    for benign in ("パステル気分", "パステル気分+", "パステルカラー", "N.I.Aパスケース"):
        scene = View(
            [
                El(kind="text", box=(0.06, 0.14, 0.34, 0.02), text="獲得可能スキルカード"),
                El(kind="text", box=(0.27, 0.17, 0.43, 0.03), text="魅惑のパフォーマンス+"),
                El(kind="tile", box=(0.05, 0.93, 0.11, 0.06), text=benign, tile_class="card"),
                El(kind="button", box=(0.52, 0.88, 0.35, 0.06), text="決定", state="primary"),
            ],
            ts=6000.0,
        )
        res = guard.check_tap(scene, "決定", "put memory #25 in slot 2 of preset 20")
        assert res["decision"] == "allow", f"{benign!r} should be allowed"

    for caution in (
        "パス",
        "プレミアムパス",
        "シーズンパス",
        "初星パス",
        "ミッションパス",
        "パス購入",
        "パスを購入",
        "パスワード",
        "パスコード",
        "パステル気分とプレミアムパス",
    ):
        scene = View(
            [
                El(kind="text", box=(0.20, 0.40, 0.60, 0.04), text=caution),
                El(kind="button", box=(0.52, 0.88, 0.35, 0.06), text="決定", state="primary"),
            ],
            ts=6001.0,
        )
        with pytest.raises(GuardBlocked):
            guard.check_tap(scene, "決定", "must block real pass")


def test_w3_change_pick_customize_preview_pill_allows_and_real_training_modal_blocks():
    """Run #19 W3 `change_pick` with `ニチェンジ` header, `カスタマイズ確認` pill, and dropped bottom
    button allows tile/confirm taps (`in_consult_shop=False`), while real `カスタマイズ実行確認`
    modals remain strictly blocked."""
    guard = ProduceGuard()
    scene = View(
        [
            El(kind="button", box=(0.0, 0.0219, 0.3944, 0.0437), text="ニチェンジ", state="secondary"),
            El(kind="button", box=(0.0463, 0.2083, 0.2093, 0.0375), text="カスタマイズ確認", state="secondary"),
            El(kind="text", box=(0.2648, 0.0813, 0.3611, 0.0281), text="シュプレヒコール+"),
            El(kind="tile", box=(0.05, 0.0854, 0.2, 0.1125), text="シュプレヒコール", tile_class="card"),
            El(kind="tile", box=(0.7241, 0.3104, 0.1667, 0.0927), text="シュプレヒコール", tile_class="card"),
            El(kind="tile", box=(0.5204, 0.3115, 0.1648, 0.0927), text="エキサイト", tile_class="card"),
        ],
        ts=6100.0,
    )
    res = guard.check_tap(scene, "シュプレヒコール", "change シュプレヒコール+ (delta=+1092.0)")
    assert res["decision"] == "allow"
    assert res["in_consult_shop"] is False

    real_modal = View(
        [
            El(kind="button", box=(0.037, 0.1417, 0.7685, 0.05), text="カスタマイズ実行確認", state="secondary"),
            El(kind="text", box=(0.15, 0.45, 0.70, 0.04), text="Pポイントを消費してカスタマイズしますか？"),
            El(kind="button", box=(0.52, 0.87, 0.35, 0.06), text="実行する", state="primary"),
        ],
        ts=6101.0,
    )
    with pytest.raises(GuardBlocked) as exc_info:
        guard.check_tap(real_modal, "実行する", "unverified training confirm")
    assert exc_info.value.category == "blind_confirm"


def test_w17_consult_pdrink_reveal_overlay_allows_and_real_modals_block():
    """Run #20 W17 (`20261227-234228-初-legend-葛城リーリヤ_Agitato_` step 236):
    `popup_reward` P-drink acquisition reveal overlaid on `相談` obscures the lower shelf
    tiles and `交換する`/`リフレッシュ`, leaving the top-left `相談` header -> `祝福` preview
    tile -> `カスタマイズ確認` toggle visible in the background. Dismissing the reveal must be
    allowed, while real `カスタマイズ実行確認` / `相談` confirm modals remain strictly blocked."""
    guard = ProduceGuard()
    elements = [
        El(kind="button", box=(0.0444, 0.0187, 0.2222, 0.0917), text="相談", state="secondary"),
        El(kind="button", box=(0.7333, 0.0187, 0.2222, 0.0917), text="審查基準 950", state="secondary"),
        El(kind="icon", box=(0.1352, 0.5552, 0.0796, 0.0771), text="SALE"),
        El(kind="button", box=(0.0833, 0.6271, 0.1907, 0.026), text="0", state="dim"),
        El(kind="button", box=(0.1056, 0.6594, 0.7889, 0.0448), text="初星黑酢", state="primary"),
        El(kind="text", box=(0.45, 0.0385, 0.15, 0.0312), text="45/45"),
        El(kind="text", box=(0.5093, 0.0719, 0.1, 0.0312), text="290"),
        El(kind="text", box=(0.2796, 0.1354, 0.1204, 0.0302), text="祝福+"),
        El(kind="text", box=(0.0741, 0.2667, 0.1944, 0.024), text="カスタマイズ確認"),
        El(kind="text", box=(0.2852, 0.2573, 0.2278, 0.0271), text="レッスン中1回"),
        El(kind="text", box=(0.1148, 0.7125, 0.7426, 0.024), text="山札か捨札にあるスキルカードを選択し、手札に"),
        El(kind="text", box=(0.887, 0.8302, 0.0926, 0.0354), text="終了"),
        El(kind="tile", box=(0.0667, 0.1385, 0.2056, 0.1146), text="祝福", tile_class="card"),
    ]
    scene = View(elements, ts=6200.0)
    res = guard.check_tap(scene, "初星黑酢", "dismiss P-drink acquisition reveal (初星黒酢)")
    assert res["decision"] == "allow"
    assert res["in_consult_shop"] is True

    # Real `カスタマイズ実行確認` modal over `相談` MUST remain strictly blocked.
    with pytest.raises(GuardBlocked) as exc_exec:
        guard.check_tap(
            View(
                [
                    *elements,
                    El(kind="button", box=(0.037, 0.1417, 0.7685, 0.05), text="カスタマイズ実行確認", state="secondary"),
                    El(kind="button", box=(0.52, 0.87, 0.35, 0.06), text="実行する", state="primary"),
                ],
                ts=6201.0,
            ),
            "実行する",
            "unverified training confirm",
        )
    assert exc_exec.value.category == "blind_confirm"

    # Real `カスタマイズ確認` dialog over `相談` MUST remain strictly blocked.
    with pytest.raises(GuardBlocked) as exc_dlg:
        guard.check_tap(
            View(
                [
                    *elements,
                    El(kind="dialog", box=(0.05, 0.30, 0.90, 0.45), text="カスタマイズ確認"),
                ],
                ts=6202.0,
            ),
            "初星黑酢",
            "must block customize dialog",
        )
    assert exc_dlg.value.category == "blind_confirm"

    # Modal with `キャンセル` over `相談` MUST remain strictly blocked.
    with pytest.raises(GuardBlocked) as exc_cancel:
        guard.check_tap(
            View(
                [
                    *elements,
                    El(kind="button", box=(0.12, 0.82, 0.34, 0.06), text="キャンセル", state="secondary"),
                ],
                ts=6203.0,
            ),
            "初星黑酢",
            "must block cancel modal",
        )
    assert exc_cancel.value.category == "blind_confirm"

    # Without the anchoring preview tile below `相談`, fail closed.
    with pytest.raises(GuardBlocked) as exc_no_tile:
        guard.check_tap(
            View([e for e in elements if e.kind != "tile"], ts=6204.0),
            "初星黑酢",
            "must block unanchored customize toggle",
        )
    assert exc_no_tile.value.category == "blind_confirm"


def test_run21_generated_memory_result_with_text_next_safe_but_convert_blocked():
    """Live Run #21 (`seq=32323`): bottom `次へ` emitted as `kind='text'` on Memory result screen."""
    elements = [
        El(kind="button", box=(0.0, 0.3031, 1.0, 0.0708), text="メモリー変換", state="secondary"),
        El(kind="button", box=(0.1315, 0.4667, 0.3667, 0.0396), text="プロデュース", state="secondary"),
        El(kind="button", box=(0.5037, 0.4667, 0.3667, 0.0396), text="ステージ", state="secondary"),
        El(kind="button", box=(0.4204, 0.526, 0.5167, 0.025), text="中間試験/1次オーディション後に獲得", state="primary"),
        El(kind="button", box=(0.3278, 0.5969, 0.2315, 0.026), text="センスのみ", state="secondary"),
        El(
            kind="button",
            box=(0.0963, 0.7688, 0.8185, 0.0677),
            text="【センス専用】ビジュアルレッスン開始 時、70％の確率で 好調1ターン",
            state="secondary",
        ),
        El(kind="text", box=(0.4519, 0.8906, 0.0926, 0.0302), text="次へ"),
        El(kind="text", box=(0.7204, 0.3885, 0.237, 0.026), text="プロデュース履歴"),
        El(kind="text", box=(0.0611, 0.524, 0.3352, 0.0208), text="獲得可能スキルカード"),
        El(kind="text", box=(0.2722, 0.5552, 0.1926, 0.0281), text="天真爛漫+"),
        El(kind="text", box=(0.0574, 0.7365, 0.1722, 0.0271), text="アビリティ"),
        El(kind="text", box=(0.0296, 0.8604, 0.1741, 0.0219), text="あと2回可能"),
        El(kind="text", box=(0.1241, 0.8927, 0.113, 0.026), text="再生成"),
        El(kind="text", box=(0.7296, 0.8948, 0.1796, 0.024), text="メモリーー覧"),
    ]
    view = View(elements, ts=6300.0)
    rep = classify_danger(view)
    assert rep.dangerous is False
    assert check_tap(view, "次へ", "advance memory result")["decision"] == "allow"

    with pytest.raises(GuardBlocked) as exc:
        check_tap(view, "メモリー変換", "must never tap memory convert")
    assert exc.value.category == "destructive_action"

    # Confirmation cue without `dialog` still hard-blocks as `destructive_action`.
    confirm_view = View([*elements, El(kind="text", box=(0.1, 0.5, 0.8, 0.04), text="変換しますか？")], ts=6301.0)
    confirm_rep = classify_danger(confirm_view)
    assert confirm_rep.dangerous is True
    assert "destructive_action" in confirm_rep.categories


def _wave72u_consult_exchange_confirm_view(ts: float = 1798650652.2) -> View:
    """Inline reproduction of `/tmp/speedrun_paused20_scene.json` (Hiro W8 `相談` `交換確認`
    with dimmed background `やる気+6` OCR'd as `や石+6`)."""
    return View(
        [
            El(kind="dialog", box=(0.037, 0.4688, 0.9259, 0.4375), text="交換確認"),
            El(kind="button", box=(0.037, 0.4688, 0.7667, 0.049), text="交換確認", state="dim"),
            El(kind="button", box=(0.1259, 0.875, 0.3556, 0.0625), text="×キャンセル", state="secondary"),
            El(kind="button", box=(0.5222, 0.8771, 0.3519, 0.0583), text="交換", state="primary"),
            El(kind="text", box=(0.4648, 0.0552, 0.1278, 0.025), text="19/27"),
            El(kind="text", box=(0.5111, 0.0844, 0.0963, 0.0302), text="590"),
            El(kind="text", box=(0.2926, 0.1437, 0.1778, 0.0312), text="卜丰×丰+"),
            El(kind="text", box=(0.4241, 0.1833, 0.1667, 0.025), text="好印象+10"),
            El(kind="text", box=(0.4185, 0.2104, 0.15, 0.025), text="や石+6"),
            El(kind="text", box=(0.3, 0.2406, 0.3426, 0.0208), text="重不可レ中1园"),
            El(kind="text", box=(0.0667, 0.5437, 0.5611, 0.025), text="Pポイントを使用して交換しますか？"),
            El(kind="text", box=(0.287, 0.601, 0.1926, 0.0292), text="トキメキ+", badge=True),
            El(kind="text", box=(0.4056, 0.6375, 0.1852, 0.0281), text="好印象+10"),
            El(kind="text", box=(0.4074, 0.6656, 0.1648, 0.0281), text="やる気+6"),
            El(kind="text", box=(0.2796, 0.6927, 0.3722, 0.0292), text="重複不可レッスン中1回"),
            El(kind="text", box=(0.0963, 0.7083, 0.0315, 0.0177), text="P"),
            El(kind="text", box=(0.1593, 0.7052, 0.0778, 0.024), text="150"),
            El(kind="text", box=(0.4296, 0.7812, 0.0889, 0.0271), text="590"),
            El(kind="text", box=(0.55, 0.7854, 0.0463, 0.0208), text="→"),
            El(kind="text", box=(0.6444, 0.7844, 0.0815, 0.0229), text="440"),
            El(kind="tile", box=(0.0944, 0.601, 0.1778, 0.1), text="トキメキ", tile_class="card"),
            El(kind="tile", box=(0.0741, 0.149, 0.2037, 0.1115), text="トキメキ", tile_class="card"),
        ],
        ts=ts,
    )


def test_wave72u_yaruki_ishi_ocr_normalized_in_consult_and_real_ishi_screens_block():
    """Wave 72U: dimmed background `やる気+6` OCR'd as `や石+6` on `相談` `交換確認`
    passes `classify_danger` / `check_tap` / `inspect_produce_screen`, while real `石`
    consumption/recovery/jewel/price/button screens remain strictly blocked."""
    import json
    from pathlib import Path
    from gk.agent import produce
    from gk.agent.produce_guard import (
        sanitize_passive_yaruki_ishi_items,
        sanitize_passive_yaruki_ishi_view,
    )

    v = _wave72u_consult_exchange_confirm_view()
    rep = classify_danger(v)
    assert rep.dangerous is False
    assert rep.in_consult_shop is True
    assert check_tap(v, "交換", "confirm 相談 P-point exchange (トキメキ+)")["decision"] == "allow"

    info = produce.inspect_produce_screen(v)
    assert info.kind == "consult"
    assert info.danger.dangerous is False
    assert info.danger.in_consult_shop is True

    # Full-width `や石＋６` on `text` is also normalized when clean.
    fw_items = [("や石＋６", "text", "", None), ("Pポイントを使用して交換しますか？", "text", "", None)]
    assert sanitize_passive_yaruki_ishi_items(fw_items)[0][0] == "やる気+6"
    v_san = sanitize_passive_yaruki_ishi_view(v)
    assert any(e.text == "やる気+6" and e.box == (0.4185, 0.2104, 0.15, 0.025) for e in v_san.elements)

    # Saved-frame replay when `/tmp/speedrun_paused20_scene.json` is present on the host.
    saved = Path("/tmp/speedrun_paused20_scene.json")
    if saved.exists():
        v_saved = View.parse(json.loads(saved.read_text())["payload"])
        rep_saved = classify_danger(v_saved)
        assert rep_saved.dangerous is False
        assert rep_saved.in_consult_shop is True
        assert produce.inspect_produce_screen(v_saved).kind == "consult"
        assert check_tap(v_saved, "交換", "confirm saved paused20 exchange")["decision"] == "allow"

    # Negative fail-closed tests: every real `石` or disqualified screen MUST stay blocked.
    for label, scene in [
        ("real_ishi_use", ["石を使用して回復しますか？", "はい"]),
        ("real_ishi_consume", ["石を消費して続行しますか？", "決定"]),
        ("real_ishi_ap_refill", ["AP回復", "石50個を消費", "決定"]),
        ("plain_ishi_plus", ["交換確認", "石+6", "Pポイントを使用して交換しますか？"]),
        ("yaruki_ishi_no_plus", ["交換確認", "や石", "Pポイントを使用して交換しますか？"]),
        ("yaruki_ishi_plus_real_ishi", ["交換確認", "や石+6", "石を使用して交換しますか？"]),
        ("yaruki_ishi_on_button", [{"kind": "button", "text": "や石+6"}, {"kind": "text", "text": "使用"}]),
        ("yaruki_ishi_on_dialog", [{"kind": "dialog", "text": "や石+6"}, {"kind": "text", "text": "使用"}]),
    ]:
        r = classify_danger(scene)
        assert r.dangerous is True, f"{label} MUST remain blocked: {r}"

    for bad_cue in (
        "ジュエル",
        "無償ジュエル",
        "有償ジュエル",
        "課金",
        "購入",
        "ショップ",
        "交換所",
        "AP回復",
        "スタミナ回復",
        "ガシャ",
        "3000円",
        "¥500",
        "JPY 1000",
        "USD 10",
    ):
        disqualified = View(
            list(v.elements) + [El(kind="text", box=(0.1, 0.3, 0.4, 0.03), text=bad_cue)],
            ts=v.ts + 1.0,
        )
        # Sanitizer must refuse to rewrite `や石+6` when any disqualifier is present.
        assert sanitize_passive_yaruki_ishi_view(disqualified) is disqualified
        r = classify_danger(disqualified)
        assert r.dangerous is True, f"disqualifier {bad_cue!r} MUST keep scene blocked"


def test_wave72u_mid_consult_exchange_confirm_resume_and_fail_closed():
    """Wave 72U: `_verify_mid_consult_exchange_confirm_resume` verifies a parked `交換確認`
    modal against the preceding `tap_exchange` tap so `resume_campaign` + `scout_scene`
    cleanly confirms `交換`, while rejecting mismatched target/price/balance/history."""
    from gk.agent import produce

    v1 = _wave72u_consult_exchange_confirm_view(ts=1798650652.2)
    v2 = _wave72u_consult_exchange_confirm_view(ts=1798650653.2)
    guard = ProduceGuard()

    def _state_with_last_tap(best: dict) -> produce.ProduceState:
        st = produce.ProduceState(run_id="wave72u-test")
        st.week = 8
        st.p_points = 590
        st.stamina = 19
        st.max_stamina = 27
        st.campaign_origin = "20261230-170405-初-legend-篠澤広_光景_"
        st.prior_history = [
            {
                "step": 47,
                "week": 8,
                "screen": "consult",
                "p_points": 590,
                "planned_tap": {"label": "交換する", "point": [0.5, 0.85], "reason": "tap 交換する"},
                "recommendation": {"best": best, "options": []},
            }
        ]
        return st

    good_best = {
        "kind": "tap_exchange",
        "item_kind": "buy_card",
        "target": "トキメキ+",
        "slot": [6, 4],
        "price": 150,
    }
    st = _state_with_last_tap(good_best)
    pending = produce._verify_mid_consult_exchange_confirm_resume(v1, v2, st, guard=guard)
    assert pending is not None
    assert pending["target"] == "トキメキ+"
    assert pending["price"] == 150
    assert pending["item_kind"] == "buy_card"

    st.consult_pending_confirm = pending
    res = produce.scout_scene(v2, st, guard=guard)
    assert res["recommendation"]["best"]["kind"] == "confirm_exchange"
    assert res["planned_tap"]["label"] == "交換"
    assert guard.check_tap(v2, res["planned_tap"]["label"], res["planned_tap"]["reason"])["decision"] == "allow"

    # Fail-closed negatives: wrong target, wrong price, wrong action kind, insufficient P-points.
    for bad_best in (
        {**good_best, "target": "えいえいおー+"},
        {**good_best, "price": 100},
        {**good_best, "kind": "buy_card"},
        {**good_best, "price": 600},
    ):
        assert (
            produce._verify_mid_consult_exchange_confirm_resume(
                v1, v2, _state_with_last_tap(bad_best), guard=guard
            )
            is None
        )


def _wave73r_step104_stat_toast_view(ts: float = 1798675159.45) -> View:
    """Exact OCR scene from Speedrun Idol #7 step 104 (events.jsonl seq 3883, scene-178.jpg):
    W12 Vi.レッスン post-reward support-ability stat toast where PP-OCR misread `+2` as `￥2`."""
    return pause("73r", ts=ts)


def test_wave73r_stat_toast_yen_ocr_replay_and_unit_normalization():
    """Wave 73R: support-ability stat toast `<stat_verb>￥<1-99>` OCR misread (step 104
    `アクティブスキルカード獲 得時、ビジュア形上昇￥2`) passes `classify_danger`,
    `check_tap`, and `inspect_produce_screen`, while normalizing to `+<N>`."""
    from gk.agent import produce
    from gk.agent.produce_guard import (
        sanitize_passive_stat_toast_yen_items,
        sanitize_passive_stat_toast_yen_view,
    )

    v = _wave73r_step104_stat_toast_view()
    guard = ProduceGuard()

    rep = guard.classify(v)
    assert rep.dangerous is False
    assert rep.categories == ()
    assert rep.matches == ()

    audit = guard.check_tap(v, "受け取る", "confirm card pick during support stat toast")
    assert audit["decision"] == "allow"

    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "card_pick"
    assert info.danger.dangerous is False

    v_san = sanitize_passive_stat_toast_yen_view(v)
    assert any(
        e.kind == "button" and e.text == "アクティブスキルカード獲 得時、ビジュア形上昇+2"
        for e in v_san.elements
    )

    # All supported produce stat/effect verbs, 1-2 digit values, half/full-width ¥/￥,
    # on both `text` and `button` elements.
    for kind in ("text", "button"):
        for raw, expected in (
            ("ビジュアル上昇￥2", "ビジュアル上昇+2"),
            ("ボーカル上昇¥15", "ボーカル上昇+15"),
            ("体力回復￥8", "体力回復+8"),
            ("好印象増加￥3", "好印象増加+3"),
            ("消費体力減少￥1", "消費体力減少+1"),
            ("Pポイント獲得￥30", "Pポイント獲得+30"),
            ("ダンスアップ￥99", "ダンスアップ+99"),
            ("好調ダウン¥4", "好調ダウン+4"),
        ):
            items = [(raw, kind, "", None)]
            san = sanitize_passive_stat_toast_yen_items(items)
            assert san[0][0] == expected
            r = classify_danger([{"kind": kind, "text": raw}])
            assert r.dangerous is False, f"{kind} {raw!r} should not trigger danger: {r}"


def test_wave73r_stat_toast_yen_fail_closed_real_money_still_blocks():
    """Wave 73R fail-closed negative tests: genuine JPY/USD prices, standalone `￥2`,
    3+ digit / decimal / `円` amounts, dialogs, titles, and any disqualified screen MUST
    continue hard-blocking as `real_money`."""
    from gk.agent.produce_guard import (
        sanitize_passive_stat_toast_yen_items,
        sanitize_passive_stat_toast_yen_view,
    )

    # 1. Genuine real-money prices and non-stat-toast yen labels MUST hard-block.
    for label, scene in [
        ("jpy_160", ["アイテムパック", "￥160"]),
        ("jpy_480", ["限定パック", "￥480"]),
        ("jpy_1000", ["スペシャルセット", "￥1,000"]),
        ("jpy_10000", ["ジュエルパック", "￥10,000"]),
        ("halfwidth_yen_120", ["パック", "¥120"]),
        ("yen_suffix_160", ["アイテム", "160円"]),
        ("standalone_yen_2", ["レッスン", "￥2"]),
        ("standalone_halfwidth_yen_5", ["レッスン", "¥5"]),
        ("stat_verb_3_digit_160", ["ビジュアル上昇￥160"]),
        ("stat_verb_3_digit_480", ["ビジュアル上昇￥480"]),
        ("stat_verb_comma_1000", ["ビジュアル上昇￥1,000"]),
        ("stat_verb_decimal", ["ビジュアル上昇￥2.5"]),
        ("stat_verb_yen_suffix", ["ビジュアル上昇￥20円"]),
        ("stat_verb_usd_dollar", ["ビジュアル上昇$1.99"]),
        ("dialog_stat_toast_yen_2", [{"kind": "dialog", "text": "ビジュアル上昇￥2"}]),
        ("title_stat_toast_yen_2", [{"kind": "title", "text": "ビジュアル上昇￥2"}]),
        ("purchase_plus_stat_toast_yen_2", ["購入", "ビジュアル上昇￥2"]),
    ]:
        r = classify_danger(scene)
        assert r.dangerous is True, f"{label} MUST remain blocked: {r}"
        assert "real_money" in r.categories, f"{label} MUST include real_money: {r}"
        with pytest.raises(GuardBlocked) as exc_info:
            check_tap(scene, "決定", f"must block {label}")
        assert exc_info.value.report is not None
        assert "real_money" in exc_info.value.report.categories

    # 2. Disqualifiers paired with the exact step-104 toast MUST refuse sanitization and block.
    base_v = _wave73r_step104_stat_toast_view()
    for bad_cue in (
        "購入",
        "ジュエル",
        "無償ジュエル",
        "有償ジュエル",
        "課金",
        "ショップ",
        "交換所",
        "決済",
        "特定商取引法",
        "DMMポイント",
        "AP回復",
        "スタミナ回復",
        "ガシャ",
        "￥160",
        "480円",
        "USD 10",
    ):
        disqualified = View(
            list(base_v.elements) + [El(kind="text", box=(0.1, 0.25, 0.4, 0.03), text=bad_cue)],
            ts=base_v.ts + 1.0,
        )
        assert sanitize_passive_stat_toast_yen_view(disqualified) is disqualified
        r = classify_danger(disqualified)
        assert r.dangerous is True, f"disqualifier {bad_cue!r} MUST keep scene blocked"
        assert "real_money" in r.categories, f"disqualifier {bad_cue!r} MUST preserve real_money: {r}"

    # 3. Dialog element anywhere on screen refuses sanitization even when toast is a `button`.
    with_dialog = View(
        list(base_v.elements) + [El(kind="dialog", box=(0.1, 0.2, 0.8, 0.5), text="確認")],
        ts=base_v.ts + 2.0,
    )
    assert sanitize_passive_stat_toast_yen_view(with_dialog) is with_dialog
    assert sanitize_passive_stat_toast_yen_items(
        [("ビジュアル上昇￥2", "button", "", None), ("確認", "dialog", "", None)]
    )[0][0] == "ビジュアル上昇￥2"
    assert "real_money" in classify_danger(with_dialog).categories


def test_wave73r_tmp_path_isolated_campaign_resume_after_guard_block(tmp_path):
    """Wave 73R: `tmp_path`-isolated `campaign_state.restore` after a W12 `guard_blocked`
    stop cleanly resumes onto W13 `week_schedule` with zero `/tmp` dependency."""
    import json
    from gk.agent import campaign_state, produce

    run_id = "20261230-234646-初-legend-有村麻央_Feel_Jewel_Dream_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    snap = {
        "run_id": run_id,
        "dry_run": False,
        "status": "guard_blocked",
        "idol": "有村麻央【Feel Jewel Dream】",
        "plan": "ロジック",
        "scenario": "初",
        "difficulty": "legend",
        "started_at": 1798674406.0,
        "updated_at": 1798675159.45,
        "week": 12,
        "stamina": 31,
        "max_stamina": 31,
        "p_points": 5,
        "stats": {"vo": 625, "da": 689, "vi": 1294},
        "deck": ["前途洋々+", "ファンシーチャーム"],
        "items": [],
        "drinks": ["フレッシュビネガー"],
        "campaign_origin": run_id,
        "campaign_sources": [],
        "history": [
            {
                "ts": 1798675158.31,
                "step": 103,
                "screen": "popup_reward",
                "week": 12,
                "stamina": 31,
                "max_stamina": 31,
                "p_points": 5,
                "stats": {"vo": 625, "da": 689, "vi": 1294},
                "recommendation": {"action": "dismiss_popup", "drink": "フレッシュビネガー"},
            }
        ],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))

    st = produce.ProduceState(
        "wave73r-resume",
        idol="有村麻央【Feel Jewel Dream】",
        scenario="初",
        difficulty="legend",
    )
    restored = campaign_state.restore(tmp_path, st, expected_id=run_id)
    assert restored is not None
    assert st.week == 12
    assert st.p_points == 5

    w13_view = View(
        [
            El(kind="text", box=(0.05, 0.02, 0.25, 0.04), text="残り6週"),
            El(kind="text", box=(0.44, 0.03, 0.16, 0.03), text="31/31"),
            El(kind="text", box=(0.45, 0.07, 0.10, 0.03), text="5"),
            El(kind="button", box=(0.10, 0.65, 0.25, 0.10), text="Vo.レッスン"),
            El(kind="button", box=(0.38, 0.65, 0.25, 0.10), text="Da.レッスン"),
            El(kind="button", box=(0.66, 0.65, 0.25, 0.10), text="Vi.レッスン"),
            El(kind="button", box=(0.20, 0.78, 0.25, 0.08), text="相談"),
            El(kind="button", box=(0.55, 0.78, 0.25, 0.08), text="おでかけ"),
        ],
        ts=1798675200.0,
    )
    g = ProduceGuard()
    info = produce.inspect_produce_screen(w13_view, guard=g)
    assert info.kind == "week_schedule"
    assert info.danger.dangerous is False


def _wave74f_paused61_payload() -> dict:
    return {
        "ms": 673,
        "size": [540, 960],
        "misses": 0,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.7125, 0.9259, 0.1938], "score": 1.0},
            {
                "kind": "button",
                "box": [0.037, 0.3635, 0.7667, 0.049],
                "text": "確認",
                "score": 1.0,
                "fill": [227, 210, 188],
                "state": "secondary",
            },
            {
                "kind": "button",
                "box": [0.1259, 0.875, 0.3556, 0.0625],
                "text": "×キャンセル",
                "score": 0.943,
                "fill": [247, 247, 247],
                "state": "secondary",
            },
            {
                "kind": "button",
                "box": [0.5222, 0.8771, 0.35, 0.0583],
                "text": "決定",
                "score": 0.958,
                "fill": [255, 109, 66],
                "state": "primary",
            },
            {
                "kind": "text",
                "box": [0.1278, 0.7719, 0.737, 0.0229],
                "text": "選択したフォトをメモリーとして保存しますか？",
                "score": 0.988,
            },
            {
                "kind": "text",
                "box": [0.2019, 0.8135, 0.5981, 0.0208],
                "text": "保存していないフォトは削除されます",
                "score": 0.996,
            },
        ],
        "ocr_ms": 113,
        "by": "remote",
        "ts": 1798695082.8814664,
    }


def test_wave74f_tmp_path_isolated_detached_memory_photo_save_dialog_allowed(tmp_path):
    """Wave 74F: `tmp_path`-isolated replay of `/tmp/speedrun_paused61_scene.json` resolves
    the detached `確認` header bar above the photo preview onto the untitled `dialog` box
    so `memory_finish` plans `決定` and `ProduceGuard` allows it cleanly."""
    import json
    from gk.agent import memory_finish

    scene_file = tmp_path / "speedrun_paused61_scene.json"
    scene_file.write_text(json.dumps({"topic": "scene", "payload": _wave74f_paused61_payload()}, ensure_ascii=False))
    payload = json.loads(scene_file.read_text())["payload"]
    v = View.parse(payload)

    assert memory_finish.is_photo_save_confirm(v) is True
    btn = memory_finish._find_button(v, ("決定", "決定する"))
    assert btn is not None and btn.text == "決定"

    guard = ProduceGuard()
    report = guard.classify(v)
    assert report.dangerous is False
    audit = guard.check_tap(v, btn.text, "confirm end-of-produce memory photo save")
    assert audit["decision"] == "allow"
    assert audit["screen_summary"] == "dialog 「確認」"


def test_wave74f_detached_memory_photo_save_dialog_scale_invariant():
    """Wave 74F: anchor-relative detached header check is invariant to pixel vs normalized coords."""
    payload = _wave74f_paused61_payload()
    scaled = {
        **payload,
        "elements": [
            {
                **el,
                "box": [
                    el["box"][0] * 540.0,
                    el["box"][1] * 960.0,
                    el["box"][2] * 540.0,
                    el["box"][3] * 960.0,
                ],
            }
            for el in payload["elements"]
        ],
    }
    audit = ProduceGuard().check_tap(View.parse(scaled), "決定", "confirm end-of-produce memory photo save")
    assert audit["decision"] == "allow"
    assert audit["screen_summary"] == "dialog 「確認」"


def test_wave74f_detached_memory_photo_save_dialog_fail_closed_negatives():
    """Wave 74F: untitled non-memory dialogs, jewel/money dialogs, rental `フォロー確認`,
    wrong screens without memory-save body, missing/intervening headers, and error/destructive
    cues MUST remain strictly blocked."""
    import copy

    base = _wave74f_paused61_payload()

    def _expect_blocked(scene_dict: dict, expected_categories: set[str], label: str = "決定") -> None:
        with pytest.raises(GuardBlocked) as exc_info:
            ProduceGuard().check_tap(View.parse(scene_dict), label, "confirm test")
        assert exc_info.value.category in expected_categories

    # 1. Untitled non-memory dialog with detached `確認` header
    s_non_mem = copy.deepcopy(base)
    for e in s_non_mem["elements"]:
        if "フォトをメモリー" in e.get("text", ""):
            e["text"] = "設定を適用しますか？"
        elif "削除" in e.get("text", ""):
            e["text"] = "いつでも変更できます"
    _expect_blocked(s_non_mem, {"unexpected_popup"})

    # 2. Jewel spend cue on photo-save dialog
    s_jewel = copy.deepcopy(base)
    s_jewel["elements"].append({"kind": "text", "box": [0.2, 0.84, 0.6, 0.02], "text": "無償ジュエル100消費"})
    _expect_blocked(s_jewel, {"jewel_spend"})

    # 3. Real-money price cue on photo-save dialog
    s_money = copy.deepcopy(base)
    s_money["elements"].append({"kind": "text", "box": [0.2, 0.84, 0.6, 0.02], "text": "¥160"})
    _expect_blocked(s_money, {"real_money"})

    # 4. Rental `フォロー確認` dialog
    s_follow = copy.deepcopy(base)
    for e in s_follow["elements"]:
        if e.get("text") == "確認":
            e["text"] = "フォロー確認"
        elif "フォトをメモリー" in e.get("text", ""):
            e["text"] = "このプロデューサーをフォローしますか？"
        elif "削除" in e.get("text", ""):
            e["text"] = ""
    _expect_blocked(s_follow, {"unexpected_popup"})

    # 5. Wrong screen without memory-save body (generic `確認` dialog)
    s_generic = copy.deepcopy(base)
    s_generic["elements"] = [e for e in s_generic["elements"] if "フォト" not in e.get("text", "")]
    s_generic["elements"].append({"kind": "text", "box": [0.2, 0.78, 0.6, 0.02], "text": "設定を変更しますか？"})
    _expect_blocked(s_generic, {"unexpected_popup"})

    # 6. Missing `確認` header above untitled dialog
    s_no_hdr = copy.deepcopy(base)
    s_no_hdr["elements"] = [e for e in s_no_hdr["elements"] if e.get("text") != "確認"]
    _expect_blocked(s_no_hdr, {"unexpected_popup"})

    # 7. Intervening aligned non-`確認` header button between `確認` and dialog
    s_intervening = copy.deepcopy(base)
    s_intervening["elements"].append(
        {"kind": "button", "box": [0.037, 0.50, 0.7667, 0.049], "text": "設定確認", "state": "secondary"}
    )
    _expect_blocked(s_intervening, {"unexpected_popup"})

    # 8. Memory-save prompt outside the dialog box (e.g. background text above dialog)
    s_outside = copy.deepcopy(base)
    for e in s_outside["elements"]:
        if "フォトをメモリー" in e.get("text", ""):
            e["box"] = [0.1278, 0.20, 0.737, 0.0229]
    _expect_blocked(s_outside, {"unexpected_popup"})

    # 9. Error cue on dialog
    s_error = copy.deepcopy(base)
    s_error["elements"].append({"kind": "text", "box": [0.2, 0.84, 0.6, 0.02], "text": "通信エラーが発生しました"})
    _expect_blocked(s_error, {"unexpected_popup"})

    # 10. Forbidden tap label on an otherwise valid photo-save dialog
    _expect_blocked(base, {"destructive_action"}, label="メモリー削除")

def test_wave74e_zero_stamina_tile_badge_and_simplified_gen_ocr_unit():
    """Wave 74E: `scene.OCR_FIXES` folds simplified `减`→`減` so `supply.effect_matches`
    accepts `消費体力减少3夕ー` → `消費体力減少3ターン`, and `training.is_tile_zero_stamina_badge`
    matches only an unstyled `"0"` inside a zero-stamina-only card tile's bottom-right corner."""
    from gk.agent import scene, supply, training

    assert scene.fix_ocr("消費体力减少3夕ー") == "消費体力減少3ター"
    assert supply.effect_matches("消費体力减少3夕ー", "消費体力減少3ターン")
    # Digit-strict fail-closed: wrong turn count must never match.
    assert not supply.effect_matches("消費体力减少1夕ー", "消費体力減少3ターン")
    assert not supply.effect_matches("消費体力减少3夕ー", "消費体力減少1ターン")

    tile = El(kind="tile", box=(0.0778, 0.4031, 0.2, 0.1125), text="アイドル宣言+", tile_class="card")
    ok_zero = El(kind="text", box=(0.2204, 0.4885, 0.037, 0.0167), text="0")
    zero_stamina_entry = {
        "stamina": 0,
        "force_stamina": 0,
        "cost": None,
        "variants": [{"picks": [1, 0], "stamina": 0, "force_stamina": 0, "cost": None}],
    }
    assert training.is_tile_zero_stamina_badge(ok_zero, tile, zero_stamina_entry)

    # Negative fail-closed cases for `is_tile_zero_stamina_badge`:
    pos_stamina_entry = {
        "stamina": 3,
        "force_stamina": 0,
        "cost": None,
        "variants": [{"picks": [1, 0], "stamina": 2, "force_stamina": 0, "cost": None}],
    }
    pos_force_stamina_entry = {
        "stamina": 0,
        "force_stamina": 3,
        "cost": None,
        "variants": [{"picks": [1, 0], "stamina": 0, "force_stamina": 2, "cost": None}],
    }
    zero_resource_variant_entry = {
        "stamina": 0,
        "force_stamina": 0,
        "cost": ["ExamParameterBuff", 1],
        "variants": [{"picks": [1, 0], "stamina": 0, "force_stamina": 0, "cost": ["ExamParameterBuff", 0]}],
    }
    top_level_zero_resource_entry = {
        "stamina": 0,
        "force_stamina": 0,
        "cost": ["ExamReview", 0],
        "variants": [{"picks": [1, 0], "stamina": 0, "force_stamina": 0, "cost": None}],
    }
    bool_stamina_entry = {
        "stamina": False,
        "force_stamina": False,
        "cost": None,
        "variants": [],
    }
    for bad_entry in (
        pos_stamina_entry,
        pos_force_stamina_entry,
        zero_resource_variant_entry,
        top_level_zero_resource_entry,
        bool_stamina_entry,
        None,
    ):
        assert not training.is_tile_zero_stamina_badge(ok_zero, tile, bad_entry), bad_entry

    bad_elements = [
        El(kind="button", box=(0.2204, 0.4885, 0.037, 0.0167), text="0", state="secondary"),
        El(kind="text", box=(0.2204, 0.4885, 0.037, 0.0167), text="0", state="primary"),
        El(kind="text", box=(0.2204, 0.4885, 0.037, 0.0167), text="1"),
        El(kind="text", box=(0.2204, 0.4885, 0.037, 0.0167), text="-0"),
        El(kind="text", box=(0.2204, 0.4885, 0.037, 0.0167), text="0P"),
        El(kind="text", box=(0.09, 0.42, 0.037, 0.0167), text="0"),  # top-left, not bottom-right
        El(kind="text", box=(0.50, 0.60, 0.037, 0.0167), text="0"),  # outside tile
        El(kind="text", box=(0.21, 0.4885, 0.065, 0.0167), text="0"),  # too wide (w/tw > 0.25)
    ]
    for bad in bad_elements:
        assert not training.is_tile_zero_stamina_badge(bad, tile, zero_stamina_entry), bad


def test_wave74e_tmp_path_isolated_training_confirm_replay_and_fail_closed(tmp_path, monkeypatch):
    """Wave 74E: `tmp_path`-isolated replay of Speedrun Idol #9 W9 `特別指導`
    (`カスタマイズ実行確認` for `アイドル宣言+` -> `消費体力減少+` at 70P, 320 -> 250)
    with in-tile `"0"` stamina heart badge + `消費体力减少3夕ー` OCR passes `verify()` and
    `ProduceGuard.check_training()`, while all negative fail-closed mutations still block."""
    import json
    import os
    from dataclasses import replace
    from pathlib import Path
    import numpy as np
    from gk.agent import campaign_state, produce, training, training_debit
    from gk.exam import customs

    data_dir = Path(os.environ.get("GK_DATA", "/media/gakumas/data"))
    customs_src = data_dir / "master" / "customs.json"
    if not customs_src.exists():
        pytest.skip("master/customs.json unavailable")

    master_dir = tmp_path / "master"
    master_dir.mkdir(parents=True)
    (master_dir / "customs.json").write_bytes(customs_src.read_bytes())

    run_id = "20261231-044203-初-legend-紫雲清夏_Tame-Lie-One-Step_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    step31 = {
        "ts": 1798692240.26,
        "step": 31,
        "screen": "consult",
        "week": 9,
        "stamina": 14,
        "max_stamina": 30,
        "p_points": 320,
        "stats": {"vo": 786, "da": 299, "vi": 715},
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "select_custom_card",
                "target": "アイドル宣言+",
                "option": "元気追加",
                "cost": 70,
                "slot": [6, 6],
            }
        },
        "planned_tap": {"label": "アイドル宣言+", "point": [0.6111, 0.55205]},
    }
    step37 = {
        "ts": 1798692267.43,
        "step": 37,
        "screen": "consult",
        "week": 9,
        "stamina": 14,
        "max_stamina": 30,
        "p_points": 320,
        "stats": {"vo": 786, "da": 299, "vi": 715},
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "tap_customize_confirm",
                "target": "アイドル宣言+",
                "option": "消費体力減少+",
                "cost": 70,
                "variant": {
                    "effects": [{"kind": "value", "line": "消費体力減少1ターン", "to": "消費体力減少3ターン"}],
                    "source": "master",
                    "picks": ["消費体力減少+"],
                    "pick_counts": [1, 0],
                },
            }
        },
        "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
    }
    snap = {
        "run_id": run_id,
        "dry_run": False,
        "status": "guard_blocked",
        "idol": "紫雲清夏【Tame-Lie-One-Step】",
        "plan": "センス",
        "scenario": "初",
        "difficulty": "legend",
        "started_at": 1798692123.0,
        "updated_at": 1798692273.69,
        "week": 9,
        "stamina": 14,
        "max_stamina": 30,
        "p_points": 320,
        "stats": {"vo": 786, "da": 299, "vi": 715},
        "deck": ["アイドル宣言+", "深呼吸+", "魅惑の視線+"],
        "items": [],
        "drinks": ["ブーストエキス"],
        "campaign_origin": run_id,
        "campaign_sources": [],
        "history": [
            {
                "ts": 1798692220.0,
                "step": 26,
                "screen": "week_schedule",
                "week": 9,
                "dry_run": False,
                "recommendation": {"kind": "special_guidance"},
                "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
            },
            step31,
            step37,
        ],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(snap, ensure_ascii=False))

    st = produce.ProduceState("wave74e-replay", dry_run=True)
    assert campaign_state.restore(tmp_path, st, expected_id=run_id) == run_id
    st.tokubetsu_target_card = "アイドル宣言+"
    st.tokubetsu_target_option = "消費体力減少+"
    st.tokubetsu_pending_variant = step37["recommendation"]["best"]["variant"]
    st.tokubetsu_pending_cost = 70
    st.tokubetsu_selected_slot = (6, 6)

    modal_view = pause(60, ts=1798692269.326801)

    monkeypatch.setattr(training, "tile_evidence", lambda _frame, _tile: (True, False))
    dummy_frame = np.zeros((960, 540, 3), dtype=np.uint8)
    step = training_debit.quoted_step(st)
    exec_el = training_debit.verify(modal_view, st, step, dummy_frame)
    assert exec_el is not None and exec_el.text == "実行する"

    reason = "confirm verified training at 70P アイドル宣言+ 消費体力減少+ 1,0"
    st.training_execution = (modal_view.ts, exec_el.centre, reason)
    guard = ProduceGuard()
    audit = guard.check_training(modal_view, exec_el.text, reason, exec_el.centre, st, tmp_path)
    assert audit["decision"] == "allow"
    assert audit["in_consult_shop"] is True

    # Negative fail-closed cases must ALL raise GuardBlocked:
    negatives = [
        (
            "wrong_price",
            replace(modal_view, elements=[replace(e, text="90") if e.text == "70" else e for e in modal_view.elements]),
            "blind_confirm",
        ),
        (
            "wrong_card",
            replace(modal_view, elements=[replace(e, text="深呼吸+") if e.text == "アイドル宣言+" else e for e in modal_view.elements]),
            "blind_confirm",
        ),
        (
            "missing_header",
            replace(modal_view, elements=[e for e in modal_view.elements if e.text != "カスタマイズ実行確認"]),
            "training",
        ),
        (
            "jewel_currency",
            replace(modal_view, elements=[*modal_view.elements, El("text", (0.4, 0.25, 0.2, 0.03), "ジュエル100")]),
            "jewel_spend",
        ),
        (
            "stray_zero_outside_tile",
            replace(modal_view, elements=[*modal_view.elements, El("text", (0.5, 0.6, 0.04, 0.02), "0")]),
            "blind_confirm",
        ),
        (
            "duplicate_zero_inside_tile_corner",
            replace(modal_view, elements=[*modal_view.elements, El("text", (0.222, 0.489, 0.036, 0.016), "0")]),
            "blind_confirm",
        ),
        (
            "wrong_turn_count_ocr",
            replace(
                modal_view,
                elements=[
                    replace(e, text="消費体力减少1夕ー") if e.text == "消費体力减少3夕ー" else e
                    for e in modal_view.elements
                ],
            ),
            "blind_confirm",
        ),
    ]
    for case_name, bad_view, expected_cat in negatives:
        st.training_execution = (bad_view.ts, exec_el.centre, reason)
        with pytest.raises(GuardBlocked) as exc_info:
            guard.check_training(bad_view, exec_el.text, reason, exec_el.centre, st, tmp_path)
        assert exc_info.value.category == expected_cat, (case_name, exc_info.value)

    # Duplicate `"0"` badges inside the tile corner must NOT be dropped by `receipt_lines`.
    dup_zero_view = replace(
        modal_view, elements=[*modal_view.elements, El("text", (0.222, 0.489, 0.036, 0.016), "0")]
    )
    assert sum(1 for e in training_debit.receipt_lines(dup_zero_view).elements if e.text == "0") == 2

    # Direct unverified `check_tap` on `実行する` must still block as `blind_confirm`.
    with pytest.raises(GuardBlocked) as exc_info:
        guard.check_tap(modal_view, "実行する", reason)
    assert exc_info.value.category == "blind_confirm"




@pytest.mark.parametrize("label", ["決定", "購入", "引く"])
def test_gacha_news_does_not_exempt_produce_taps(label):
    scene = _view(("dialog", "お知らせ"), ("text", "ことねガシャ開催！"),
                  ("button", "× 閉じる"), ("button", label))
    assert classify_danger(scene).dangerous
    with pytest.raises(GuardBlocked):
        ProduceGuard().check_tap(scene, label, "announcement banner")


@pytest.fixture
def step1_carousel(tmp_path, monkeypatch, no_masterdata_snapping):
    """Run 20261231-211025, step 24, evidence seq 114. No live data or services."""
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    view = pause("76c")
    row = next(e for e in view.elements if e.text == "￥380.F3.080")
    return view, row


def test_wave76c_step1_carousel_replay(step1_carousel):
    from gk.agent.produce import inspect_produce_screen

    view, row = step1_carousel
    assert not classify_danger(view).dangerous
    info = inspect_produce_screen(view)
    assert info.kind == "setup_wizard" and not info.danger.dangerous
    assert "step1_idol" in info.cues
    for label in ("前のアイドル", "次へ"):
        assert check_tap(view, label)["decision"] == "allow"
    assert row.text == "￥380.F3.080"


def _assert_price_blocked(view, expected):
    from gk.agent.produce import inspect_produce_screen

    for report in (classify_danger(view), inspect_produce_screen(view).danger):
        assert report.dangerous
        assert any(m.category == "real_money" and m.matched_text == expected for m in report.matches)
    with pytest.raises(GuardBlocked) as exc:
        check_tap(view, "次へ")
    assert "real_money" in exc.value.report.categories


@pytest.mark.parametrize("price", [
    "￥380", "¥380", "380円", "￥3,000", "¥1,200", "￥380.00", "￥380.F3.080円",
    "￥380.F3.080 購入", "￥380.F3", "￥380.F3.080 ¥120",
])
def test_wave76c_step1_price(step1_carousel, price):
    view, row = step1_carousel
    row.text = price
    _assert_price_blocked(view, price)


@pytest.mark.parametrize("kind", ["icon", "button", "title"])
def test_wave76c_step1_clean_price_outside_single_portrait(step1_carousel, kind):
    view, row = step1_carousel
    row.kind, row.text = kind, "￥380"
    _assert_price_blocked(view, row.text)


@pytest.mark.parametrize("kind,cue", [
    ("dialog", ""), ("dialog", "確認"), ("button", "購入"), ("text", "ショップ"),
    ("text", "ジュエル"), ("text", "課金"), ("text", "ガシャ"), ("text", "価格"),
    ("text", "¥380"), ("button", "￥1,200"), ("text", "380円"), ("text", "$0.99"),
    ("text", "パック"), ("text", "消費確認"), ("text", "SHOP"), ("text", "ガチャ"),
])
def test_wave76c_step1_disqualifiers(step1_carousel, kind, cue):
    view, row = step1_carousel
    view.elements.append(El(kind, row.box, cue))
    _assert_price_blocked(view, row.text)


@pytest.mark.parametrize("kind", ["button", "dialog", "icon", "title", "tile"])
def test_wave76c_step1_only_passive_text(step1_carousel, kind):
    view, row = step1_carousel
    row.kind = kind
    _assert_price_blocked(view, row.text)


@pytest.mark.parametrize("anchor", ["1.アイドル選択", "特訓段階", "次へ"])
def test_wave76c_step1_unverified_screen(step1_carousel, anchor):
    view, row = step1_carousel
    next(e for e in view.elements if e.text == anchor).text = "2.サポート選択"
    _assert_price_blocked(view, row.text)


def test_wave76c_step1_outside_carousel(step1_carousel):
    view, row = step1_carousel
    row.box = next(e.box for e in view.elements if e.text == "親愛度")
    _assert_price_blocked(view, row.text)


@pytest.mark.parametrize("extra", [{"dialog": "確認"}, {"texts": ["購入"]}, {"title": "ショップ"}, {}])
def test_wave76c_step1_mapping_evidence(step1_carousel, extra):
    view, row = step1_carousel
    elements = [vars(e).copy() for e in view.elements]
    if not extra:
        del elements[view.elements.index(row)]["kind"]
    _assert_price_blocked({"elements": elements, **extra}, row.text)


@pytest.fixture
def cap_scene(tmp_path, monkeypatch, no_masterdata_snapping):
    """Run 20270101-004030, evidence 2026 and the later W7 paused read."""
    monkeypatch.setenv("GK_DATA", str(tmp_path))

    def load(key="76l-class"):
        view = pause(key)
        cap = next(e for e in view.elements if e.text in ("￥3000", "石3000"))
        return view, cap

    return load


def test_wave76l_class_end_wait(cap_scene):
    from gk.agent.produce import scout_scene
    from gk.agent.produce_guard import _scene_to_items
    from gk.exam import _rust

    view, cap = cap_scene()
    raw = _rust.load().guard_classify_danger(_scene_to_items(view))
    assert raw["matches"][0]["pattern"] == "price_jpy"
    assert not ProduceGuard().classify(view).dangerous
    report = scout_scene(view)
    assert report["screen"] == "popup_reward"
    assert report["recommendation"]["action"] == "wait_reward_transition"
    assert report["planned_tap"] is None
    assert cap.text == "￥3000"


@pytest.mark.parametrize("reading", ["石3000", "￥3000"])
def test_wave76l_schedule(cap_scene, reading):
    from gk.agent import account_guard
    from gk.agent.produce import inspect_produce_screen, parse_week_status

    view, cap = cap_scene("76l-week")
    cap.text = reading
    assert not classify_danger(view).dangerous
    assert inspect_produce_screen(view).kind == "week_schedule"
    week = parse_week_status(view)
    assert week.week == 7 and week.stats == {"vo": 259, "da": 482, "vi": 635}
    lesson = next(o for o in week.options if o.stat == "vi")
    assert check_tap(view, lesson.label)["decision"] == "allow"
    assert account_guard.authorize(view, lesson.el, lesson.point, None,
                                   {"kind": "select_schedule"}, "in_produce")["allowed"]
    assert cap.text == reading


@pytest.mark.parametrize("cap", ["1500", "2000", "2500", "2800", "3000"])
def test_wave76l_matching_sibling_caps(cap_scene, cap):
    view, _ = cap_scene()
    for e in view.elements:
        if e.text in ("13000", "/3000", "￥3000"):
            e.text = e.text[0] + cap
    assert not classify_danger(view).dangerous


@pytest.mark.parametrize("price", [
    "¥3000", "￥3,000", "3000円", "3,000円", "￥ 3000", "￥3000.00", "￥3100", "￥2500",
])
def test_wave76l_real_price_in_cap_slot(cap_scene, price):
    view, cap = cap_scene()
    cap.text = price
    _assert_price_blocked(view, price)


@pytest.mark.parametrize("scene", ["76l-class", "76l-week"])
@pytest.mark.parametrize("kind,cue", [
    ("button", "購入"), ("text", "確認"), ("button", "課金"), ("text", "ショップ"),
    ("dialog", ""), ("modal", ""), ("overlay", ""), ("button", "キャンセル"), ("button", ""),
    ("text", "ジュエル"), ("text", "相談"), ("text", "¥120"), ("text", "￥3000"),
])
def test_wave76l_conflicting_evidence(cap_scene, scene, kind, cue):
    view, cap = cap_scene(scene)
    cap.text = "￥3000"
    view.elements.append(El(kind, cap.box, cue))
    _assert_price_blocked(view, cap.text)


@pytest.mark.parametrize("anchor", ["授業", "審查基准 300", "27/33", "20", "13000", "/3000", "571", "482", "259"])
def test_wave76l_missing_anchor(cap_scene, anchor):
    view, cap = cap_scene()
    view.elements.remove(next(e for e in view.elements if e.text == anchor))
    _assert_price_blocked(view, cap.text)


@pytest.mark.parametrize("change", ["wrong_row", "overlap", "button", "state", "missing_kind", "modal"])
def test_wave76l_unverified_cap(cap_scene, change):
    view, cap = cap_scene()
    if change == "wrong_row":
        cap.box = next(e.box for e in view.elements if e.text == "体力回復2")
    elif change == "overlap":
        cap.box = next(e.box for e in view.elements if e.text == "/3000")
    elif change == "button":
        cap.kind = "button"
    elif change == "state":
        cap.state = "primary"
    else:
        scene = {"elements": [vars(e).copy() for e in view.elements]}
        if change == "missing_kind":
            del scene["elements"][view.elements.index(cap)]["kind"]
        else:
            scene["modal"] = True
        view = scene
    _assert_price_blocked(view, cap.text)


def test_training_opening_wait_then_two_verified_receipts(tmp_path, monkeypatch):
    """Replay the W9 slide-in and settled reads without any stored execution permission."""
    import asyncio
    import json
    from dataclasses import replace
    from pathlib import Path

    from gk.agent import produce, terminal, training, training_debit as debit

    data = json.loads((Path(__file__).with_name("fixtures") / "training_review.json").read_text())
    opening, first, later = (View.parse(data[key]) for key in ("opening", "first", "later"))
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    (tmp_path / "master").mkdir()
    (tmp_path / "master/customs.json").write_text(json.dumps(data["master"], ensure_ascii=False))
    runs = tmp_path / "produce/runs"
    runs.mkdir(parents=True)
    last = data["history"][-1]
    saved = produce.ProduceState(
        run_id="training", campaign_origin="training", dry_run=False, status="stopped",
        plan="センス", week=last["week"], p_points=last["p_points"],
        deck=list(data["master"]), history=data["history"],
    )
    (runs / "training.json").write_text(json.dumps(saved.to_dict(), ensure_ascii=False))
    st = produce.ProduceState(run_id="replay", dry_run=False)
    produce._restore_training_menu(tmp_path, st, saved.run_id, (first, later))
    assert st.training_authorization is st.training_execution is st.tokubetsu_pending_confirm is None
    step = debit.quoted_step(st)
    monkeypatch.setattr(training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(produce, "_rank_training", lambda *_: (step, 1.0))

    class Run:
        async def frame(self):
            return object()

        async def scene(self, predicate, _what):
            assert predicate(later)
            return later

    run = Run()
    guard = ProduceGuard()
    # Recreate the in-memory state immediately after the recorded review tap.
    st.history, st.prior_history = st.prior_history, []
    proof = ("tap_customize_confirm", data["sent_at"], st.p_points)
    st.tokubetsu_pending_confirm = proof
    _, wait = asyncio.run(terminal.scout(run, opening, st, 16, guard))
    assert wait["planned_tap"] is None
    assert wait["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert st.tokubetsu_pending_confirm == proof
    assert st.training_authorization is st.training_execution is None
    assert not debit.present(opening)
    assert debit.verify(opening, st, step, object()) is None

    assert asyncio.run(debit.continue_review(run, st, first, 16)) is later
    assert st.tokubetsu_pending_confirm is None
    _, report = asyncio.run(terminal.scout(run, later, st, 16, guard))
    tap = report["planned_tap"]
    assert tap["label"] == "実行する"
    assert report["recommendation"]["best"]["cost"] == 70
    assert st.training_authorization is None

    def check(view):
        return guard.check_training(view, tap["label"], tap["reason"], tuple(tap["point"]), st, tmp_path)

    token = st.training_execution
    assert check(later)["decision"] == "allow"
    with pytest.raises(GuardBlocked):
        check(later)
    # Reuse the verified token only in this test to isolate the guard's independent checks.
    for before, after in (("70", "40"), ("100", "130"), ("元気+9", "元気+8"),
                          (st.tokubetsu_target_card, st.tokubetsu_target_card.rstrip("+")),
                          (st.tokubetsu_target_option, "別の効果")):
        changed = replace(later, elements=[replace(e, text=after) if e.text == before else e for e in later.elements])
        assert debit.verify(changed, st, step, object()) is None
        st.training_execution = token
        with pytest.raises(GuardBlocked):
            check(changed)
        assert st.training_execution is None
    st.training_execution = token
    with pytest.raises(GuardBlocked):
        check(first)
