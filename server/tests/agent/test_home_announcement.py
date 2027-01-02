"""Hermetic regression tests for Home お知らせ announcement dismissal (Waves 76S, 78D)."""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from gk.agent import actions, produce_guard
from gk.agent.scene import El, View


def _paused13_payload() -> dict:
    """Exact `/tmp/live_paused13_scene.json` payload: verified Home お知らせ sheet with
    衣装ショップ and プレミアムミッションパス / 最大でジュエル 5,000個 banners."""
    return {
        "ms": 228,
        "size": [540, 960],
        "misses": 0,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.0625, 0.9259, 0.8438], "text": "お知らせ", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.0625, 0.7667, 0.049], "text": "お知らせ", "score": 1.0, "fill": [230, 213, 179], "state": "secondary"},
            {"kind": "text", "box": [0.0963, 0.175, 0.6315, 0.026], "text": "衣装ショップに「大きめリボン」を追加!", "score": 0.978},
            {"kind": "text", "box": [0.1259, 0.1458, 0.1148, 0.0177], "text": "キャンペ", "score": 0.996},
            {"kind": "button", "box": [0.0759, 0.3667, 0.85, 0.051], "text": "2027/01/0111:00", "score": 0.997, "fill": [251, 251, 251], "state": "secondary"},
            {"kind": "icon", "box": [0.1037, 0.5896, 0.387, 0.1146], "text": "5.000個", "score": 0.9},
            {"kind": "icon", "box": [0.7481, 0.5771, 0.1611, 0.1052], "text": "髪型もらえる", "score": 0.985},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0625], "text": "閉じる", "score": 0.998, "fill": [247, 247, 247], "state": "secondary"},
            {"kind": "text", "box": [0.3593, 0.1437, 0.0778, 0.0187], "text": "NEW", "score": 0.995},
            {"kind": "text", "box": [0.0667, 0.2021, 0.4222, 0.0865], "text": "衣装ショツプに", "score": 0.949},
            {"kind": "text", "box": [0.0463, 0.2125, 0.6685, 0.1417], "text": "髪型追加", "score": 0.717},
            {"kind": "text", "box": [0.0778, 0.426, 0.2667, 0.024], "text": "インフォメーション", "score": 1.0},
            {"kind": "text", "box": [0.3574, 0.426, 0.0796, 0.0219], "text": "NEW", "score": 0.992},
            {"kind": "text", "box": [0.1, 0.4625, 0.5148, 0.0208], "text": "三ッションパス 2027年1月 開催！", "score": 0.943},
            {"kind": "text", "box": [0.1148, 0.501, 0.7704, 0.0427], "text": "プレミアムミッションパス", "score": 0.967},
            {"kind": "text", "box": [0.1111, 0.5771, 0.3296, 0.0271], "text": "髪型やアイテムの他", "score": 0.994},
            {"kind": "text", "box": [0.1, 0.6, 0.3111, 0.0385], "text": "最大でジュエル", "score": 0.983},
            {"kind": "text", "box": [0.1426, 0.7917, 0.1463, 0.025], "text": "お知らせ", "score": 1.0, "badge": True},
            {"kind": "text", "box": [0.4407, 0.7896, 0.1185, 0.0292], "text": "不具合", "score": 0.999},
            {"kind": "text", "box": [0.7537, 0.7917, 0.0611, 0.025], "text": "PR", "score": 0.992},
            {"kind": "badge", "box": [0.3259, 0.774, 0.0204, 0.0104], "score": 1.0},
            {"kind": "badge", "box": [0.6093, 0.774, 0.0204, 0.0104], "score": 1.0},
            {"kind": "badge", "box": [0.8944, 0.774, 0.0185, 0.0104], "score": 1.0},
            {"kind": "badge", "box": [0.9259, 0.9083, 0.0167, 0.0094], "score": 1.0},
        ],
        "ocr_ms": 125,
        "by": "remote",
        "ts": 1798773368.4796038,
    }


