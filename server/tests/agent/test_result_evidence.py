"""Missing result controls require visual confirmation independent of screen classification."""
from types import SimpleNamespace
import asyncio

import cv2
import numpy as np
import pytest

from gk.agent import produce
from gk.agent.scene import El, View


def photo():
    return View([El("text", (.2, .33, .60, .03), "メモリーにするフォトを選んでください"),
                 El("button", (.55, .78, .22, .04), "アルバム保存", "secondary"),
                 El("text", (.24, .39, .18, .03), "自動撮影")], 1)


@pytest.mark.parametrize("title,second,allowed", [("次へ", False, True), ("再生成", False, False),
                                                   ("次へ", True, False), ("", False, False)])
def test_unreadable_or_ambiguous_photo_next_is_never_a_tap(monkeypatch, title, second, allowed):
    v = photo()
    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.rectangle(frame, (160, 630), (353, 684), (0, 147, 255), -1)
    if second:
        cv2.rectangle(frame, (175, 857), (368, 911), (0, 147, 255), -1)
    run = SimpleNamespace(service=SimpleNamespace(reader=True), frame=lambda: asyncio.sleep(0, result=frame))

    async def recognize(r, f, regions):
        x, y, w, h = regions["next"][:4]
        assert 160 <= x < x+w <= 354 and 630 <= y < y+h <= 685
        return {"next": [{"text": title}]}

    monkeypatch.setattr(produce.road, "ocr_regions", recognize)
    st = produce.ProduceState(run_id="photo", post_produce=True)
    rep = asyncio.run(produce._scout_live_scene(run, v, st, 1, produce.ProduceGuard()))
    assert rep["screen"] == "result"
    assert bool(rep["planned_tap"]) is allowed
    if allowed:
        assert rep["planned_tap"]["point"] == pytest.approx([257/540, 657.5/960])
        assert produce._anchored_tap(v, rep["planned_tap"])


def test_overwrite_remains_blocked_even_with_visible_next():
    v = photo()
    v.elements.extend([El("text", (.1, .5, .8, .04), "メモリーを上書きしますか？"),
                       El("button", (.2, .85, .4, .06), "次へ", "primary")])
    st = produce.ProduceState(run_id="test", post_produce=True)
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 1, produce.ProduceGuard()))
    assert not rep["planned_tap"]
    assert rep["recommendation"]["action"] == "stop_memory_overwrite"


def test_pass_criteria_require_actual_threshold_and_no_competing_input():
    v = View([El("text", (.3, .35, .4, .03), "合格条件")], 1)
    report = {"recommendation": {"cues": ["合格条件"]}, "parsed": {}}
    assert not produce._reward_line(v, report)
    v.elements.append(El("text", (.35, .45, .3, .04), "3位以内"))
    assert produce._reward_line(v, report) == v.elements[0]
    v.elements.append(El("button", (.4, .6, .32, .08), "再挑戦", "primary"))
    assert not produce._reward_line(v, report)


def test_pass_criteria_above_rank_anchor_dismiss_when_tap_next_dropped():
    """Run #13 W10: pre-exam criteria overlay (`合格条件` + `3位以上` + `審查基準`, OCR drops `タップして次へ`)."""
    v = View(
        [
            El("button", (0.0667, 0.6875, 0.1315, 0.1042), "日", "dim"),
            El("text", (0.1981, 0.549, 0.1241, 0.024), "審查基準"),
            El("text", (0.5333, 0.5458, 0.1296, 0.0312), "合格条件"),
            El("text", (0.5333, 0.5885, 0.163, 0.0354), "3位以上"),
            El("text", (0.1574, 0.7219, 0.113, 0.0302), "802"),
            El("text", (0.4111, 0.7146, 0.2315, 0.0458), "1437%"),
            El("text", (0.7333, 0.725, 0.1593, 0.0219), "すばらしい!"),
            El("text", (0.413, 0.776, 0.2222, 0.0458), "1061%"),
            El("text", (0.4056, 0.8365, 0.1963, 0.0521), "897%"),
            El("text", (0.1556, 0.8438, 0.1148, 0.0354), "479"),
        ],
        1,
    )
    st = produce.ProduceState(run_id="run13-w10-criteria", week=10)
    guard = produce.ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 1, guard))
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert "合格条件" in rep["recommendation"]["cues"]
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "合格条件"
    assert tap["point"] == pytest.approx([0.5333 + 0.1296 / 2, 0.5458 + 0.0312 / 2])
    assert produce._anchored_tap(v, tap)
    audit = guard.check_tap(v, tap["label"], tap["reason"])
    assert audit["decision"] == "allow"


