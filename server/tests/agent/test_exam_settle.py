"""Repeated Produce HUD observations, with saved frames and no live input."""
import asyncio
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import road
from gk.config import CONFIG


def saved(name):
    path = CONFIG.data / "produce/reviews" / f"20261212-reopen-{name}.jpg"
    if not path.is_file():
        pytest.skip("requires archive " + name)
    return cv2.imread(str(path))


@pytest.mark.parametrize("name,ocr,expected", [("w10t7", None, 4), ("w10t4dial", None, 7),
                                                ("w10prep", None, None), ("w10prep", "10", 10),
                                                ("w10t2", None, None)])
def test_exam_uses_detected_glyph_on_single_counter_omission(monkeypatch, name, ocr, expected):
    frame = saved(name)

    async def regions(r, f, rois):
        out = {k: [] for k in rois}
        if "turn" in rois and ocr is not None:
            out["turn"] = [{"text": ocr, "box": rois["turn"][:4]}]
        return out
    monkeypatch.setattr(road, "ocr_regions", regions)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame), road_produce=True)
    assert asyncio.run(road.read_hud(run, []))["turns_left"] == expected


def _seen(**kw):
    return dict(dict(turns_left=6, type="da", mult=1209, hp=22, genki=0, score=2169, skip=True,
                     hand=[("無自覚チャーム+", 108), ("眠気", 270), ("思考の基本", 432)],
                     exact_slots=True, select=False, rivals=[6593, 4453, 2181, 1788, 1144]), **kw)


@pytest.mark.parametrize("change", [
    {}, {"hp": 21}, {"genki": None}, {"score": 2170}, {"turns_left": 5}, {"rivals": []},
    {"mult": None}, {"type": "vi"}, {"exact_slots": False}, {"hand_partial": True},
    {"hand": [("無自覚チャーム", 108), ("眠気", 270), ("思考の基本", 432)]},
    {"hand": [("無自覚チャーム+", 108), ("眠気", 300), ("思考の基本", 432)]},
])
def test_first_post_status_read_must_fully_corroborate_the_prior(monkeypatch, change):
    previous = _seen()
    calls = []

    async def fresh(*_):
        observed = _seen(**change)
        calls.append(observed)
        return observed

    monkeypatch.setattr(road, "read_hud", fresh)
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    after = asyncio.run(road.wait_ready(SimpleNamespace(road_produce=True), [], prior=previous))
    assert len(calls) == (1 if not change else 2)
    assert after["hand"] is calls[-1]["hand"]


def test_same_name_copies_do_not_hide_movement_or_prevent_flicker_recovery(monkeypatch):
    from gk.agent.exam_observation import compatible_slots

    copies = (("眠気", 4), ("眠気", 16), ("演出計画", 29))
    assert compatible_slots(copies, copies)
    assert compatible_slots(copies, copies[1:])
    assert not compatible_slots(copies, (("眠気", 16), ("眠気", 16)))
    assert not compatible_slots(copies, (("眠気", 9), ("眠気", 16)))
    hand = [(n, x*12) for n, x in copies]
    stream = iter([_seen(hand=hand, hp=hp) for hp in (22, None, 22, None)])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(stream)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    got = asyncio.run(road._wait_ready(SimpleNamespace(), []))
    assert got["hand"] == hand and got["hp"] == 22 and not got["hand_partial"]


def test_exact_isolated_roi_can_skip_only_the_extra_full_scene(monkeypatch):
    from gk.agent import battle_targets, shop_resume

    frame = saved("w10t2")
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10t2.json"
    view = shop_resume.scene(path)
    rois = battle_targets.exam_regions(frame)[0]
    names = ["眠気", "ステージングの基本", "スリリング+"]
    def label(n):
        item = next(e for e in view.elements if e.text == n and e.kind != "tile")
        return {"text": n, "box": tuple(v * frame.shape[1-i%2] for i, v in enumerate(item.box))}
    hand = [label(n) for n in names]
    full = []

    async def regions(r, f, boxes):
        got = {k: [] for k in boxes}
        if "hand" in boxes:
            got["hand"] = hand
            got["skip"] = [{"text": "SKIP", "box": rois["skip"]}]
        return got

    def reader(f):
        full.append(1)
        return {"elements": []}

    monkeypatch.setattr(road, "ocr_regions", regions)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame), road_produce=True,
                          service=SimpleNamespace(reader=reader))
    hud = asyncio.run(road.read_hud(run, names))
    assert hud["exact_slots"] and hud["slot_source"] == "labels" and not full
    expected = road.visible_exam_slots(view, frame, hud["hand"])
    assert [n for n, _ in hud["hand"]] == [n for n, _ in expected] == names
    assert [x for _, x in hud["hand"]] == pytest.approx([x for _, x in expected])
    hand[1]["text"] += hand.pop()["text"]  # two merged labels require the full read
    hud = asyncio.run(road.read_hud(run, names))
    assert len(full) == 1 and not hud["exact_slots"]


def test_crowded_hand_recovers_five_slots_but_cannot_claim_exact_labels(monkeypatch):
    from gk.agent import battle_targets
    import json

    frame = saved("w10t7")
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10t7.json"
    payload = json.loads(path.read_text())["payload"]
    layout = battle_targets.exam_regions(frame)[0]
    names = ["ステップの基本", "ステップの基本+", "思考の基本", "ステージングの基本", "大胆不敵+", "無自覚チャーム+"]
    bands = road.card_bands(frame, layout["hand"][1], sum(layout["hand"][1::2]))
    assert len(bands) == 5

    async def regions(r, f, boxes):
        got = {k: [] for k in boxes}
        if "hand" in boxes:
            got["hand"] = [{"text": "ステップの思考のスージング大胆不無自覚チーム+", "box": layout["hand"]}]
            got["skip"] = [{"text": "SKIP", "box": layout["skip"]}]
        return got

    monkeypatch.setattr(road, "ocr_regions", regions)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame), road_produce=True,
                          service=SimpleNamespace(reader=lambda f: payload))
    got = asyncio.run(road.read_hud(run, sorted(names)))
    assert got["turns_left"] == 4
    assert got["hand"] == list(zip([names[0], *names[2:]], bands))
    assert not got["exact_slots"]