def _home_view(ts: float = 2.0) -> View:
    return View(
        [
            El("button", (0.4, 0.7, 0.4, 0.1), "プロデュース"),
            El("icon", (0.1, 0.4, 0.1, 0.1), "ミッション"),
        ],
        ts,
    )


def _mock_run() -> actions.Run:
    run = object.__new__(actions.Run)
    run.tap = AsyncMock()
    return run


@pytest.mark.parametrize("close_label", ["閉じる", "× 閉じる"])
def test_wave76s_replays_paused13_jewel_banner_announcement_to_home(tmp_path: Path, close_label: str):
    payload = copy.deepcopy(_paused13_payload())
    for el in payload["elements"]:
        if el.get("kind") == "button" and el.get("text") == "閉じる":
            el["text"] = close_label

    scene_file = tmp_path / "live_paused13_scene.json"
    scene_file.write_text(json.dumps({"payload": payload}), encoding="utf-8")
    raw = json.loads(scene_file.read_text(encoding="utf-8"))
    v = View.parse(raw["payload"])

    report = produce_guard.classify_danger(v)
    assert report.dangerous
    assert {(m.category, m.pattern) for m in report.matches} == {
        ("premium_shop", "ショップ"),
        ("jewel_spend", "ジュエル"),
    }

    assert actions._has_announcement(v)
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == close_label
    assert close.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)

    # ProduceGuard remains strictly fail-closed on this screen.
    with pytest.raises(produce_guard.GuardBlocked):
        produce_guard.ProduceGuard().check_tap(v, close.text, "close 「お知らせ」")

    run = _mock_run()
    home = _home_view(v.ts + 1.0)
    run.scene = AsyncMock(side_effect=[v, home])
    assert asyncio.run(run.home()) is home
    run.tap.assert_awaited_once()
    assert run.tap.await_args.args[0] is close


def test_wave76s_saved_paused13_file_if_present():
    saved = Path("/tmp/live_paused13_scene.json")
    if not saved.exists():
        pytest.skip("saved live_paused13_scene.json not present")
    raw = json.loads(saved.read_text(encoding="utf-8"))
    v = View.parse(raw.get("payload", raw))
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == "閉じる"
    assert close.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)


def test_wave76s_tabbed_announcement_with_gacha_tag_pill_still_allowed():
    v = View.parse(_paused13_payload())
    v.elements.append(El("button", (0.0741, 0.4542, 0.2741, 0.025), "ガシャ", "primary"))
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == "閉じる"


@pytest.mark.parametrize(
    "label",
    [
        "購入",
        "購入する",
        "消費",
        "消費する",
        "決定",
        "決定する",
        "実行",
        "実行する",
        "交換",
        "交換する",
        "引く",
        "10回引く",
        "はい",
        "OK",
        "確認",
        "キャンセル",
        "ショップ",
        "ショップへ",
        "ジュエル購入",
        "ジュエル",
        "使用する",
        "回復する",
        "¥1,200",
        "500円",
    ],
)
def test_wave76s_rejects_actionable_button_even_with_announcement_tabs(label: str):
    v = View.parse(_paused13_payload())
    v.elements.append(El("button", (0.55, 0.65, 0.32, 0.06), label, "primary"))

    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()


@pytest.mark.parametrize(
    "text",
    [
        "ジュエルを消費",
        "ジュエル消費",
        "ジュエル購入",
        "無償ジュエル",
        "有償ジュエル",
        "無償石50個",
        "購入しますか?",
        "ショップ購入",
        "¥1,000",
        "￥480",
        "1,200円",
        "価格 980",
        "プレミアムパス",
        "ガシャ詳細",
        "提供割合",
        "AP回復",
        "エラーが発生しました",
        "データ削除",
    ],
)
def test_wave76s_rejects_spend_price_or_confirm_text_even_with_announcement_tabs(text: str):
    v = View.parse(_paused13_payload())
    v.elements.append(El("text", (0.10, 0.68, 0.78, 0.03), text))

    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()