def test_popup_reward_without_pass_criteria_or_tap_next_stays_fail_closed():
    """A `popup_reward` without `合格条件` cue and without `タップして次へ` / dismiss anchor stays None."""
    v = View(
        [
            El("text", (0.20, 0.40, 0.60, 0.04), "審査基準"),
            El("text", (0.53, 0.59, 0.16, 0.035), "3位以上"),
        ],
        1,
    )
    report = {"recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"]}, "parsed": {}}
    assert produce._reward_line(v, report) is None

    # Close/shop controls on a `合格条件` overlay also stay fail-closed.
    v_close = View(
        [
            El("text", (0.5333, 0.5458, 0.1296, 0.0312), "合格条件"),
            El("text", (0.5333, 0.5885, 0.163, 0.0354), "3位以上"),
            El("button", (0.40, 0.85, 0.20, 0.06), "閉じる", "secondary"),
        ],
        1,
    )
    assert produce._reward_line(v_close, {"recommendation": {"cues": ["合格条件"]}, "parsed": {}}) is None


def _w10_midterm_briefing_payload(ts: float) -> dict:
    """Exact OCR payload from Speedrun Idol #7 W10 Midterm Exam pre-exam briefing (OCR drops `タップして次へ`)."""
    return {
        "ms": 378,
        "size": [540, 960],
        "misses": 16,
        "ts": ts,
        "elements": [
            {"kind": "text", "box": [0.2296, 0.549, 0.0852, 0.025], "text": "查基准", "score": 0.837},
            {"kind": "text", "box": [0.5407, 0.549, 0.1204, 0.026], "text": "合格条件", "score": 0.999},
            {"kind": "text", "box": [0.5278, 0.5917, 0.163, 0.0292], "text": "3位以上", "score": 0.998},
            {"kind": "text", "box": [0.063, 0.6146, 0.0685, 0.0187], "text": "300", "score": 0.997},
            {"kind": "text", "box": [0.1556, 0.7208, 0.1167, 0.0344], "text": "439", "score": 1.0},
            {"kind": "text", "box": [0.4074, 0.7167, 0.237, 0.0427], "text": "1187%", "score": 0.983},
            {"kind": "text", "box": [0.7333, 0.725, 0.1667, 0.0219], "text": "がんばろう！", "score": 0.955},
            {"kind": "text", "box": [0.15, 0.7802, 0.1241, 0.0396], "text": "556", "score": 0.999},
            {"kind": "text", "box": [0.4111, 0.7781, 0.1815, 0.0427], "text": "998%", "score": 0.986},
            {"kind": "text", "box": [0.7352, 0.7865, 0.1648, 0.0219], "text": "すばらしい！", "score": 0.946},
            {"kind": "text", "box": [0.1519, 0.8448, 0.1167, 0.0354], "text": "867", "score": 0.999},
            {"kind": "text", "box": [0.4185, 0.8438, 0.2093, 0.0365], "text": "1517%", "score": 0.959},
            {"kind": "text", "box": [0.7333, 0.85, 0.1667, 0.0208], "text": "すばらしい！", "score": 0.95},
        ],
    }


def test_wave73q_exam_briefing_retry_saved_frame_replay_and_cooldown(tmp_path):
    """Wave 73Q: tmp_path-isolated replay of W10 Midterm pre-exam briefing after early tap."""
    import json
    from gk.agent import campaign_state

    prior_ts = 1798673924.7293591
    paused_ts = 1798673967.4485383
    run_id = "20261230-233029-test-exam-briefing"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    rows = [
        {
            "ts": prior_ts - 1.1,
            "step": 123,
            "screen": "week_schedule",
            "week": 10,
            "stamina": 31,
            "max_stamina": 31,
            "p_points": 85,
            "stats": {"vo": 439, "da": 556, "vi": 856},
            "dry_run": False,
            "recommendation": {"kind": "exam", "label": "中間試験", "reason": "mandatory exam (中間試験)"},
            "planned_tap": {"label": "中間試験", "point": [0.60655, 0.4714], "reason": "enter exam"},
        },
        {
            "ts": prior_ts,
            "step": 124,
            "screen": "popup_reward",
            "week": 10,
            "stamina": 31,
            "max_stamina": 31,
            "p_points": 85,
            "stats": {"vo": 439, "da": 556, "vi": 856},
            "dry_run": False,
            "recommendation": {"action": "dismiss_popup", "cues": ["合格条件"]},
            "planned_tap": {
                "label": "合格条件",
                "point": [0.60275, 0.56195],
                "reason": "dismiss reward popup (合格条件)",
            },
        },
        {
            "ts": prior_ts + 3.2,
            "step": 125,
            "screen": "popup_reward",
            "week": 10,
            "dry_run": False,
            "recommendation": {"action": "wait_reward_transition"},
            "planned_tap": None,
        },
    ]
    summary = {
        "run_id": run_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "",
        "plan": "ロジック",
        "known_plan": "ロジック",
        "dry_run": False,
        "status": "stopped",
        "started_at": prior_ts - 100.0,
        "updated_at": prior_ts + 3.2,
        "week": 10,
        "total_weeks": 18,
        "midterm_week": 10,
        "stamina": 31,
        "max_stamina": 31,
        "p_points": 85,
        "stats": {"vo": 439, "da": 556, "vi": 856},
        "deck": ["笑顔の基本", "盛り上げの基本"],
        "drinks": [],
        "items": [],
        "campaign_origin": run_id,
        "history": rows,
    }
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(summary, ensure_ascii=False),
        encoding="utf-8",
    )
    (runs_dir / f"{run_id}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )

    st = produce.ProduceState(run_id="resume-wave73q", scenario="初", difficulty="legend", plan="ロジック")
    assert campaign_state.restore(tmp_path, st, expected_id=run_id) == run_id
    guard = produce.ProduceGuard()

    # Within cooldown (< 2.5s) or stale timestamp -> stays fail-closed (wait_reward_transition).
    for dt in (-1.0, 0.0, 1.0, 2.4):
        v_early = View.parse(_w10_midterm_briefing_payload(prior_ts + dt))
        rep_early = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_early, st, 0, guard))
        assert rep_early["screen"] == "popup_reward"
        assert rep_early["recommendation"] == {"action": "wait_reward_transition"}
        assert rep_early["planned_tap"] is None

    # At cooldown boundary (2.5s) and paused live frame (42.7s) -> retries dismiss_popup cleanly.
    for ts in (prior_ts + produce._EXAM_BRIEFING_RETRY_COOLDOWN_S, paused_ts):
        v_settled = View.parse(_w10_midterm_briefing_payload(ts))
        rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_settled, st, 0, guard))
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {"action": "dismiss_popup", "cues": ["合格条件"]}
        tap = rep["planned_tap"]
        assert tap is not None
        assert tap["label"] == "合格条件"
        assert produce._anchored_tap(v_settled, tap)
        assert guard.check_tap(v_settled, tap["label"], tap["reason"])["decision"] == "allow"


