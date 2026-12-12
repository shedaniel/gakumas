"""An SP picture can be clearer than the floating OCR text above a lesson."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import lesson_hud, produce
from gk.agent.scene import El, View


def _run(frame, v):
    return SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame),
                           service=SimpleNamespace(reader=lambda f: v))


@pytest.mark.parametrize("sp", [None, "Vo", "Da", "Vi"])
def test_medallion_stays_on_own_tile(sp):
    f = np.zeros((960, 540, 3), np.uint8)
    labels = []
    for x, stat in zip((90, 214, 338), ("Vo", "Da", "Vi")):
        cv2.rectangle(f, (x-5, 655), (x+109, 780), (255, 255, 255), -1)
        cv2.rectangle(f, (x+1, 661), (x+102, 750), (140, 120, 0), -1)
        labels.append(El("text", (x/540, 754/960, 104/540, .025), f"{stat}.レッスン"))
        if sp == stat:
            cx, cy = x-1, 657
            cv2.circle(f, (cx, cy), 19, (255, 255, 255), -1)
            cv2.circle(f, (cx, cy), 15, (255, 95, 29), -1)
            cv2.ellipse(f, (cx, cy), (15, 15), 0, 0, 180, (0, 80, 255), -1)
            cv2.rectangle(f, (cx-8, cy-2), (cx+8, cy+2), (255, 255, 255), -1)
            cv2.line(f, (cx, cy+10), (cx+12, cy+10), (255, 255, 255), 1)
    view = View(labels + [El("text", (.3, .58, .4, .03), "行動を選択してください")], 1)
    for frame in (f, cv2.resize(f, None, fx=1.5, fy=1.5)):
        result = asyncio.run(produce._schedule_sp_view(_run(frame, view), view))
        ws = produce.parse_week_status(result)
        assert {o.stat for o in ws.options if o.sp} == ({sp.lower()} if sp else set())
        assert all(o.el in labels for o in ws.options)
        assert all(o.stamina_cost == (8 if o.sp else 7) for o in ws.options)
    assert not lesson_hud.schedule_sp_badges(f, labels + labels)


def test_w7_visual_sp_and_mixed_icon_text_growth_with_actual_controller():
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w7start"
    if not all(path.with_suffix(ext).is_file() for ext in (".jpg", ".json")):
        pytest.skip("requires W7 captured schedule image and OCR")
    view = produce._as_view(json.loads(path.with_suffix(".json").read_text())["payload"])
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    st = produce.ProduceState(run_id="w7", idol="葛城リーリヤ【Agitato】",
                              setup_challenge_equipped=["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"])
    assert not any(o.sp for o in produce.parse_week_status(view).options)
    result = asyncio.run(produce._scout_live_scene(_run(frame, view), view, st, 16, produce.ProduceGuard()))
    ws = result["parsed"]
    assert ws["growth_reading"]["growth_pct"] == {"vo": 18, "da": 21.4, "vi": 18}
    assert {o["stat"]: (o["sp"], o["stamina_cost"]) for o in ws["options"]} == {
        "vo": (True, 8), "da": (False, 7), "vi": (False, 7)}
    assert all(o["label"] in {e.text for e in view.elements} for o in ws["options"])
    assert {o["stat"]: o["sp"] for o in result["recommendation"]["ranked"]} == {
        "vo": True, "da": False, "vi": False}