@pytest.mark.parametrize(
    "mutation",
    ["drop_bug", "drop_pr", "drop_both", "upper_half_tabs", "reversed_order", "misaligned_rows"],
)
def test_wave76s_rejects_jewel_or_shop_banner_without_valid_announcement_tabs(mutation: str):
    payload = copy.deepcopy(_paused13_payload())
    els = payload["elements"]
    if mutation == "drop_bug":
        els[:] = [e for e in els if e.get("text") != "不具合"]
    elif mutation == "drop_pr":
        els[:] = [e for e in els if e.get("text") != "PR"]
    elif mutation == "drop_both":
        els[:] = [e for e in els if e.get("text") not in ("不具合", "PR")]
    elif mutation == "upper_half_tabs":
        for e in els:
            if e.get("text") in ("不具合", "PR"):
                e["box"][1] = 0.25
    elif mutation == "reversed_order":
        for e in els:
            if e.get("text") == "不具合":
                e["box"][0] = 0.75
            elif e.get("text") == "PR":
                e["box"][0] = 0.44
    elif mutation == "misaligned_rows":
        for e in els:
            if e.get("text") == "PR":
                e["box"][1] = 0.68

    v = View.parse(payload)
    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()


@pytest.mark.parametrize(
    ("title", "body", "action_label"),
    [
        ("ジュエル購入確認", "ジュエルを500個消費して購入しますか?", "購入"),
        ("お知らせ", "プレミアムミッションパスを購入しますか? ¥1,000", "購入"),
        ("お知らせ", "ジュエルを100個消費しますか?", "決定"),
        ("確認", "ジュエルを消費して続行しますか?", "OK"),
    ],
)
def test_wave76s_real_purchase_or_jewel_confirm_modal_fails_closed(title: str, body: str, action_label: str):
    v = View(
        [
            El("dialog", (0.05, 0.25, 0.90, 0.55), title),
            El("text", (0.10, 0.40, 0.80, 0.05), body),
            El("button", (0.12, 0.77, 0.35, 0.06), "閉じる", "secondary"),
            El("button", (0.52, 0.77, 0.35, 0.06), action_label, "primary"),
        ],
        ts=10.0,
    )
    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    run.scene = AsyncMock(return_value=v)
    with pytest.raises(actions.Failed):
        asyncio.run(run.home())
    run.tap.assert_not_awaited()


