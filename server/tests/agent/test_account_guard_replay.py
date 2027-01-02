"""Offline exact joins and fail-closed controls for Wave 75I."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import account_guard, day_reset, memory_finish, produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View

CLI = Path(__file__).resolve().parents[3] / "tools/agent/replay_account_guard.py"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))


def test_archive_join_and_denial_limit(tmp_path):
    (tmp_path / "runs").mkdir()
    evidence = tmp_path / "evidence" / "trimmed"
    evidence.mkdir(parents=True)
    reward = dict(kind="text", text="メモリー効果", box=[0.2, 0.3, 0.6, 0.1])
    tap = dict(label=reward["text"], point=[0.5, 0.35])
    rows = [dict(step=i, screen="popup_reward", planned_tap=tap) for i in range(1, 8)]
    events = [
        dict(event="scene", scene=dict(ts=1, elements=[reward])),
        dict(event="scene", scene=dict(ts=2, elements=[reward, dict(reward, text="ジュエルを消費")])),
        dict(event="scene", scene=dict(elements=[reward])),
    ]
    for step, ts in enumerate([1, 2, 2, 1.000001, None, 1, 1], 1):
        events.append(dict(event="decision", screen="result" if step == 6 else "popup_reward",
                           step=step, scene_ts=ts, recommendation=dict(action="dismiss_popup")))
    events.append(events[-1])
    (tmp_path / "runs/trimmed.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (evidence / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    for limit, expected in [(2, 0), (1, 1)]:
        proc = subprocess.run([sys.executable, CLI, tmp_path, "--max-denials", str(limit)],
                              capture_output=True, text=True, cwd=tmp_path)
        assert proc.returncode == expected, proc.stderr
        result = json.loads(proc.stdout)
        assert result["taps"] == 7 and result["checked"] == 3 and result["allowed"] == 1
        assert result["unscored"] == 4
        assert result["unscored_reasons"] == dict(no_exact_scene=2, missing_decision=1, ambiguous_join=1)
        assert result["denied"] == 2
        group, = result["groups"]
        assert group["deny"] == "account_danger" and group["reason"] == "dangerous scene"
        assert group["count"] == 2 and group["example"]["step"] == 2
        assert group["screen"] == "popup_reward" and group["action"] == "dismiss_popup"


def authorize(els, target, kind, *, point=None, lease="in_produce"):
    return account_guard.authorize(View(els, 1), target, point or target.centre, None, {"kind": kind}, lease)


def test_reward_requires_passive_bound_text_and_recognized_screen():
    reward = El("text", (0.2, 0.3, 0.6, 0.1), "メモリー効果")
    assert authorize([reward], reward, "advance_reward")["allowed"]
    assert not authorize([reward], reward, "advance_reward", point=(0.1, 0.1))["allowed"]
    unknown = El("text", reward.box, "説明")
    assert not authorize([unknown], unknown, "advance_reward")["allowed"]
    for obstacle in [El("dialog", (0.1, 0.5, 0.8, 0.4), "確認"),
                     El("button", reward.box, reward.text), El("button", reward.box, "決定"),
                     El("text", reward.box, "ジュエルを消費")]:
        assert not authorize([reward, obstacle], reward, "advance_reward")["allowed"]


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_memory_guard_uses_dispatch_point_before_tapping(monkeypatch, mode):
    monkeypatch.setenv("GK_ACCOUNT_GUARD", mode)
    run = SimpleNamespace(tap=AsyncMock())
    guard = ProduceGuard()
    el = El("button", (0.25, 0.7, 0.5, 0.08), "次へ", "primary")
    call = memory_finish._guarded_tap(run, View([el], 1), el, "advance", guard=guard, point=(0.1, 0.1))
    if mode == "enforce":
        with pytest.raises(GuardBlocked, match="target"):
            asyncio.run(call)
        run.tap.assert_not_awaited()
    else:
        asyncio.run(call)
        run.tap.assert_awaited_once()
    entry, = guard.audit_log
    decision = entry["account_guard"]
    assert decision["deny"] == "target" and decision["mode"] == mode
    assert decision["capability"] == {"kind": "finish_memory"} and decision["lease"] == "post_produce"


def test_rechecked_download_has_network_authority(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "enforce")
    button = El("button", (0.5, 0.8, 0.35, 0.06), "決定", "primary")
    header = El("dialog", (0.1, 0.6, 0.8, 0.35), "データダウンロード")
    body = El("text", (0.2, 0.7, 0.5, 0.04), "ゲームデータのダウンロードを行います")
    prompt = [header, body, button]
    guard = ProduceGuard()
    run = SimpleNamespace(scene=AsyncMock(return_value=View(prompt, 2)), step=AsyncMock(),
                          tap=AsyncMock(side_effect=StopAsyncIteration))
    with pytest.raises(StopAsyncIteration):
        asyncio.run(day_reset.recover(run, tmp_path, produce.ProduceState(run_id="test", dry_run=False),
                                      guard, None, View(prompt, 1)))
    run.tap.assert_awaited_once()
    decision = guard.audit_log[-1]["account_guard"]
    assert decision["allowed"] and decision["capability"] == {"kind": "retry_network"}
    for items in [[button], [header, button], [*prompt, El("text", body.box, "ジュエルを消費")],
                  [*prompt, El("dialog", header.box, "不明")]]:
        assert not authorize(items, button, "retry_network", lease="none")["allowed"]


def test_selected_choice_must_match_controller_index_and_bound_button():
    first = El("button", (0.08, 0.5, 0.84, 0.06), "英語", "secondary")
    answer = El("button", (0.08, 0.6, 0.84, 0.06), "スポーツ", "primary")
    fast = El("button", (0.76, 0.9, 0.18, 0.05), "以早送り")
    items = [first, answer, fast]

    def confirm(els, target=answer, index=1):
        report = dict(screen="event_choice", recommendation=dict(action="confirm_choice", choice_index=index))
        cap = account_guard.capability_for(report, produce.ProduceState(run_id="choice"))
        return account_guard.authorize(View(els, 1), target, target.centre, None, cap, "in_produce")["allowed"]

    assert confirm(items)
    assert not confirm(items, index=0)
    assert not confirm(items, first)
    assert not confirm([first, answer])
    assert not confirm([*items, El("dialog", first.box, "確認")])
    assert not confirm([*items, El("text", first.box, "ジュエルを消費")])
    assert not confirm([El("button", first.box, first.text, "primary"), answer, fast])
    assert not authorize(items, answer, "confirm_offer")["allowed"]


def test_repaired_schedule_label_needs_stat_and_unobstructed_badge():
    lesson = El("text", (0.35, 0.75, 0.3, 0.05), "Da.lスン")
    badge = El("text", (0.43, 0.81, 0.14, 0.04), "SELECT")
    target = El("text", lesson.box, "Da.レッスン")
    assert authorize([lesson, badge], target, "confirm_schedule")["allowed"]
    for items in [[lesson], [badge], [lesson, badge, badge],
                  [lesson, badge, El("button", lesson.box, "決定")],
                  [lesson, badge, El("dialog", lesson.box, "確認")],
                  [lesson, badge, El("text", lesson.box, "ジュエルを消費")],
                  [badge, El("text", lesson.box, "Vi.lスン")]]:
        assert not authorize(items, target, "confirm_schedule")["allowed"]


@pytest.mark.parametrize("label", ["DSKIP", "d SKIP", "以早送り", "Ⅷ早送り"])
def test_dialogue_icon_repair_is_whole_label_only(label):
    el = El("text", (0.3, 0.8, 0.2, 0.05), label)
    assert authorize([el], el, "advance_dialogue")["allowed"]
    canonical = El("text", el.box, "SKIP" if label.endswith("SKIP") else "早送り")
    assert authorize([el], canonical, "advance_dialogue")["allowed"]
    for blocker in [El("dialog", el.box, "確認"), El("text", el.box, "ジュエルを消費")]:
        assert not authorize([el, blocker], el, "advance_dialogue")["allowed"]
    prose = El("text", el.box, label + "設定")
    assert not authorize([prose], prose, "advance_dialogue")["allowed"]


def test_dialogue_uses_active_control_instead_of_dim_skip():
    from gk.agent.handlers.event_choice import EventChoiceHandler

    skip = El("button", (0.22, 0.91, 0.16, 0.04), "DSKIP", "dim")
    fast = El("button", (0.71, 0.91, 0.18, 0.04), "早送り", "primary")
    view = View([skip, fast], 1)
    assert authorize(view.elements, skip, "advance_dialogue")["deny"] == "target"
    result = EventChoiceHandler().plan(view, None, None, {}, None)
    assert result["recommendation"]["action"] == "fast_forward"
    assert result["planned_tap"]["point"] == list(fast.centre)
    assert authorize(view.elements, fast, "advance_dialogue")["allowed"]
    fast.state = "disabled"
    assert "planned_tap" not in EventChoiceHandler().plan(view, None, None, {}, None)


def test_memory_controls_require_phase_context_and_no_competing_button():
    tap = El("text", (0.45, 0.84, 0.1, 0.04), "TAP")
    done = El("text", (0.2, 0.5, 0.6, 0.05), "メモリー生成完了")
    stage = El("button", (0.5, 0.46, 0.38, 0.04), "ステージ", "secondary")
    prod = El("button", (0.12, 0.46, 0.37, 0.04), "プロデュース", "secondary")
    header = El("text", (0.2, 0.1, 0.6, 0.05), "獲得するメモリーを選択してください")
    retry = El("button", (0.1, 0.87, 0.3, 0.05), "再生成", "secondary")
    arrow = El("button", (0.2, 0.77, 0.11, 0.06), "<", "secondary")
    compare = [header, retry, stage, prod, arrow]
    for target, items in [(tap, [tap, done]), (stage, compare), (prod, compare), (arrow, compare)]:
        assert authorize(items, target, "finish_memory", lease="post_produce")["allowed"]
        assert not authorize(items, target, "finish_memory")["allowed"]
        for els in [[target], [*items, El("dialog", header.box, "確認")],
                    [*items, El("button", target.box, "決定")], [*items, target]]:
            assert not authorize(els, target, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize(compare, retry, "finish_memory", lease="post_produce")["allowed"]


def test_reward_catalog_requires_matching_banner_and_effect():
    banner = El("button", (0.37, 0.59, 0.26, 0.04), "願いの力", "secondary")
    title = El("text", (0.37, 0.32, 0.26, 0.03), banner.text)
    effect = El("text", (0.37, 0.68, 0.26, 0.03), "集中+2")
    els = [title, banner, effect]
    assert authorize(els, banner, "advance_reward")["allowed"]
    for other in [El("button", banner.box, "購入"), El("button", banner.box, "フォローする"),
                  El("dialog", title.box, "確認"), El("text", title.box, "ジュエルを消費")]:
        assert not authorize([*els, other], banner, "advance_reward")["allowed"]
    assert not authorize([banner], banner, "advance_reward")["allowed"]
    assert not authorize(els, banner, "advance_reward", point=effect.centre)["allowed"]


@pytest.mark.parametrize("label", ["フォローする", "削除", "削除する", "購入", "破棄", "ガシャ", "ショップ", "ジュエルを消費"])
def test_irreversible_controls_never_become_receipts(label):
    button = El("button", (0.22, 0.62, 0.56, 0.06), label, "primary")
    for kind, lease in [("navigate_setup", "setup"), ("finish_memory", "post_produce"),
                        ("select_offer", "in_produce"), ("advance_reward", "in_produce")]:
        assert not authorize([button], button, kind, lease=lease)["allowed"]


def test_shadow_replay_joins_internal_taps_and_refuses_missing_scene(tmp_path):
    (tmp_path / "runs").mkdir()
    folder = tmp_path / "evidence" / "memory"
    folder.mkdir(parents=True)
    step = dict(step=1, ts=1, screen="result", recommendation=dict(action="auto_memory_finish"),
                planned_tap=dict(label="次へ", point=[0.5, 0.6]))
    (tmp_path / "runs/memory.jsonl").write_text(json.dumps(step) + '\n{"ts": 6, "event": "guard_block"}\n')
    check = dict(mode="shadow", allowed=False, deny="capability", reason="control incompatible with capability",
                 capability=dict(kind="finish_memory"), lease="post_produce")
    snapshot = dict(guard_audit=[dict(ts=t, label="TAP", account_guard=check) for t in (2, 4)])
    snapshot["guard_audit"].append(dict(ts=5.1, label="TAP", account_guard=dict(check, allowed=True, deny=None)))
    (tmp_path / "runs/memory.json").write_text(json.dumps(snapshot))
    target = dict(kind="text", text="TAP", box=[0.45, 0.84, 0.1, 0.04])
    scene = dict(ts=1, elements=[target, dict(kind="text", text="メモリー生成完了", box=[0.2, 0.3, 0.6, 0.1])])
    events = [dict(event="scene", scene=scene),
              dict(event="input", seq=2, step=1, sent_at=3, scene_ts=1, target=target),
              dict(event="input", seq=3, step=1, sent_at=5, scene_ts=1.01, target=target),
              dict(event="input", seq=4, step=1, sent_at=5.5, scene_ts=1, target=target)]
    (folder / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    proc = subprocess.run([sys.executable, CLI, tmp_path, "--shadow-run", "mem"],
                          capture_output=True, text=True, cwd=tmp_path, check=True)
    result = json.loads(proc.stdout)
    assert (result["recorded"], result["checked"], result["denied"]) == (2, 1, 0)
    assert result["unscored"] == {"missing_internal_target": 1}
    assert result["entries"][0]["point"] == pytest.approx([0.5, 0.86])
    all_checks = subprocess.run([*proc.args, "--include-allowed"], capture_output=True, text=True,
                                cwd=tmp_path, check=True)
    both = json.loads(all_checks.stdout)
    assert (both["recorded"], both["recorded_denials"], both["checked"]) == (3, 2, 2)


def test_photo_grid_binding_uses_the_detected_cell():
    badges = [El("text", (x, y, 0.08, 0.02), "自動撮影") for y in (0.3, 0.5) for x in (0.35, 0.65)]
    header = El("text", (0.3, 0.1, 0.4, 0.04), "メモリーにするフォトを選んでください")
    items = [header, *badges]
    badge, point = memory_finish.find_photo_cells(View(items, 1))[1]

    def allowed(els, at=point):
        return authorize(els, badge, "finish_memory", lease="post_produce", point=at)["allowed"]

    assert allowed(items)
    assert not allowed(badges)
    assert not allowed(items, (point[0] + 0.01, point[1]))
    assert not allowed([*items, El("button", (point[0] - 0.02, point[1] - 0.02, 0.04, 0.04), "削除")])


def test_supply_requires_the_detector_icon_and_matching_phase():
    title = El("text", (0.1, 0.03, 0.12, 0.02), "活動支給")
    box = El("icon", (0.4, 0.5, 0.2, 0.08), "支給ボックス")
    items = [title, box, El("text", (0.45, 0.03, 0.1, 0.03), "30/30"),
             El("button", (0.74, 0, 0.22, 0.12), "審查基準 300", "secondary")]
    assert authorize(items, box, "advance_reward")["allowed"]
    assert not authorize(items, box, "advance_reward", lease="post_produce")["allowed"]
    assert not authorize([title], box, "advance_reward")["allowed"]
    assert not authorize([box], box, "advance_reward")["allowed"]
    assert not authorize([*items, El("button", box.box, "決定")], box, "advance_reward")["allowed"]


def test_pitem_effect_text_is_not_the_gift_control():
    from gk.agent.handlers.base import HandlerContext
    from gk.agent.handlers.popup_reward import PopupRewardHandler

    title = El("button", (0.1, 0.66, 0.8, 0.04), "会長の完璧な計画", "primary")
    trigger = El("text", (0.17, 0.71, 0.68, 0.03), "元気効果のスキルカード獲得時、ビジュアル")
    view = View([El("button", (0.04, 0.03, 0.22, 0.09), "中間まで 3週", "secondary"),
                 El("button", (0.73, 0.03, 0.22, 0.09), "審查基准 300", "secondary"),
                 El("text", (0.45, 0.05, 0.15, 0.03), "36/36"),
                 El("text", (0.51, 0.08, 0.10, 0.03), "280"),
                 title, trigger, El("text", (0.18, 0.74, 0.4, 0.03), "が200以上の場合、"),
                 El("text", (0.18, 0.77, 0.6, 0.03), "ランダムなPドリンク（SR以上）を獲得"),
                 El("text", (0.18, 0.81, 0.5, 0.03), "(プロデュース中4回)")], 1)
    info = produce.inspect_produce_screen(view)
    assert info.supply_gift_target == trigger
    ctx = HandlerContext(deals=1, guard=ProduceGuard(), persist=False)
    result = PopupRewardHandler().plan(view, info, produce.ProduceState(run_id="receipt"), {"parsed": {}}, ctx)
    assert result["planned_tap"]["point"] == list(title.centre)
    assert authorize(view.elements, title, "advance_reward")["allowed"]
    assert not authorize(view.elements, trigger, "advance_reward")["allowed"]


def test_wave76y_post_produce_memory_controls_and_carousel_layout():
    # 1. `生成` on verified `MEMORY` screen (PostProduce only, never with `再生成`).
    gen = El("button", (0.35, 0.70, 0.30, 0.12), "生成", "primary")
    mem = El("text", (0.35, 0.10, 0.30, 0.04), "MEMORY")
    assert authorize([gen, mem], gen, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize([gen], gen, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize([gen, mem, El("button", (0.1, 0.87, 0.3, 0.05), "再生成", "secondary")],
                         gen, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize([gen, mem], gen, "finish_memory", lease="in_produce")["allowed"]

    # 2. `TAP` on produce-card (`開始時に獲得`), `コンテスト`, and sparkle reveal screens.
    tap = El("text", (0.45, 0.845, 0.10, 0.029), "TAP")
    for reveal in [
        [El("text", (0.34, 0.13, 0.32, 0.04), "プロデュース"),
         El("text", (0.18, 0.64, 0.19, 0.02), "開始時に獲得"), tap],
        [El("text", (0.35, 0.13, 0.30, 0.04), "コンテスト"),
         El("text", (0.15, 0.40, 0.30, 0.03), "パステル気分+"),
         El("text", (0.55, 0.40, 0.30, 0.03), "輝くキミへ+"), tap],
        [El("text", (0.1, 0.2, 0.08, 0.04), "■"), El("text", (0.8, 0.3, 0.08, 0.04), "■"),
         El("text", (0.3, 0.6, 0.08, 0.04), "■"), tap],
    ]:
        assert authorize(reveal, tap, "finish_memory", lease="post_produce")["allowed"]
    # Negative: bare TAP, too-sparse コンテスト, or hub cues remain denied.
    assert not authorize([tap], tap, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize([El("text", (0.35, 0.13, 0.30, 0.04), "コンテスト"), tap],
                         tap, "finish_memory", lease="post_produce")["allowed"]

    # 3. Synthesized `<` carousel arrow uses anchor-relative layout verification.
    header = El("button", (0.0, 0.0, 1.0, 0.104), "獲得するメモリーを選択してください", "secondary")
    reroll = El("button", (0.032, 0.883, 0.254, 0.045), "再生成", "secondary")
    anchor = El("text", (0.398, 0.779, 0.20, 0.025), "再生成1回目")
    compare = [header, reroll, anchor]
    arrow = memory_finish._carousel_arrow_target(View(compare, 1), anchor, "before")
    assert authorize(compare, arrow, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize(compare, arrow, "finish_memory", lease="post_produce",
                         point=(arrow.centre[0] + 0.05, arrow.centre[1]))["allowed"]
    assert not authorize([*compare, El("dialog", header.box, "確認")],
                         arrow, "finish_memory", lease="post_produce")["allowed"]
    assert not authorize([*compare, El("button", arrow.box, "削除", "primary")],
                         arrow, "finish_memory", lease="post_produce")["allowed"]


def test_wave76y_consult_delete_exchange_schedule_ranking_and_pitem():
    # 1. `相談` skill-card deletion (`削除 ©100`, `delete_pick`, `スキルカード削除`) vs memory/account `削除`.
    hub_del = El("button", (0.513, 0.729, 0.413, 0.056), "削除 ©100", "secondary")
    hub = [
        El("button", (0.044, 0.019, 0.222, 0.092), "相談", "secondary"),
        El("text", (0.169, 0.229, 0.663, 0.024), "Pポイントと交換するものを選んでください"),
        El("button", (0.13, 0.681, 0.741, 0.037), "持っているスキルカードの強化や削除ができます。", "secondary"),
        El("button", (0.333, 0.817, 0.335, 0.062), "交換する", "dim"),
        hub_del,
    ]
    assert authorize(hub, hub_del, "select_offer")["allowed"]

    pick_del = El("button", (0.522, 0.877, 0.352, 0.058), "削除", "primary")
    picker = [
        El("button", (0.0, 0.022, 0.394, 0.044), "削除", "secondary"),
        El("button", (0.048, 0.207, 0.207, 0.038), "強化確認", "secondary"),
        El("button", (0.126, 0.875, 0.356, 0.062), "キャンセル", "secondary"),
        pick_del,
        El("button", (0.6, 0.925, 0.193, 0.025), "P 100", "dim"),
        El("tile", (0.111, 0.31, 0.165, 0.094), "思い出し笑い"),
        El("tile", (0.315, 0.31, 0.167, 0.093), "手拍子"),
        El("tile", (0.518, 0.31, 0.165, 0.094), "基本"),
    ]
    assert authorize(picker, pick_del, "confirm_offer")["allowed"]

    pay_modal = [
        El("button", (0.037, 0.484, 0.767, 0.049), "スキルカード削除", "dim"),
        El("text", (0.07, 0.561, 0.787, 0.021), "Pポイントを使用してスキルカードを削除しますか?"),
        El("button", (0.126, 0.875, 0.356, 0.062), "キャンセル", "secondary"),
        pick_del,
    ]
    assert authorize(pay_modal, pick_del, "spend_p_points")["allowed"]
    # Explicit negative checks: memory/account/post_produce/setup `削除` MUST STAY DENIED.
    assert not authorize([*pay_modal, El("text", (0.1, 0.1, 0.4, 0.04), "メモリー")],
                         pick_del, "spend_p_points")["allowed"]
    assert not authorize(pay_modal, pick_del, "spend_p_points", lease="post_produce")["allowed"]
    assert not authorize([El("text", (0.1, 0.4, 0.6, 0.05), "メモリー削除"), pick_del],
                         pick_del, "finish_memory", lease="post_produce")["allowed"]

    # 2. `交换` -> `交換` on verified 相談 `交換確認`.
    ex_btn = El("button", (0.522, 0.877, 0.352, 0.058), "交换", "primary")
    ex_modal = [
        El("dialog", (0.037, 0.4, 0.926, 0.506), "交換確認"),
        El("text", (0.07, 0.477, 0.554, 0.021), "Pポイントを使用して交換しますか?"),
        El("button", (0.126, 0.875, 0.356, 0.062), "キャンセル", "secondary"),
        ex_btn,
    ]
    assert authorize(ex_modal, ex_btn, "spend_p_points")["allowed"]

    # 3. `相談` 2nd tap over OCR `旧談` with verified tooltip.
    ws_els = [
        El("button", (0.044, 0.019, 0.222, 0.092), "最終まで 1週", "secondary"),
        El("button", (0.193, 0.606, 0.615, 0.079), "Pポイントを消費し、 様々なメリット効果を得られます。", "secondary"),
        El("button", (0.281, 0.715, 0.213, 0.138), "旧談", "secondary"),
        El("text", (0.535, 0.827, 0.154, 0.032), "特别指導"),
    ]
    assert authorize(ws_els, El("text", (0.349, 0.819, 0.077, 0.024), "相談"), "confirm_schedule")["allowed"]

    # 4. `exam_ranking` primary `次` (for `次へ`) and `刁`.
    rank_base = [
        El("button", (0.037, 0.205, 0.926, 0.104), "1st 花海 咲季 403,490Pt", "dim"),
        El("button", (0.037, 0.318, 0.926, 0.104), "藤田ことね 2nd 366,711pt ログ", "dim"),
        El("button", (0.028, 0.862, 0.256, 0.045), "再挑戦", "secondary"),
    ]
    btn_short = El("button", (0.326, 0.856, 0.352, 0.058), "次", "primary")
    btn_garble = El("button", (0.322, 0.854, 0.356, 0.062), "刁", "primary")
    assert authorize([*rank_base, btn_short], El("button", btn_short.box, "次へ", "primary"),
                     "advance_ranking", lease="post_produce")["allowed"]
    assert authorize([*rank_base, btn_garble], btn_garble,
                     "advance_ranking", lease="post_produce")["allowed"]

    # 5. `ガラスはつみ（白)` P-item popup with `21枚以上の場合、` rule line.
    pitem_btn = El("button", (0.128, 0.660, 0.772, 0.081), "ガラスはつみ（白)", "secondary")
    pitem_els = [
        El("button", (0.044, 0.029, 0.222, 0.092), "888 中間試験", "secondary"),
        El("button", (0.733, 0.029, 0.222, 0.092), "審查基准 300", "secondary"),
        pitem_btn,
        El("text", (0.091, 0.709, 0.694, 0.034), "セツン開始時、スキルカード（R以上）が"),
        El("text", (0.109, 0.742, 0.276, 0.029), "21枚以上の場合、"),
        El("text", (0.098, 0.790, 0.765, 0.042), "よろ名前克願基本毒奢むスキルカードを除外に"),
        El("text", (0.113, 0.828, 0.083, 0.027), "移動"),
    ]
    assert authorize(pitem_els, pitem_btn, "advance_reward")["allowed"]


def test_wave78c_overflow_scroll_and_row_toggle_layout_verification(monkeypatch):
    monkeypatch.setenv("GK_DATA", "/media/gakumas/data")
    # 1. Top view of `Pドリンク所持上限` (scroll down + unselected Row 0 toggle).
    top_els = [
        El("button", (0.037, 0.062, 0.767, 0.049), "Pドリンク所持上限", "dim"),
        El("button", (0.074, 0.719, 0.852, 0.083), "手札をすべて入れ替える 体力回復2", "dim"),
        El("button", (0.326, 0.877, 0.352, 0.058), "残す", "primary"),
        El("text", (0.069, 0.138, 0.604, 0.024), "Pドリンク所持数が上限に達しています。"),
        El("text", (0.070, 0.166, 0.617, 0.025), "保持しておくドリンクを選んでください。"),
        El("text", (0.082, 0.233, 0.391, 0.027), "受け取ったドリンク"),
        El("text", (0.082, 0.468, 0.346, 0.028), "手持ちのドリンク"),
        El("text", (0.226, 0.293, 0.539, 0.024), "次に使用するアクティブスキル"),
        El("text", (0.293, 0.527, 0.337, 0.024), "パラメータ上昇量増加"),
        El("text", (0.226, 0.556, 0.250, 0.024), "10% (5ターン)"),
        El("text", (0.226, 0.584, 0.359, 0.024), "スキルカードを2枚引く"),
        El("text", (0.411, 0.933, 0.191, 0.024), "あと0個選択"),
        El("tile", (0.083, 0.329, 0.118, 0.067), "特製ハツボシエキス", tile_class="drink"),
        El("tile", (0.083, 0.578, 0.118, 0.067), "センブリソーダ", tile_class="drink"),
        El("tile", (0.083, 0.727, 0.118, 0.067), "ミックススムージー", tile_class="drink"),
    ]
    top_view = View(top_els, 1)
    swipe_down = produce._overflow_list_swipe(top_view, up=False)
    assert swipe_down is not None
    scroll_el = El("text", (0.082, 0.468, 0.346, 0.028), "手持ちのドリンク")
    assert account_guard.authorize(
        top_view, scroll_el, swipe_down[0], swipe_down[1], {"kind": "select_offer"}, "in_produce"
    )["allowed"]
    # Wrong lease or dialog or shifted drag endpoint must fail closed.
    assert not account_guard.authorize(
        top_view, scroll_el, swipe_down[0], swipe_down[1], {"kind": "select_offer"}, "post_produce"
    )["allowed"]
    assert not account_guard.authorize(
        top_view, scroll_el, swipe_down[0], (swipe_down[1][0], swipe_down[1][1] - 0.05),
        {"kind": "select_offer"}, "in_produce",
    )["allowed"]
    # Row 0 checkbox toggle (特製ハツボシエキス) is verified via anchor-derived layout.
    dp_top = produce.parse_drink_offers(top_view)
    produce._bind_overflow_rows(top_view, dp_top)
    produce._resolve_overflow_names(dp_top.overflow_rows)
    row0 = next(r for r in dp_top.overflow_rows if r.drink_name == "特製ハツボシエキス")
    assert account_guard.authorize(
        top_view, El("button", (0, 0, 0, 0), "特製ハツボシエキス"), row0.point, None,
        {"kind": "select_offer"}, "in_produce",
    )["allowed"]

    # 2. Scrolled-down modal (`受け取ったドリンク` clipped off top, Row 3 visible).
    scrolled_els = [
        El("button", (0.037, 0.062, 0.767, 0.049), "Pドリンク所持上限", "dim"),
        El("button", (0.074, 0.640, 0.852, 0.083), "手札をすべて入れ替える 口 体力回復2", "dim"),
        El("button", (0.074, 0.742, 0.852, 0.083), "ランダムな強化済みスキルカード （SSR）を、手札に生成", "dim"),
        El("button", (0.326, 0.877, 0.352, 0.058), "残す", "dim"),
        El("text", (0.070, 0.141, 0.602, 0.021), "Pドリンク所持数が上限に達しています。"),
        El("text", (0.070, 0.166, 0.617, 0.025), "保持しておくドリンクを選んでください。"),
        El("text", (0.082, 0.389, 0.344, 0.027), "手持ちのドリンク"),
        El("text", (0.293, 0.449, 0.339, 0.024), "パラメータ上昇量増加"),
        El("text", (0.224, 0.477, 0.252, 0.024), "10%(5ターン)"),
        El("text", (0.226, 0.505, 0.359, 0.024), "スキルカードを2枚引く"),
        El("text", (0.407, 0.933, 0.194, 0.024), "あと1個選択"),
        El("tile", (0.085, 0.250, 0.118, 0.066), "特製ハツボシエキス", tile_class="drink"),
        El("tile", (0.085, 0.498, 0.118, 0.067), "センブリソーダ", tile_class="drink"),
        El("tile", (0.083, 0.648, 0.118, 0.066), "ミックススムージー", tile_class="drink"),
        El("tile", (0.083, 0.751, 0.118, 0.067), "初星スペシャル青汁", tile_class="drink"),
    ]
    scrolled_view = View(scrolled_els, 2)
    dp_scr = produce.parse_drink_offers(scrolled_view)
    produce._bind_overflow_rows(scrolled_view, dp_scr)
    produce._resolve_overflow_names(dp_scr.overflow_rows)
    row3 = next(r for r in dp_scr.overflow_rows if r.drink_name == "初星スペシャル青汁")
    assert account_guard.authorize(
        scrolled_view, El("button", (0, 0, 0, 0), "初星スペシャル青汁"), row3.point, None,
        {"kind": "select_offer"}, "in_produce",
    )["allowed"]
    # Clipped leading Row 0 (特製ハツボシエキス) must remain strictly denied while scrolled down.
    assert not account_guard.authorize(
        scrolled_view, El("button", (0, 0, 0, 0), "特製ハツボシエキス"), (row3.point[0], 0.283), None,
        {"kind": "select_offer"}, "in_produce",
    )["allowed"]
    swipe_up = produce._overflow_list_swipe(scrolled_view, up=True)
    assert swipe_up is not None
    assert account_guard.authorize(
        scrolled_view, scroll_el, swipe_up[0], swipe_up[1], {"kind": "select_offer"}, "in_produce"
    )["allowed"]


def test_wave78c_ticket_retry_strictly_separate_from_free_retry():
    retry_btn = El("button", (0.028, 0.862, 0.256, 0.045), "再挑戦", "secondary")
    rank_ticket = [
        El("text", (0.033, 0.227, 0.159, 0.065), "1st"),
        El("text", (0.294, 0.223, 0.174, 0.033), "高円寺レイ"),
        El("text", (0.293, 0.259, 0.202, 0.030), "401,123Pt"),
        El("button", (0.037, 0.430, 0.633, 0.105), "3rd 藤田ことね 257,681pt", "dim"),
        El("button", (0.670, 0.430, 0.293, 0.105), "ログ", "dim"),
        El("text", (0.024, 0.835, 0.132, 0.029), "あと3回"),
        retry_btn,
        El("button", (0.322, 0.854, 0.356, 0.062), "7", "primary"),
    ]
    assert authorize(rank_ticket, retry_btn, "ticket_retry", lease="in_produce")["allowed"]
    assert not authorize(rank_ticket, retry_btn, "free_retry", lease="in_produce")["allowed"]
    assert not authorize(rank_ticket, retry_btn, "ticket_retry", lease="post_produce")["allowed"]

    confirm_btn = El("button", (0.522, 0.877, 0.352, 0.058), "決定", "primary")
    ticket_modal = [
        El("button", (0.037, 0.442, 0.767, 0.050), "再挑戦確認", "dim"),
        El("text", (0.085, 0.518, 0.798, 0.024), "再挑戦チケットを消費して、試験に再挑戦しますか？"),
        El("text", (0.356, 0.615, 0.243, 0.025), "再挑戦チケット"),
        El("button", (0.082, 0.762, 0.207, 0.029), "所持", "primary"),
        El("text", (0.402, 0.759, 0.096, 0.031), "272"),
        El("text", (0.565, 0.763, 0.043, 0.021), "→"),
        El("text", (0.657, 0.759, 0.096, 0.031), "271"),
        El("button", (0.082, 0.804, 0.298, 0.029), "残り再挑戦回数", "primary"),
        El("text", (0.600, 0.799, 0.094, 0.036), "3/3"),
        El("button", (0.126, 0.875, 0.356, 0.062), "× キャンセル", "secondary"),
        confirm_btn,
    ]
    assert authorize(ticket_modal, confirm_btn, "ticket_retry", lease="in_produce")["allowed"]
    assert not authorize(ticket_modal, confirm_btn, "free_retry", lease="in_produce")["allowed"]
    for bad in ("ジュエル", "無償", "有償", "石", "¥1,200", "1,200円", "0/3", "あと0回", "×2", "2枚"):
        assert not authorize(
            [*ticket_modal, El("text", (0.2, 0.68, 0.3, 0.03), bad)],
            confirm_btn, "ticket_retry", lease="in_produce",
        )["allowed"], bad
    # Inline zero balances, unreadable/malformed 所持, duplicate 所持, and merged arrow mismatches fail closed.
    modal_no_row = [e for e in ticket_modal if e.text not in ("所持", "272", "→", "271")]
    for bad_inline in ("所持0枚", "所持枚数0枚", "所持:0", "所持チケット:0", "0枚", "所持???", "0→0", "272→270"):
        assert not authorize(
            [*modal_no_row, El("text", (0.35, 0.76, 0.30, 0.03), bad_inline)],
            confirm_btn, "ticket_retry", lease="in_produce",
        )["allowed"], bad_inline
    bare_inv = [*modal_no_row, El("button", (0.082, 0.762, 0.207, 0.029), "所持", "primary")]
    assert not authorize(bare_inv, confirm_btn, "ticket_retry", lease="in_produce")["allowed"]
    assert not authorize(
        [*bare_inv, El("text", (0.402, 0.759, 0.120, 0.031), "???")],
        confirm_btn, "ticket_retry", lease="in_produce",
    )["allowed"]
    assert not authorize(
        [*bare_inv, El("text", (0.402, 0.759, 0.300, 0.031), "272→270")],
        confirm_btn, "ticket_retry", lease="in_produce",
    )["allowed"]
    assert not authorize(
        [*bare_inv, El("text", (0.402, 0.759, 0.300, 0.031), "0→0")],
        confirm_btn, "ticket_retry", lease="in_produce",
    )["allowed"]
    assert not authorize(
        [*ticket_modal, El("text", (0.082, 0.710, 0.207, 0.029), "所持")],
        confirm_btn, "ticket_retry", lease="in_produce",
    )["allowed"]
    # Missing ticket cue must fail closed.
    assert not authorize(
        [e for e in ticket_modal if "チケット" not in e.text],
        confirm_btn, "ticket_retry", lease="in_produce",
    )["allowed"]

    # Free retry (`本日あと1回無料`) allowed only by free_retry, denied by ticket_retry.
    rank_free = [El("text", (0.024, 0.835, 0.132, 0.029), "本日あと1回無料") if e.text == "あと3回" else e for e in rank_ticket]
    assert authorize(rank_free, retry_btn, "free_retry", lease="in_produce")["allowed"]
    assert not authorize(rank_free, retry_btn, "ticket_retry", lease="in_produce")["allowed"]


def test_wave78c_memory_detail_and_early_run_edges(monkeypatch):
    # 1. `プロデュース` tab on `ステージ` tab when bottom primary button OCRs as `次`.
    prod_tab = El("button", (0.132, 0.467, 0.367, 0.040), "プロデュース", "secondary")
    stage_tab = [
        El("button", (0.0, 0.312, 1.0, 0.061), "メモリー変換", "secondary"),
        prod_tab,
        El("button", (0.504, 0.467, 0.367, 0.040), "ステージ", "secondary"),
        El("button", (0.717, 0.892, 0.206, 0.030), "メモリーー覧", "secondary"),
        El("text", (0.722, 0.391, 0.233, 0.024), "プロデース履歴"),
        El("button", (0.332, 0.875, 0.337, 0.062), "次", "primary"),
    ]
    assert authorize(stage_tab, prod_tab, "finish_memory", lease="post_produce")["allowed"]

    # 2. Floating primary `次へ` over scrolled background ability card `初期Pポ`.
    next_btn = El("button", (0.335, 0.877, 0.332, 0.058), "次へ", "primary")
    next_overlap = [
        El("button", (0.0, 0.312, 1.0, 0.061), "メモリー変換", "secondary"),
        prod_tab,
        El("button", (0.504, 0.467, 0.367, 0.040), "ステージ", "secondary"),
        El("text", (0.057, 0.521, 0.341, 0.026), "獲得可能スキルカード"),
        El("button", (0.096, 0.844, 0.820, 0.076), "初期Pポ", "secondary"),
        next_btn,
    ]
    assert authorize(next_overlap, next_btn, "finish_memory", lease="post_produce")["allowed"]
    for bad in ("削除", "購入", "再生成", "決定"):
        poisoned = [El("button", (0.096, 0.844, 0.820, 0.076), bad, "secondary") if e.text == "初期Pポ" else e
                    for e in next_overlap]
        assert not authorize(poisoned, next_btn, "finish_memory", lease="post_produce")["allowed"]

    # 3. Early-run `055403` edges: `EGEN`, inner bottle-art `'B'` on `ブーストエキス`, `授業` 2nd tap, `眠気 レッスン中1回`.
    egen = El("button", (0.320, 0.665, 0.361, 0.087), "EGEN", "primary")
    assert authorize([
        El("text", (0.176, 0.482, 0.194, 0.021), "定期公演『初』"),
        El("text", (0.359, 0.381, 0.276, 0.038), "LEGEND"),
        El("icon", (0.033, 0.811, 0.085, 0.073), "編成"),
        egen,
    ], egen, "navigate_setup", lease="setup")["allowed"]

    boost = El("tile", (0.218, 0.641, 0.178, 0.100), "ブーストエキス", tile_class="drink")
    assert authorize([
        El("text", (0.200, 0.477, 0.582, 0.026), "受け取るPドリンクを選んでください。"),
        El("button", (0.232, 0.648, 0.152, 0.085), "B", "secondary"),
        boost,
    ], boost, "select_offer", lease="in_produce")["allowed"]

    assert authorize([
        El("button", (0.733, 0.019, 0.222, 0.092), "審查基準 300", "secondary"),
        El("text", (0.094, 0.028, 0.122, 0.022), "中間まで"),
        El("text", (0.098, 0.057, 0.118, 0.048), "8週"),
        El("text", (0.407, 0.036, 0.194, 0.035), "28/33"),
        El("button", (0.200, 0.626, 0.602, 0.056),
           "選択肢により様々な効果が発生します。 主に体力を消費しパラメータを獲得します。", "secondary"),
        El("text", (0.437, 0.855, 0.076, 0.024), "SELE"),
    ], El("button", (0, 0, 0, 0), "授業"), "confirm_schedule", point=(0.500, 0.831), lease="in_produce")["allowed"]

    monkeypatch.setenv("GK_DATA", "/media/gakumas/data")
    nemuke = El("button", (0.100, 0.657, 0.798, 0.092), "眠気 レッスン中1回", "secondary")
    assert authorize([
        El("button", (0.044, 0.029, 0.222, 0.092), "授業", "secondary"),
        El("button", (0.370, 0.605, 0.259, 0.027), "眠気", "dim"),
        nemuke,
        El("tile", (0.367, 0.439, 0.267, 0.175), ""),
    ], nemuke, "advance_reward", lease="in_produce")["allowed"]
    # Negative: bare `眠気 レッスン中1回` without tile/repeated title must fail closed.
    assert not authorize([nemuke], nemuke, "advance_reward", lease="in_produce")["allowed"]


def test_wave78c_shadow_replay_recomputes_ticket_retry_capability_and_lease(tmp_path):
    (tmp_path / "runs").mkdir()
    folder = tmp_path / "evidence" / "retry_run"
    folder.mkdir(parents=True)
    rec = dict(action="retry_final", payment=dict(currency="retry_allowance", amount=1, display="あと3回"))
    plan = dict(label="再挑戦", point=[0.156, 0.884])
    step = dict(step=1, ts=1, screen="exam_ranking", recommendation=rec, planned_tap=plan)
    (tmp_path / "runs/retry_run.jsonl").write_text(json.dumps(step) + "\n")
    old_check = dict(mode="shadow", allowed=False, deny="capability", reason="control incompatible with capability",
                     capability=dict(kind="free_retry"), lease="post_produce")
    snapshot = dict(guard_audit=[dict(ts=2, label="再挑戦", account_guard=old_check)])
    (tmp_path / "runs/retry_run.json").write_text(json.dumps(snapshot))
    scene = dict(ts=1, elements=[
        dict(kind="text", text="1st", box=[0.033, 0.227, 0.159, 0.065]),
        dict(kind="text", text="401,123Pt", box=[0.293, 0.259, 0.202, 0.030]),
        dict(kind="button", text="3rd 藤田ことね 257,681pt", box=[0.037, 0.430, 0.633, 0.105], state="dim"),
        dict(kind="button", text="ログ", box=[0.670, 0.430, 0.293, 0.105], state="dim"),
        dict(kind="text", text="あと3回", box=[0.024, 0.835, 0.132, 0.029]),
        dict(kind="button", text="再挑戦", box=[0.028, 0.862, 0.256, 0.045], state="secondary"),
        dict(kind="button", text="次へ", box=[0.322, 0.854, 0.356, 0.062], state="primary"),
    ])
    events = [
        dict(event="scene", scene=scene),
        dict(event="decision", step=1, screen="exam_ranking", scene_ts=1, recommendation=rec),
        dict(event="input", seq=1, step=1, sent_at=3, scene_ts=1,
             target=dict(kind="button", text="再挑戦", box=[0.028, 0.862, 0.256, 0.045])),
    ]
    (folder / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    proc = subprocess.run([sys.executable, CLI, tmp_path, "--shadow-run", "retry_run"],
                          capture_output=True, text=True, cwd=tmp_path, check=True)
    result = json.loads(proc.stdout)
    assert (result["recorded"], result["checked"], result["denied"]) == (1, 1, 0)
    assert result["entries"][0]["replay_capability"] == {"kind": "ticket_retry"}
    assert result["entries"][0]["replay_lease"] == "in_produce"