def test_wave73q_exam_briefing_retry_fail_closed_negatives():
    """Wave 73Q negative fail-closed tests: missing ts, normal receipts, and blocked/competing controls."""
    guard = produce.ProduceGuard()

    # 1. Missing prior timestamp stays fail-closed even on a valid pre-exam briefing.
    st_no_ts = produce.ProduceState(run_id="wave73q-no-ts", week=10)
    st_no_ts.history.append({
        "week": 10,
        "screen": "popup_reward",
        "dry_run": False,
        "recommendation": {"action": "dismiss_popup", "cues": ["合格条件"]},
        "planned_tap": {"label": "合格条件", "point": [0.60, 0.56], "reason": "dismiss reward popup (合格条件)"},
    })
    v_briefing = View.parse(_w10_midterm_briefing_payload(1000.0))
    rep_no_ts = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_briefing, st_no_ts, 0, guard))
    assert rep_no_ts["recommendation"] == {"action": "wait_reward_transition"}
    assert rep_no_ts["planned_tap"] is None

    # 2. Normal reward receipts must STILL stay suppressed even 60s later.
    st_receipt = produce.ProduceState(run_id="wave73q-stat-receipt", week=10)
    v_stat_1 = View(
        [
            El("text", (0.20, 0.42, 0.60, 0.04), "ボーカルが10上昇した"),
            El("text", (0.35, 0.90, 0.30, 0.03), "タップして次へ"),
        ],
        100.0,
    )
    rep_stat_1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_stat_1, st_receipt, 0, guard))
    assert rep_stat_1["screen"] == "popup_reward"
    assert rep_stat_1["planned_tap"] is not None
    st_receipt.history.append({
        "ts": 100.0,
        "week": 10,
        "screen": rep_stat_1["screen"],
        "dry_run": False,
        "recommendation": rep_stat_1["recommendation"],
        "planned_tap": rep_stat_1["planned_tap"],
    })
    v_stat_2 = View(v_stat_1.elements, 160.0)
    rep_stat_2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_stat_2, st_receipt, 0, guard))
    assert rep_stat_2["screen"] == "popup_reward"
    assert rep_stat_2["recommendation"] == {"action": "wait_reward_transition"}
    assert rep_stat_2["planned_tap"] is None

    # 3. Pre-exam briefing with a competing button or modal dialog is rejected by _exam_pass_criteria_anchor.
    v_competing = View.parse(_w10_midterm_briefing_payload(1000.0))
    v_competing.elements.append(El("button", (0.40, 0.85, 0.20, 0.06), "閉じる", "secondary"))
    assert produce._exam_pass_criteria_anchor(v_competing, ["合格条件"]) is None

    v_dialog = View([*v_briefing.elements, El("dialog", (0.1, 0.2, 0.8, 0.5), "確認")], 1000.0)
    assert produce._exam_pass_criteria_anchor(v_dialog, ["合格条件"]) is None
