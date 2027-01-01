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