def _paused26_payload() -> dict:
    """Exact `/tmp/live_paused26_scene.json` payload: verified Home お知らせ sheet where
    perception classified the top passive news headline card (`衣装ショップに「大きめリボン」を追加!`)
    as `kind="button"`, `state="secondary"`."""
    return {
        "ms": 456,
        "size": [540, 960],
        "misses": 0,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.0625, 0.9259, 0.8438], "text": "お知らせ", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.0625, 0.7667, 0.049], "text": "お知らせ", "score": 1.0, "fill": [199, 176, 134], "state": "dim"},
            {"kind": "button", "box": [0.0759, 0.1427, 0.85, 0.0833], "text": "衣装ショップに「大きめリボン」を追加!", "score": 0.978, "fill": [251, 251, 251], "state": "secondary"},
            {"kind": "button", "box": [0.0759, 0.3667, 0.85, 0.051], "text": "2027/01/0111:00", "score": 0.997, "fill": [251, 251, 251], "state": "secondary"},
            {"kind": "icon", "box": [0.7481, 0.5771, 0.1611, 0.1052], "text": "髪型もらえる", "score": 0.979},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0625], "text": "閉じる", "score": 0.997, "fill": [247, 247, 247], "state": "secondary"},
            {"kind": "text", "box": [0.0685, 0.2021, 0.4185, 0.0854], "text": "衣装ショツプに", "score": 0.923},
            {"kind": "text", "box": [0.0463, 0.2125, 0.6611, 0.1417], "text": "髪型追加", "score": 0.752},
            {"kind": "text", "box": [0.0778, 0.426, 0.2685, 0.024], "text": "インフォメーション", "score": 1.0},
            {"kind": "text", "box": [0.1, 0.4625, 0.5148, 0.0208], "text": "三ッションパス 2027年1月 開催！", "score": 0.943},
            {"kind": "text", "box": [0.1148, 0.501, 0.7704, 0.0427], "text": "プレミアムミッションパス", "score": 0.968},
            {"kind": "text", "box": [0.1111, 0.5771, 0.3296, 0.0271], "text": "髪型やアイテムの他", "score": 0.995},
            {"kind": "text", "box": [0.1, 0.6, 0.3111, 0.0385], "text": "最大でジュエル", "score": 0.989},
            {"kind": "text", "box": [0.1019, 0.6385, 0.3907, 0.0677], "text": "5.000個", "score": 0.938},
            {"kind": "text", "box": [0.6074, 0.7729, 0.0222, 0.0125], "text": "•", "score": 0.637, "badge": True},
            {"kind": "text", "box": [0.1426, 0.7917, 0.1444, 0.025], "text": "お知らせ", "score": 1.0},
            {"kind": "text", "box": [0.4407, 0.7896, 0.1185, 0.0292], "text": "不具合", "score": 1.0},
            {"kind": "text", "box": [0.7537, 0.7917, 0.0611, 0.025], "text": "PR", "score": 0.99},
            {"kind": "badge", "box": [0.6093, 0.774, 0.0204, 0.0104], "score": 1.0},
            {"kind": "badge", "box": [0.8944, 0.774, 0.0185, 0.0104], "score": 1.0},
            {"kind": "badge", "box": [0.9259, 0.9083, 0.0167, 0.0094], "score": 1.0},
        ],
        "ocr_ms": 148,
        "by": "remote",
        "ts": 1798800097.0915995,
    }


@pytest.mark.parametrize("close_label", ["閉じる", "× 閉じる"])
def test_wave78d_replays_paused26_headline_card_button_to_home(tmp_path: Path, close_label: str):
    payload = copy.deepcopy(_paused26_payload())
    for el in payload["elements"]:
        if el.get("kind") == "button" and el.get("text") == "閉じる":
            el["text"] = close_label

    scene_file = tmp_path / "live_paused26_scene.json"
    scene_file.write_text(json.dumps({"payload": payload}), encoding="utf-8")
    raw = json.loads(scene_file.read_text(encoding="utf-8"))
    v = View.parse(raw["payload"])

    report = produce_guard.classify_danger(v)
    assert report.dangerous
    assert {(m.category, m.pattern) for m in report.matches} == {
        ("premium_shop", "ショップ"),
        ("jewel_spend", "ジュエル"),
    }

    assert actions._has_announcement(v)
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == close_label
    assert close.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)

    # ProduceGuard remains strictly fail-closed on this screen.
    with pytest.raises(produce_guard.GuardBlocked):
        produce_guard.ProduceGuard().check_tap(v, close.text, "close 「お知らせ」")

    run = _mock_run()
    home = _home_view(v.ts + 1.0)
    run.scene = AsyncMock(side_effect=[v, home])
    assert asyncio.run(run.home()) is home
    run.tap.assert_awaited_once()
    assert run.tap.await_args.args[0] is close


def test_wave78d_saved_paused26_file_if_present():
    saved = Path("/tmp/live_paused26_scene.json")
    if not saved.exists():
        pytest.skip("saved live_paused26_scene.json not present")
    raw = json.loads(saved.read_text(encoding="utf-8"))
    v = View.parse(raw.get("payload", raw))
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == "閉じる"
    assert close.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)


def test_wave78d_tabbed_passive_jewel_headline_card_allowed():
    payload = copy.deepcopy(_paused26_payload())
    for el in payload["elements"]:
        if el.get("kind") == "button" and "衣装ショップ" in el.get("text", ""):
            el["text"] = "最大でジュエル5,000個プレゼント!"
    v = View.parse(payload)
    close = actions._announcement_close_button(v)
    assert close is not None
    assert close.text == "閉じる"


