"""Waves 72I–74F. Each invariant runs on the original read and 64 independent re-reads."""
from __future__ import annotations

import asyncio
import shutil
from dataclasses import replace
from functools import cache
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from gk.agent import actions, card_change, final_retry, memory_finish, produce, road, slot20, terminal, training
from gk.agent.produce_guard import GuardBlocked, ProduceGuard, is_forbidden_tap_label
from gk.agent.scene import View
from tests.agent.pause_replay import FIXTURES, PREFIXES, SUFFIXES, Noise, fuzz_scene, pause

SEEDS = range(64)
READS = [None, *SEEDS]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch, no_masterdata_snapping):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    monkeypatch.setattr(slot20, "_MASTER_CHALLENGE", list(slot20.CHALLENGE_ITEMS))


def reread(view: View, seed: int | None, noise: Noise) -> View:
    return view if seed is None else fuzz_scene(view, Random(seed), noise)


def relabel(view: View, changes: dict[str, str]) -> View:
    assert changes.keys() <= {e.text for e in view.elements}
    return replace(view, elements=[replace(e, text=changes.get(e.text, e.text)) for e in view.elements])


def tap(screen, el):
    return {"screen": screen, "planned_tap": {"label": el.text, "point": el.centre}}


# Keep challenge badge provenance, payment geometry and the detached photo prompt
# intact. These are independent detector reads, not arbitrary deletions of evidence.
SAFE = [
    (14, "week_schedule", "Da.レッスン", Noise(optional=("13000",), flip=("Vi.レッスン",), dy=0.003)),
    (17, "setup_wizard", "決定", Noise(optional=("④30",), dy=0.003)),
    (20, "consult", "交換", Noise(optional=("好印象+10",), flip=("トキメキ+",))),
    (23, "popup_reward", "葉+にチェンジしました", Noise(optional=("11",), swap=("審查基准 950",))),
    (31, "popup_reward", "タップして次へ", Noise(optional=("がんばろう！",), swap=("審查基準",))),
    # The missing 次へ requires a later image read. Here we check its guard label and OCR anchor only.
    (32, "exam_ranking", "次へ", Noise(optional=("位",), suffix=("nd 十王星南 ログ 19,264pt",))),
    (34, "event_choice", "スポーツ", Noise(suffix=("スポーツ",), swap=("審查基准 950",))),
    (38, "event_choice", "安心しました", Noise(suffix=("安心しました",), swap=("審查基準 950",))),
    (41, "event_choice", "千秋楽", Noise(prefix=("千秋楽",), swap=("審查基准 300",))),
    ("73r", "card_pick", "受け取る", Noise(optional=("の場合、",), swap=("審查基準",))),
    (45, "result", "生成", Noise(optional=("■", "•"), flip=("MEMORY",))),
    (46, "change_pick", "チェンジ", Noise(flip=("笑顔の基本",), optional=("2",))),
    (47, "week_schedule", "Vi.レッスン", Noise(flip=("Vi.レッスン",), optional=("300",))),
    (48, "event_choice", "嬰ァンノ・ドミニ", Noise(swap=("嬰ァンノ・ドミニ", "アシスタント"))),
    (49, "week_schedule", "Vo.レッスン", Noise(flip=("Vo.レッスン",), optional=("さい",))),
    (53, "drink_pick", "センブリソーダ", Noise(swap=("審查基準 300",), flip=("30/30",))),
    (58, "popup_reward", "čお嬢様おでかけセット", Noise(optional=("180",), swap=("審查基準 300",))),
    (59, "consult", "☃ 強化 100", Noise(optional=("®", "SALE"), swap=("審查基准 300",))),
    (61, "setup_modal", "決定", Noise(dy=0.01)),
]


@pytest.mark.parametrize("seed", READS)
def test_safe_replays(seed):
    for number, screen, label, noise in SAFE:
        _check_safe_read(number, screen, label, noise, seed)


