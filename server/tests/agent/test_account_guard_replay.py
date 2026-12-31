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
