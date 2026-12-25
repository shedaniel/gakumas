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