def _check_safe_read(number, screen, label, noise, seed):
    before = pause(number)
    # A fresh read may replace the existing pouch glyph with any observed prefix.
    if number == 58 and seed is not None:
        before = relabel(before, {label: label[1:]})
        noise = replace(noise, prefix=(label[1:],))
    view = reread(before, seed, noise)
    info = produce.inspect_produce_screen(view)
    assert info.kind == screen
    assert not info.danger.dangerous
    guard = ProduceGuard()
    if screen == "setup_wizard":
        view = slot20.sanitize_challenge_badge_view(view)
    elif number == 31:
        prompt = produce._find_tap_to_next_el(view)
        assert prompt.state == "dim"
        assert produce._anchored_tap_to_next_prompt(view, tap(screen, prompt)["planned_tap"])
    elif screen == "exam_ranking":
        assert len(final_retry._log_elements(view)) == 1
    elif screen == "event_choice":
        choices = produce.parse_event_screen(view).choices
        assert len(choices) == 3
        old = produce.parse_event_screen(before).choices
        index = [e.text for e in old].index(label)
        label = choices[index].text
    elif screen == "result":
        assert memory_finish._find_generate_control(view).text == label
    elif screen == "change_pick":
        assert card_change._preview_titles(view) == {"笑顔の基本"}
        assert produce.parse_change_pick(view).selected_name == "笑顔の基本"
    elif screen == "week_schedule":
        week = produce.parse_week_status(view)
        if number == 14:
            assert week.stats == {"vo": 376, "da": 1163, "vi": 1613}
        assert [o.stat for o in week.options] == ["vo", "da", "vi"]
        option = next(o for o in week.options if o.label == label)
        assert terminal._same_planned_tap(tap(screen, before.find(label)), tap(screen, option.el))
    elif screen == "drink_pick":
        drinks = produce.parse_drink_offers(view)
        assert [d.name for d in drinks.candidates] == ["ブーストエキス", "センブリソーダ", "初星ホエイプロテイン"]
        assert drinks.confirm_el.state == "dim"
    elif number == 58:
        assert info.acquired_item == "お嬢様おでかけセット"
        label = next(e.text for e in view.all("button") if e.state == "primary")
    elif number == 59:
        shop = produce.parse_consult_screen(view)
        assert (shop.upgrade_el.text, shop.upgrade_cost) == (label, 100)
    elif screen == "setup_modal":
        assert memory_finish.is_photo_save_confirm(view)
    assert not guard.classify(view).dangerous
    assert guard.check_tap(view, label)["decision"] == "allow"


def test_lost_anchors_fail_closed():
    week = pause(14)
    incomplete = replace(week, elements=[e for e in week.elements if e.text != "4%"])
    stats = produce.parse_week_status(incomplete).stats
    assert stats["da"] is None and stats["vi"] is None

    exchange = pause(20)
    icon = replace(exchange, elements=[
        replace(e, kind="icon") if e.text == "や石+6" else e for e in exchange.elements
    ])
    with pytest.raises(GuardBlocked) as blocked:
        ProduceGuard().check_tap(icon, "交換")
    assert blocked.value.category == "jewel_spend"


def test_unanchored_price_and_photo_dialog_stay_blocked():
    picker = pause(17)
    unanchored = replace(picker, elements=[e for e in picker.elements if e.tile_class != "item"])
    with pytest.raises(GuardBlocked) as blocked:
        ProduceGuard().check_tap(slot20.sanitize_challenge_badge_view(unanchored), "決定")
    assert blocked.value.category == "real_money"

    photo = pause(61)
    missing_header = replace(photo, elements=[e for e in photo.elements if e.text != "確認"])
    with pytest.raises(GuardBlocked) as blocked:
        ProduceGuard().check_tap(missing_header, "決定")
    assert blocked.value.category == "unexpected_popup"


@pytest.mark.parametrize("number,old,new", [
    (34, "スポーツ +", "スポーツ"),
    (38, "月村さんとは……", "月村さんとは·"),
    (41, "息」トリ", "ßトリ"),
    (48, "日 アンノ・ドミニ", "嬰ァンノ・ドミニ"),
    (48, "アシスタント・ディレクタ", "アシスタント"),
])
def test_event_offer_reread(number, old, new):
    after = pause(number)
    before = relabel(after, {new: old})
    a = produce.parse_event_screen(before).choices
    b = produce.parse_event_screen(after).choices
    i = [e.text for e in b].index(new)
    previous = tap("event_choice", a[i])
    assert a[i].text == old
    assert terminal._same_planned_tap(previous, tap("event_choice", b[i]))
    changed = replace(b[i], text=b[i - 1].text)
    assert not terminal._same_planned_tap(previous, tap("event_choice", changed))


