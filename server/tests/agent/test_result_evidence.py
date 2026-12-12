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