@pytest.mark.parametrize(
    ("state", "box"),
    [
        ("primary", (0.0759, 0.1427, 0.85, 0.0833)),
        ("secondary", (0.0759, 0.74, 0.85, 0.06)),
        ("secondary", (0.0759, 0.79, 0.85, 0.05)),
        ("secondary", (0.0759, 0.0625, 0.85, 0.05)),
        ("secondary", (0.20, 0.1427, 0.50, 0.0833)),
        ("secondary", (0.55, 0.1427, 0.35, 0.0833)),
        ("secondary", (0.02, 0.1427, 0.85, 0.0833)),
    ],
)
def test_wave78d_rejects_primary_misplaced_or_narrow_headline_card(
    state: str, box: tuple[float, float, float, float]
):
    payload = copy.deepcopy(_paused26_payload())
    for el in payload["elements"]:
        if el.get("kind") == "button" and "衣装ショップ" in el.get("text", ""):
            el["state"] = state
            el["box"] = list(box)
    v = View.parse(payload)
    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()


@pytest.mark.parametrize(
    "label",
    [
        "衣装ショップ(¥)",
        "衣装ショップ￥500",
        "衣装ショップ$5",
        "衣装ショップ500円",
        "衣装ショップ円",
        "衣装ショップ価格改定",
        "衣装ショップ JPY100",
        "衣装ショップで購入",
        "衣装ショップで交換",
        "衣装ショップで引く",
        "衣装ショップで決定",
        "衣装ショップを実行",
        "ジュエルを消費",
        "衣装ショップ はい",
        "衣装ショップ OK",
        "衣装ショップ確認",
        "衣装ショップで使用",
        "ジュエルで回復",
        "ショップキャンセル",
        "無償ジュエル配布",
        "有償ジュエル限定",
        "石500個プレゼント",
        "スタージュエル開催",
        "ショップ",
        "ショップへ",
        "衣装ショップへ",
        "ジュエル",
        "ジュエルへ",
    ],
)
def test_wave78d_rejects_headline_card_with_price_action_cta_or_non_bare_jewel(label: str):
    payload = copy.deepcopy(_paused26_payload())
    for el in payload["elements"]:
        if el.get("kind") == "button" and "衣装ショップ" in el.get("text", ""):
            el["text"] = label
    v = View.parse(payload)
    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()


@pytest.mark.parametrize(
    "mutation",
    ["drop_bug", "drop_pr", "drop_both", "upper_half_tabs", "reversed_order", "misaligned_rows"],
)
def test_wave78d_rejects_headline_card_without_valid_announcement_tabs(mutation: str):
    payload = copy.deepcopy(_paused26_payload())
    els = payload["elements"]
    if mutation == "drop_bug":
        els[:] = [e for e in els if e.get("text") != "不具合"]
    elif mutation == "drop_pr":
        els[:] = [e for e in els if e.get("text") != "PR"]
    elif mutation == "drop_both":
        els[:] = [e for e in els if e.get("text") not in ("不具合", "PR")]
    elif mutation == "upper_half_tabs":
        for e in els:
            if e.get("text") in ("不具合", "PR"):
                e["box"][1] = 0.25
    elif mutation == "reversed_order":
        for e in els:
            if e.get("text") == "不具合":
                e["box"][0] = 0.75
            elif e.get("text") == "PR":
                e["box"][0] = 0.44
    elif mutation == "misaligned_rows":
        for e in els:
            if e.get("text") == "PR":
                e["box"][1] = 0.68

    v = View.parse(payload)
    assert actions._announcement_close_button(v) is None
    run = _mock_run()
    with pytest.raises(actions.Failed, match="refusing to dismiss unverified お知らせ dialog"):
        asyncio.run(run.close_dialog(v))
    run.tap.assert_not_awaited()