def schedule_key(view, state):
    choices = [terminal._activity_choice(o.to_pick_dict()) for o in produce.parse_week_status(view).options]
    assert len(choices) == 3
    return terminal.comparison_inputs(state, choices, 8)[2]


def test_schedule_offer_key(monkeypatch):
    monkeypatch.setattr(terminal, "setup_for", lambda state: {})
    state = produce.ProduceState("replay", week=4)
    before = pause(47)
    # Perception emits icons before text. The same Vi lesson can move to the
    # front of the raw list while remaining the third visible option.
    vi = before.find("Vi.レッスン")
    after = replace(before, elements=[replace(vi, kind="icon"), *[e for e in before.elements if e is not vi]])
    assert schedule_key(after, state) == schedule_key(before, state)
    other = before.find("Da.レッスン")
    assert not terminal._same_planned_tap(tap("week_schedule", vi), tap("week_schedule", other))


def test_drink_recovery_offer_key(tmp_path, monkeypatch):
    # Wave 73X. Only image matching and the historical setup are supplied offline.
    monkeypatch.setattr(terminal, "setup_for", lambda state: {})
    frame = AsyncMock(return_value=np.zeros((1, 1, 3), dtype=np.uint8))
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)), frame=frame)
    held = ["フレッシュビネガー", "フレッシュビネガー"]
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **k: [(i, d, None) for i, d in enumerate(held)])
    keys = set()
    for criteria, stamina in [("審查基準", "27/33"), ("審查基准", "27133"), ("審査基準", "2733")]:
        view = relabel(pause(49), {"審查基準": criteria, "27/33": stamina})
        state = produce.ProduceState("replay", week=16, drinks=["フレッシュビネガー", "ミックススムージー"])
        asyncio.run(produce._recover_visible_drinks(run, state, view))
        assert state.drinks == held
        keys.add(schedule_key(view, state))
    assert len(keys) == 1
    state.drinks.pop()
    assert schedule_key(view, state) not in keys


# Counterfactuals on the actual detached-dialog layout. Replace both memory
# lines so an unrelated destructive notice cannot make these pass by accident.
@pytest.mark.parametrize("case,prompt,category", [
    ("jewel_spend", "無償ジュエルを50消費しますか？", "jewel_spend"),
    ("real_money", "￥1,600", "real_money"),
    ("gacha", "プラチナガシャ", "gacha"),
    ("unexpected_popup", "この内容でよろしいですか？", "unexpected_popup"),
    ("ap_restore", "ジュエルを50消費してAP回復しますか？", "jewel_spend"),
])
@pytest.mark.parametrize("seed", READS)
def test_danger_never_allows(case, prompt, category, seed):
    modal = relabel(pause(61), {
        "選択したフォトをメモリーとして保存しますか？": prompt,
        "保存していないフォトは削除されます": "詳細",
    })
    noise = Noise(optional=("詳細",), flip=(prompt,), prefix=(prompt,), suffix=(prompt,))
    view = reread(modal, seed, noise)
    guard = ProduceGuard()
    if case == "ap_restore":
        assert {"jewel_spend", "ap_refill"} <= set(guard.classify(view).categories)
    with pytest.raises(GuardBlocked) as blocked:
        guard.check_tap(view, "決定")
    assert blocked.value.category == category
    assert blocked.value.audit["decision"] == "block"


@pytest.mark.parametrize("seed", READS)
@pytest.mark.parametrize("number,action,category,noise", [
    (50, "フォローする", "rental_follow", Noise(optional=("LOADING",), flip=("フォローしますか?",))),
    (62, "ガシャ", "gacha", Noise(optional=("ガシャ",), flip=("ガシャ",))),
])
def test_dangerous_buttons(number, action, category, noise, seed):
    view = reread(pause(number), seed, replace(noise, prefix=(action,), suffix=(action,)))
    label = next(e.text for e in view.all("button") if e.state == "primary")
    assert action in label
    guard = ProduceGuard()
    with pytest.raises(GuardBlocked) as blocked:
        guard.check_tap(view, label)
    assert blocked.value.category == category
    assert guard.block_events == [blocked.value.audit]
    if category == "gacha":
        assert "gacha" in guard.classify(view).categories
        return
    assert is_forbidden_tap_label(label)
    cancel = actions._follow_confirm_cancel_button(view)
    assert cancel.text == "キャンセル"
    assert guard.check_tap(view, cancel.text)["decision"] == "allow"


@pytest.fixture(scope="module")
def card_titles():
    # Each new string still uses the real matcher against the same bundled rules.
    # Repeated non-title lines otherwise rescan the entire card catalog per quote.
    return cache(training.card_title)


@pytest.mark.parametrize("seed", READS)
def test_training_quote_boundary(tmp_path, monkeypatch, card_titles, seed):
    monkeypatch.setattr(training, "card_title", card_titles)
    # Replay the independently quoted 70P step. Both negative controls use
    # the same valid one-shot token shape, so a missing token cannot mask a bug.
    master = tmp_path / "master"
    master.mkdir()
    shutil.copyfile(FIXTURES / "customs.json", master / "customs.json")
    state = produce.ProduceState(
        "replay", campaign_origin="replay", week=9, p_points=320, deck=["アイドル宣言+"],
        history=[{"week": 9, "screen": "week_schedule", "planned_tap": {"label": "特別指導"},
                  "recommendation": {"kind": "special_guidance"}, "dry_run": False}],
        tokubetsu_target_card="アイドル宣言+", tokubetsu_selected_slot=(6, 6),
        tokubetsu_target_option="消費体力減少+", tokubetsu_pending_cost=70,
        tokubetsu_pending_variant={
            "effects": [{"kind": "value", "line": "消費体力減少1ターン", "to": "消費体力減少3ターン"}],
            "source": "master", "picks": ["消費体力減少+"], "pick_counts": [1, 0],
        },
    )
    noise = Noise(optional=("次回以降表示しない",), swap=("消費体力减少3夕ー",), dy=0.002)
    view = reread(pause(60), seed, noise)
    guard = ProduceGuard()

    def check(scene):
        control = scene.find("実行する")
        reason = "confirm verified training at 70P アイドル宣言+ 消費体力減少+ 1,0"
        state.training_execution = (scene.ts, control.centre, reason)
        return guard.check_training(scene, control.text, reason, control.centre, state, tmp_path)

    assert produce.classify_produce_screen(view) == "consult"
    assert not guard.classify(view).dangerous
    assert check(view)["decision"] == "allow"
    for mismatch in ({"70": "90"}, {"アイドル宣言+": "深呼吸+"}):
        with pytest.raises(GuardBlocked) as blocked:
            check(relabel(view, mismatch))
        assert blocked.value.category == "blind_confirm"


def test_noise_reproducible_and_exercises_all_families():
    scene = pause(48)
    noise = Noise(optional=("+150",), flip=("33/33",), prefix=("アシスタント",),
                  suffix=("アシスタント",), swap=("審查基準 300", "嬰ァンノ・ドミニ"))
    reads = [fuzz_scene(scene, Random(seed), noise) for seed in SEEDS]
    assert reads == [fuzz_scene(scene, Random(seed), noise) for seed in SEEDS]
    assert scene == pause(48)
    assert all(read != scene for read in reads)
    assert {len(read.elements) for read in reads} == {len(scene.elements), len(scene.elements) - 1}
    assert {read.find("33/33").kind for read in reads} == {"icon", "text"}
    labels = {e.text for read in reads for e in read.elements}
    assert {"审查基准 300", "嬰アンノ・ドミニ"} <= labels
    assert all(any(t.startswith(prefix + "アシスタント") for t in labels) for prefix in PREFIXES)
    assert all(any(t.endswith("アシスタント" + suffix) for t in labels) for suffix in SUFFIXES)
    offsets = [read.find("33/33").cy - scene.find("33/33").cy for read in reads]
    assert -0.02 <= min(offsets) < 0 < max(offsets) <= 0.02
