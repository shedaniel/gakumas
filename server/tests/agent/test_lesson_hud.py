"""Lesson observations used for decisions, including the W4 SP resume of 12 December."""
import asyncio
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import road
from gk.agent.actions import Failed
from gk.agent.lesson_hud import lesson_boxes
from gk.config import CONFIG


def test_lesson_counter_rejects_invalid_jumps():
    assert road.lesson_position(5, 8) == 4
    assert road.lesson_position(5, 8, 6) == 4
    for left in (0, None, 1, 7, 9):
        with pytest.raises(Failed):
            road.lesson_position(left, 8, 6)


def test_lesson_regions_follow_translated_dial_and_heart():
    frame = np.zeros((960, 540, 3), np.uint8)
    assert not lesson_boxes(frame)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    assert not lesson_boxes(frame)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    boxes = lesson_boxes(frame)
    assert boxes
    moved = lesson_boxes(np.roll(frame, (16, -7), axis=(0, 1)))
    for k in ("turn", "hp", "meter", "before", "skip"):
        assert moved[k][:2] == (boxes[k][0] - 7, boxes[k][1] + 16)


@pytest.mark.parametrize("selected,before,large,goal,score", [
    (True, "164", "134", "", 86),
    (True, "", "134", "", None),
    (True, "114", "134", "", None),
    (False, "", "164", "PERFECTまで", 86),
    (False, "", "57", "CLEARまで", 28),
    (False, "", "257", "PERFECTまで", None),
    (False, "", "164", "", None),
])
def test_lesson_preview_never_becomes_current_score(monkeypatch, selected, before, large, goal, score):
    frame = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(road, "lesson_boxes", lambda f: {"meter": (219, 89, 101, 41)})

    async def ocr(r, f, regions):
        labels = dict(turn="5", hp="21", genki="0", before=before, meter=large,
                      skip="SKIP", hand="SELECT" if selected else "眠気", goal=goal, cleared="CLEAR")
        return {k: [{"text": v, "box": (0, 0, 40, 19)}] for k, v in labels.items()}

    monkeypatch.setattr(road, "ocr_regions", ocr)
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame),
                        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250})
    hud = asyncio.run(road.read_hud(r, ["眠気"]))
    assert (hud["turns_left"], hud["score"]) == (5, score)
    if selected:
        assert hud["preview_hp"] == 21 and hud["hp"] is None and hud["genki"] is None
    else:
        assert (hud["hp"], hud["genki"]) == (21, 0)
    assert hud["rivals"] == [] and hud["select"] == selected


def test_wrong_lesson_trace_rejected_before_replay(tmp_path):
    path = tmp_path / "old.jsonl"
    spec = {"clear_score": 85, "perfect_score": 250}
    conf = dict(spec, is_lesson=True, turns=["vi"] * 8)
    road.traces.snapshot_path(path).write_text(json.dumps(conf))
    path.write_text('{"hud":{},"turn":8,"turns_left":1}\n{"hud":{},"turn":11,"turns_left":1}\n')
    assert not road.lesson_trace_fits(path, 4, 8, spec)
    path.write_text('{"hud":{},"turn":3,"turns_left":6}\n')
    assert road.lesson_trace_fits(path, 4, 8, spec)
    assert not road.lesson_trace_fits(path, 4, 8, dict(spec, perfect_score=210))
    path.write_text('{"hud":{},"turn":3,"turns_left":6}\n{"kind":"final"}\n')
    assert not road.lesson_trace_fits(path, 4, 8, spec)


def test_recheck_after_deselect_blocks_contradiction(monkeypatch):
    hud = dict(lesson_dial=True, skip=True, hand=[("眠気", 100)], turns_left=5, hp=21, score=86)
    reads = iter([dict(hud, select=True, deselect=(127, 229)), dict(hud, select=False, score=116)])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    taps = []
    run = SimpleNamespace(road_lesson=dict(turns=8), poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)))
    with pytest.raises(Failed, match="disagrees"):
        asyncio.run(road._wait_ready(run, [], 30))
    assert taps == [(127, 229)]

def test_preview_hp_cannot_override_two_fresh_unselected_reads(monkeypatch):
    hud = dict(lesson_dial=True, skip=True, hand=[("眠気", 100)], turns_left=5, hp=23, score=86, select=False)
    reads = iter([dict(hud, select=True, deselect=(127, 229), hp=None, preview_hp=21),
                  dict(hud, hp=21), hud, hud])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    taps = []
    run = SimpleNamespace(road_lesson=dict(turns=8), poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)))
    assert asyncio.run(road._wait_ready(run, [], 30))["hp"] == 23
    assert list(reads) == []
    assert taps == [(127, 229)]


def test_counter_template_recovers_omitted_four_and_rejects_conflict():
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import lesson_turn

    frame = np.zeros((60, 70, 3), np.uint8)
    regions = {"turn": (5, 8, 47, 37)}
    assert lesson_turn(frame, regions, None) is None
    frame[16:32, 25:37] = cv2.cvtColor(((DIGITS["4"] > 128) * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    assert lesson_turn(frame, regions, None) == 4
    assert lesson_turn(frame, regions, 4) == 4
    assert lesson_turn(frame, regions, 1) is None


def test_counter_template_accepts_high_margin_sub_80_and_rejects_low_margin(monkeypatch):
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import lesson_turn

    frame = np.zeros((60, 70, 3), np.uint8)
    regions = {"turn": (5, 8, 47, 37)}
    frame[16:32, 25:37] = cv2.cvtColor(((DIGITS["6"] > 128) * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)

    # High-margin 0.795 ('6') vs 0.456 ('3') recovers digit 6 while preserving OCR conflict checks.
    scores = {"6": 0.7953, "3": 0.4555, "5": 0.4480}
    real_match = cv2.matchTemplate
    calls = {"index": 0}
    order = list(DIGITS.keys())

    def patched_match(glyph, ref, method):
        res = real_match(glyph, ref, method)
        idx = calls["index"] % len(order)
        calls["index"] += 1
        key = order[idx]
        return np.array([[scores.get(key, 0.2)]], dtype=np.float32)

    monkeypatch.setattr(cv2, "matchTemplate", patched_match)
    assert lesson_turn(frame, regions, None) == 6
    assert lesson_turn(frame, regions, 6) == 6
    assert lesson_turn(frame, regions, 5) is None

    # Low-margin 0.78 ('6') vs 0.60 ('3') (margin 0.18 < 0.25) must not override OCR.
    scores.update({"6": 0.78, "3": 0.60})
    assert lesson_turn(frame, regions, None) is None
    assert lesson_turn(frame, regions, 3) == 3


def test_lesson_meter_ignores_dial_arc_punctuation_on_live_w4_frame(monkeypatch):
    """Wave 14C W4 Vi.SP Turn 1 regression: 4x5px dial-arc '-' element beside '85' must still read score=0."""
    evidence_path = (
        CONFIG.data
        / "produce/evidence/20261217-133013-初-legend-葛城リーリヤ_Agitato_/hud-035.png"
    )
    fallback_path = CONFIG.data / "logs/road-wait.png"
    frame_path = next((p for p in (evidence_path, fallback_path) if p.is_file()), None)
    if frame_path is not None:
        frame = cv2.imread(str(frame_path))
    else:
        frame = np.zeros((960, 540, 3), np.uint8)
        cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
        cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
        cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
        monkeypatch.setattr(road, "card_bands", lambda *a: [107.0, 269.5, 432.0])

    regions = lesson_boxes(frame)
    assert regions and "meter" in regions

    async def fake_ocr_regions(r, f, regs):
        return {
            "turn": [{"text": "8", "box": regs["turn"][:4]}],
            "hp": [{"text": "26", "box": regs["hp"][:4]}],
            "genki": [{"text": "0", "box": regs["genki"][:4]}],
            "meter": [
                {"text": "-", "box": (219.0, 125.33266666666667, 4.01, 4.667)},
                {"text": "85", "box": (240.326, 89.0, 58.338, 40.995)},
            ],
            "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
            "hand": [
                {"text": "スタンドプレー", "box": (45.0, 825.0, 124.0, 22.0)},
                {"text": "勢い任せ+", "box": (219.0, 825.0, 101.0, 22.0)},
                {"text": "存在感+", "box": (385.0, 825.0, 94.0, 22.0)},
            ],
        }

    def fail_reader(*args, **kwargs):
        raise AssertionError("unexpected full-frame or remote OCR call")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, ["スタンドプレー", "勢い任せ+", "存在感+"]))
    assert hud["score"] == 0
    assert hud["turns_left"] == 8
    assert hud["hp"] == 26
    assert hud["genki"] == 0
    assert [name for name, _ in hud["hand"]] == ["スタンドプレー", "勢い任せ+", "存在感+"]


@pytest.mark.parametrize("meter_els,expected_left", [
    ([{"text": "-"}, {"text": "85"}], 85),
    ([{"text": "- 85"}], 85),
    ([{"text": "85"}, {"text": "-"}], 85),
    ([{"text": "-"}, {"text": "85"}, {"text": "."}], 85),
    ([{"text": "."}, {"text": "85"}, {"text": "・"}], 85),
    ([{"text": "-85"}], 85),
    ([{"text": "85-"}], 85),
    ([{"text": ".85."}], 85),
    ([{"text": "'"}, {"text": "85"}, {"text": "'"}], 85),
    ([{"text": "・85・"}], 85),
    ([{"text": "・"}, {"text": "85"}], 85),
    ([{"text": "|85|"}], 85),
    ([{"text": "─85─"}], 85),
    ([{"text": "─"}, {"text": "85"}], 85),
    ([{"text": "0"}], 0),
    ([{"text": "-12 34"}], None),
    ([{"text": "-1 2"}], None),
    ([{"text": "-12"}, {"text": "34"}], None),
    ([{"text": "1"}, {"text": "2"}], None),
    ([{"text": "1"}, {"text": "-"}, {"text": "2"}], None),
    ([{"text": "CLEAR"}], None),
    ([{"text": "85%"}], None),
    ([{"text": "85"}, {"text": "%"}], None),
    ([{"text": "Lv5"}], None),
    ([{"text": "12-34"}], None),
    ([{"text": "12"}, {"text": "-"}, {"text": "34"}], None),
    ([{"text": "8.5"}], None),
    ([{"text": "---"}], None),
    ([{"text": "一85"}], None),
    ([{"text": "ー85"}], None),
    ([{"text": "+85"}], None),
    ([{"text": "1234"}], None),
    ([], None),
])
def test_lesson_scalar_dial_arc_noise_positive_and_negative(monkeypatch, meter_els, expected_left):
    assert road._lesson_scalar(meter_els) == expected_left

    frame = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(road, "lesson_boxes", lambda f: {"meter": (219, 89, 101, 41)})

    async def ocr(r, f, regions):
        return {
            "turn": [{"text": "8", "box": (0, 0, 40, 19)}],
            "hp": [{"text": "26", "box": (0, 0, 40, 19)}],
            "genki": [{"text": "0", "box": (0, 0, 40, 19)}],
            "before": [],
            "meter": [dict(el, box=el.get("box", (0, 0, 40, 19))) for el in meter_els],
            "skip": [{"text": "SKIP", "box": (0, 0, 40, 19)}],
            "hand": [{"text": "眠気", "box": (0, 0, 40, 19)}],
            "goal": [{"text": "CLEARまで", "box": (0, 0, 40, 19)}],
            "cleared": [],
        }

    monkeypatch.setattr(road, "ocr_regions", ocr)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
    )
    hud = asyncio.run(road.read_hud(r, ["眠気"]))
    expected_score = None if expected_left is None else 85 - expected_left
    assert hud["score"] == expected_score
    assert hud["turns_left"] == 8
    assert hud["hp"] == 26


def test_lesson_scalar_noise_across_turn_hp_and_selected_before(monkeypatch):
    frame = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(road, "lesson_boxes", lambda f: {"meter": (219, 89, 101, 41)})

    async def ocr(r, f, regions):
        return {
            "turn": [{"text": "."}, {"text": "5"}],
            "hp": [{"text": "|21"}],
            "genki": [{"text": "0"}],
            "before": [{"text": "・"}, {"text": "164"}],
            "meter": [{"text": "-"}, {"text": "134"}],
            "skip": [{"text": "SKIP"}],
            "hand": [{"text": "SELECT", "box": (0, 0, 40, 19)}],
            "goal": [{"text": ""}],
            "cleared": [{"text": "CLEAR"}],
        }

    monkeypatch.setattr(road, "ocr_regions", ocr)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
    )
    hud = asyncio.run(road.read_hud(r, ["眠気"]))
    assert hud["select"] is True
    assert hud["turns_left"] == 5
    assert hud["before_left"] == 164
    assert hud["preview_left"] == 134
    assert hud["score"] == 86
    assert hud["preview_hp"] == 21
    assert hud["hp"] is None


def _synthetic_lesson_frame(meter_digits: str = "4") -> np.ndarray:
    from gk.agent.cards import DIGITS

    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regs = lesson_boxes(frame)
    mx, my, mw, mh = regs["meter"][:4]
    # Stamp non-uniform HP pixels and dark template digits inside the white dial meter.
    hx, hy, hw, hh = regs["hp"][:4]
    frame[hy + 2:hy + hh - 2, hx + 2:hx + hw - 2] = (240, 240, 240)
    gw, gh = 22, 30
    total_w = len(meter_digits) * gw + max(0, len(meter_digits) - 1) * 4
    sx = mx + (mw - total_w) // 2
    sy = my + (mh - gh) // 2
    for idx, ch in enumerate(meter_digits):
        glyph = cv2.resize(((DIGITS[ch] > 128) * 255).astype(np.uint8), (gw, gh), interpolation=cv2.INTER_NEAREST)
        gx = sx + idx * (gw + 4)
        frame[sy:sy + gh, gx:gx + gw][glyph > 0] = (35, 35, 35)
    return frame


def test_lesson_meter_recovers_digit_when_ocr_sees_only_dial_noise_without_reader(monkeypatch):
    """`lesson_meter` resolves `'4'` (`score == 81`) on `hud-112.png` and `'6'` (`score == 244`) on `hud-024.png`
    when `ocr_regions` returns only `meter: [{"text": "-"}]`, never calling `reader`."""
    from gk.agent.lesson_hud import lesson_meter

    cases = [
        (
            CONFIG.data / "produce/evidence/20261217-135637-初-legend-葛城リーリヤ_Agitato_/hud-112.png",
            "CLEARまで",
            ["タイミングの基本", "叶えたい夢", "シュプレヒコール+"],
            81,
            "4",
        ),
        (
            CONFIG.data / "produce/evidence/20261216-104944-初-legend-葛城リーリヤ_Agitato_/hud-024.png",
            "PERFECTまで",
            ["ステージングの基本", "存在感+", "魅惑のパフォーマンス"],
            244,
            "6",
        ),
    ]
    for path, goal, cards, expected_score, fallback_digit in cases:
        if path.is_file():
            frame = cv2.imread(str(path))
        else:
            frame = _synthetic_lesson_frame(fallback_digit)
            monkeypatch.setattr(road, "card_bands", lambda *a: [107.0, 269.5, 432.0])
        regions = lesson_boxes(frame)
        assert regions and "meter" in regions
        assert lesson_meter(frame, regions, 9) == 9
        assert lesson_meter(frame, regions, None) == int(fallback_digit)

        _, top, _, height = regions["hand"][:4]
        title_y = top + 0.55 * height

        async def fake_ocr_regions(r, f, regs):
            return {
                "turn": [{"text": "5", "box": regs["turn"][:4]}],
                "hp": [{"text": "20", "box": regs["hp"][:4]}],
                "genki": [{"text": "0", "box": regs["genki"][:4]}],
                "meter": [{"text": "-", "box": regs["meter"][:4]}],
                "goal": [{"text": goal, "box": regs["goal"][:4]}],
                "icon": [],
                "before": [],
                "cleared": [],
                "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
                "hand": [
                    {"text": cards[0], "box": (45.0, title_y - 10, 124.0, 22.0)},
                    {"text": cards[1], "box": (219.0, title_y - 10, 101.0, 22.0)},
                    {"text": cards[2], "box": (385.0, title_y - 10, 110.0, 22.0)},
                ],
            }

        def fail_reader(*args, **kwargs):
            raise AssertionError("reader should not be called when lesson_meter resolves the digit")

        monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
        r = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=frame),
            road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
            service=SimpleNamespace(reader=fail_reader),
        )
        hud = asyncio.run(road.read_hud(r, cards))
        assert hud["score"] == expected_score


def test_lesson_isolated_single_crop_fallback_and_negative_guards(monkeypatch):
    """When `ocr_regions` drops `meter` (and `lesson_meter` returns `None`, e.g. digit `'9'`) or `hp`,
    `_ocr_single_region` resolves them via padded crops; malformed alnum `meter` does not trigger fallback."""
    from gk.agent.timing import clock

    p112 = CONFIG.data / "produce/evidence/20261217-135637-初-legend-葛城リーリヤ_Agitato_/hud-112.png"
    if p112.is_file():
        frame = cv2.imread(str(p112))
    else:
        frame = _synthetic_lesson_frame("4")
        monkeypatch.setattr(road, "card_bands", lambda *a: [107.0, 269.5, 432.0])
    regions = lesson_boxes(frame)
    assert regions and "meter" in regions and "hp" in regions
    mw, mh = regions["meter"][2], regions["meter"][3]
    hw, hh = regions["hp"][2], regions["hp"][3]
    hk = regions["hp"][4] if len(regions["hp"]) > 4 else 1

    _, top, _, height = regions["hand"][:4]
    title_y = top + 0.55 * height
    cards = ["タイミングの基本", "叶えたい夢", "シュプレヒコール+"]

    async def fake_ocr_regions_empty(r, f, regs):
        return {
            "turn": [{"text": "5", "box": regs["turn"][:4]}],
            "hp": [],
            "genki": [{"text": "0", "box": regs["genki"][:4]}],
            "meter": [],
            "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
            "hand": [
                {"text": cards[0], "box": (45.0, title_y - 10, 124.0, 22.0)},
                {"text": cards[1], "box": (219.0, title_y - 10, 101.0, 22.0)},
                {"text": cards[2], "box": (385.0, title_y - 10, 110.0, 22.0)},
            ],
        }

    seen = []

    def isolated_reader(img, *, ocr_only=False):
        assert ocr_only is True
        seen.append(img.shape)
        # Verify 24px white (255, 255, 255) padding on all 4 sides.
        assert np.all(img[:24, :, :] == 255) and np.all(img[-24:, :, :] == 255)
        assert np.all(img[:, :24, :] == 255) and np.all(img[:, -24:, :] == 255)
        if img.shape[:2] == (mh * 2 + 48, mw * 2 + 48):
            # min_rgb=True keeps all 3 BGR channels identical inside the crop.
            inner = img[24:-24, 24:-24]
            assert np.array_equal(inner[:, :, 0], inner[:, :, 1])
            assert np.array_equal(inner[:, :, 1], inner[:, :, 2])
            return {"elements": [{"text": "9", "box": (0.3, 0.2, 0.4, 0.6)}]}
        if img.shape[:2] == (hh * hk + 48, hw * hk + 48):
            return {"elements": [{"text": "20", "box": (0.3, 0.2, 0.4, 0.6)}]}
        raise AssertionError(f"unexpected isolated crop shape {img.shape}")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions_empty)
    monkeypatch.setattr(road, "lesson_meter", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
        service=SimpleNamespace(reader=isolated_reader),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["score"] == 85 - 9
    assert hud["hp"] == 20
    assert seen == [(mh * 2 + 48, mw * 2 + 48, 3), (hh * hk + 48, hw * hk + 48, 3)]
    assert clock(r).counts["ocr"] == 2 and clock(r).cur == "other"

    # Negative: malformed alphanumeric meter reads must NOT trigger `_ocr_single_region`.
    for bad_text in ("CLEAR", "85%", "Lv5", "-12 34"):
        async def fake_ocr_regions_bad(r, f, regs, txt=bad_text):
            res = await fake_ocr_regions_empty(r, f, regs)
            res["meter"] = [{"text": txt, "box": regs["meter"][:4]}]
            res["hp"] = [{"text": "20", "box": regs["hp"][:4]}]
            return res

        def fail_reader(*args, **kwargs):
            raise AssertionError(f"unexpected isolated OCR fallback for malformed meter {bad_text!r}")

        monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions_bad)
        r_bad = SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=frame),
            road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
            service=SimpleNamespace(reader=fail_reader),
        )
        hud_bad = asyncio.run(road.read_hud(r_bad, cards))
        assert hud_bad["score"] is None
        assert hud_bad["hp"] == 20


def test_lesson_hand_title_band_filter_drops_upper_strip_noise_and_keeps_select(monkeypatch):
    """Upper-strip noise (`🎯`, `M`, `-1`, `-8`, `-16`) above `hand_top + 0.35 * hand_h` is filtered
    out on `hud-112.png` so `exact_slots == True`, while `SELECT` detection remains active before filtering."""
    p112 = CONFIG.data / "produce/evidence/20261217-135637-初-legend-葛城リーリヤ_Agitato_/hud-112.png"
    if p112.is_file():
        frame = cv2.imread(str(p112))
    else:
        frame = _synthetic_lesson_frame("4")
        monkeypatch.setattr(road, "card_bands", lambda *a: [107.0, 269.5, 432.0])
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, top, _, height = regions["hand"][:4]
    noise_y = top + 0.12 * height
    title_y = top + 0.55 * height
    cards = ["タイミングの基本", "叶えたい夢", "シュプレヒコール+"]

    hand_with_noise = [
        {"text": "🎯", "box": (40.0, noise_y - 6, 14.0, 12.0)},
        {"text": "-1", "box": (110.0, noise_y - 6, 18.0, 12.0)},
        {"text": "タイミングの基本", "box": (40.0, title_y - 10, 134.0, 22.0)},
        {"text": "M", "box": (210.0, noise_y - 6, 14.0, 12.0)},
        {"text": "-8", "box": (275.0, noise_y - 6, 18.0, 12.0)},
        {"text": "叶えたい夢", "box": (220.0, title_y - 10, 99.0, 22.0)},
        {"text": "-16", "box": (430.0, noise_y - 6, 22.0, 12.0)},
        {"text": "シュプレヒコール+", "box": (368.0, title_y - 10, 128.0, 22.0)},
    ]

    async def fake_ocr_regions(r, f, regs):
        return {
            "turn": [{"text": "5", "box": regs["turn"][:4]}],
            "hp": [{"text": "20", "box": regs["hp"][:4]}],
            "genki": [{"text": "0", "box": regs["genki"][:4]}],
            "meter": [{"text": "-", "box": regs["meter"][:4]}],
            "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
            "hand": list(hand_with_noise),
        }

    def fail_reader(*args, **kwargs):
        raise AssertionError("full-frame fallback should not run when title-band filtering yields exact_slots")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["exact_slots"] is True
    assert hud["score"] == 81
    assert [name for name, _ in hud["hand"]] == cards

    # Verify SELECT in the unfiltered `got["hand"]` upper strip still sets `select=True`.
    async def fake_ocr_regions_selected(r, f, regs):
        res = await fake_ocr_regions(r, f, regs)
        res["hand"] = [{"text": "SELECT", "box": (235.0, noise_y - 6, 70.0, 14.0)}] + res["hand"]
        res["before"] = [{"text": "4", "box": regs["before"][:4]}]
        return res

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions_selected)
    hud_sel = asyncio.run(road.read_hud(r, cards))
    assert hud_sel["select"] is True


def test_lesson_turn_extra_turn_orange_plus_suffix():
    """W12 Vi Lesson extra-turn regression: `0 +1` orange suffix reports turns_left=1 without altering scheduled `N +1`."""
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import _lesson_extra_turns, lesson_turn

    def render_pill(base_digit: str, extra_digit: str | None) -> tuple[np.ndarray, dict]:
        # Flat grey 残りターン数 pill (BGR ~ 130) with detected turn box (52, 49, 53, 36).
        frame = np.full((120, 180, 3), 130, dtype=np.uint8)
        tx, ty, tw, th = 52, 49, 53, 36
        # White base digit inside `turn` box.
        g_base = cv2.resize(DIGITS[base_digit], (18, 24), interpolation=cv2.INTER_LINEAR) > 127
        frame[ty + 5:ty + 29, tx + 16:tx + 34][g_base] = (255, 255, 255)
        if extra_digit is not None:
            orange = (85, 168, 225)  # BGR matching live lesson `+1`
            # Orange '+' cross at x_rel=[38..48], y_rel=[12..23]
            frame[ty + 16:ty + 19, tx + 38:tx + 48] = orange
            frame[ty + 12:ty + 23, tx + 42:tx + 45] = orange
            # Orange extra digit at x_rel=[52..61], y_rel=[11..25] (extends past tw=53)
            g_ext = cv2.resize(DIGITS[extra_digit], (9, 14), interpolation=cv2.INTER_LINEAR) > 127
            frame[ty + 11:ty + 25, tx + 52:tx + 61][g_ext] = orange
        regions = {"turn": (tx, ty, tw, th, 3, 1), "meter": (0, 0, 10, 10)}
        return frame, regions

    # Extra turn after scheduled turns reach 0 (`0 +1`) -> returns 1 (both with OCR=0 and OCR=None).
    frame_0p1, regions = render_pill("0", "1")
    assert _lesson_extra_turns(frame_0p1, regions) == 1
    assert lesson_turn(frame_0p1, regions, 0) == 1
    assert lesson_turn(frame_0p1, regions, None) == 1

    # Exam regions (no `meter`) must ignore orange pixels beside the circular dial.
    assert _lesson_extra_turns(frame_0p1, {"turn": regions["turn"]}) == 0
    assert lesson_turn(frame_0p1, {"turn": regions["turn"]}, 0) == 0

    # Scheduled turn with queued extra turn (`3 +1`) keeps scheduled countdown `3`.
    frame_3p1, regions_3 = render_pill("3", "1")
    assert _lesson_extra_turns(frame_3p1, regions_3) == 1
    assert lesson_turn(frame_3p1, regions_3, 3) == 3
    assert lesson_turn(frame_3p1, regions_3, None) == 3

    # Plain `0` without orange `+N` stays `0`.
    frame_0, regions_0 = render_pill("0", None)
    assert _lesson_extra_turns(frame_0, regions_0) == 0
    assert lesson_turn(frame_0, regions_0, 0) == 0


def test_lesson_turn_extra_turn_bold_antialiased_plus_two_and_fail_closed():
    """Run #30 W4 SP Da Lesson Step 152 regression: bold anti-aliased `0 +2` reads extra=2 -> turns_left=1."""
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import _lesson_extra_turns, lesson_turn

    def render_bold_pill(base_digit: str, extra_mask: np.ndarray | None) -> tuple[np.ndarray, dict]:
        frame = np.full((120, 180, 3), 130, dtype=np.uint8)
        tx, ty, tw, th = 52, 49, 53, 36
        g_base = cv2.resize(DIGITS[base_digit], (18, 24), interpolation=cv2.INTER_LINEAR) > 127
        frame[ty + 5:ty + 29, tx + 16:tx + 34][g_base] = (255, 255, 255)
        if extra_mask is not None:
            orange_core = np.array([75, 175, 245], dtype=np.uint8)
            # Orange '+' cross at x_rel=[38..48], y_rel=[12..23]
            frame[ty + 16:ty + 19, tx + 38:tx + 48] = orange_core
            frame[ty + 12:ty + 23, tx + 42:tx + 45] = orange_core
            eh, ew = extra_mask.shape
            frame[ty + 11:ty + 11 + eh, tx + 51:tx + 51 + ew][extra_mask] = orange_core
        regions = {"turn": (tx, ty, tw, th, 3, 1), "meter": (0, 0, 10, 10)}
        return frame, regions

    # Live 10x14 bold orange '2' glyph silhouette from Run #30 W4 SP Da Lesson (`残りターン数 0 +2`).
    bold_two = np.array([
        [0, 0, 1, 1, 1, 1, 1, 1, 0, 0],
        [0, 1, 1, 1, 1, 1, 1, 1, 1, 0],
        [1, 1, 1, 1, 0, 0, 1, 1, 1, 1],
        [1, 1, 1, 0, 0, 0, 1, 1, 1, 1],
        [1, 1, 1, 0, 0, 0, 0, 1, 1, 1],
        [0, 0, 0, 0, 0, 0, 1, 1, 1, 0],
        [0, 0, 0, 0, 0, 1, 1, 1, 1, 0],
        [0, 0, 0, 0, 1, 1, 1, 1, 0, 0],
        [0, 0, 0, 1, 1, 1, 1, 0, 0, 0],
        [0, 0, 0, 1, 1, 1, 1, 0, 0, 0],
        [0, 0, 1, 1, 1, 1, 0, 0, 0, 0],
        [0, 1, 1, 1, 1, 1, 1, 1, 1, 0],
        [1, 1, 1, 1, 1, 1, 1, 1, 1, 0],
        [1, 1, 1, 1, 1, 1, 1, 1, 1, 0],
    ], dtype=bool)
    frame_0p2, regions = render_bold_pill("0", bold_two)
    assert _lesson_extra_turns(frame_0p2, regions) == 2
    assert lesson_turn(frame_0p2, regions, 0) == 1
    assert lesson_turn(frame_0p2, regions, None) == 1
    assert road.lesson_position(lesson_turn(frame_0p2, regions, 0), total=8, previous=1) == 8
    assert road.held_dial_is_added_turn(1, lesson_turn(frame_0p2, regions, 0)) is True

    # Scheduled turn `1 +2` preserves scheduled countdown `1`.
    frame_1p2, regions_1 = render_bold_pill("1", bold_two)
    assert _lesson_extra_turns(frame_1p2, regions_1) == 2
    assert lesson_turn(frame_1p2, regions_1, 1) == 1
    assert lesson_turn(frame_1p2, regions_1, None) == 1

    # Fail-closed: orange `+` followed by a non-digit blob (solid block or another `+`) must return 0.
    solid_block = np.ones((14, 10), dtype=bool)
    frame_noise, regions_noise = render_bold_pill("0", solid_block)
    assert _lesson_extra_turns(frame_noise, regions_noise) == 0
    assert lesson_turn(frame_noise, regions_noise, 0) == 0

    second_plus = np.zeros((11, 10), dtype=bool)
    second_plus[4:7, :] = True
    second_plus[:, 4:7] = True
    frame_pp, regions_pp = render_bold_pill("0", second_plus)
    assert _lesson_extra_turns(frame_pp, regions_pp) == 0
    assert lesson_turn(frame_pp, regions_pp, 0) == 0


def test_lesson_genki_box_covers_two_digit_shield():
    """W7 SP Vi Lesson regression: `genki` crop must cover both digits of a two-digit shield (`15`)."""
    frame = np.zeros((960, 540, 3), np.uint8)
    # Match live lesson dial (x=209, y=35, inner ring d=123) and stamina heart.
    cv2.circle(frame, (270, 96), 67, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 96), (61, 61), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "genki" in regions
    gx, gy, gw, gh, *_ = regions["genki"]
    assert gx <= 495 and gw >= 48 and gx + gw >= 530 and gx + gw <= 540


def test_lesson_crowded_four_card_hand_per_slot_ocr_recovers_merged_labels(monkeypatch):
    """Run #6 W7 SP Vi Lesson T4 regression: dark `眠気` + merged bright labels recover all 4 slots via per-slot OCR."""
    frame = np.zeros((960, 540, 3), np.uint8)
    # Draw lesson dial + green heart so `lesson_boxes` detects the real HUD layout.
    cv2.circle(frame, (270, 96), 67, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 96), (61, 61), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, hy, _, hh = regions["hand"][:4]
    # On an all-black hand strip, `card_slots` must return empty.
    assert road.card_slots(frame, regions["hand"]) == []

    # Draw 4 adjacent cards (dimmed `眠気` card 0 with dark charcoal label strip + 3 bright cards)
    # against a dark stage background, separated by crisp dark vertical borders.
    card_edges = [14, 136, 260, 384, 526]
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = hy + round(0.9 * hh)
    for idx, (a, b) in enumerate(zip(card_edges, card_edges[1:])):
        body_col = (180, 175, 178) if idx == 0 else (235, 235, 235)
        frame[body_y0:body_y1, a + 2:b - 1] = body_col
        # Add card-art contrast and dark charcoal label strip on card 0 (`眠気`).
        frame[body_y0 + 20:body_y0 + 70, a + 20:b - 20] = (120, 120, 130) if idx == 0 else (140, 160, 210)
        if idx == 0:
            frame[hy + round(0.4 * hh):body_y1, a + 2:b - 1] = (79, 77, 86)
    for edge in card_edges:
        frame[body_y0:body_y1, edge - 1:edge + 1] = (30, 30, 30)

    detected_slots = road.card_slots(frame, regions["hand"])
    assert len(detected_slots) == 4
    for (got_a, got_b), (exp_a, exp_b) in zip(detected_slots, zip(card_edges, card_edges[1:])):
        assert abs(got_a - exp_a) <= 2 and abs(got_b - exp_b) <= 2

    deck = [
        "アドリブ", "スポットライト+", "思考の基本", "コール&レスポンス",
        "立ち位置チェック", "トークタイム+", "ステージングの基本", "ステップの基本",
    ]
    title_y = hy + round(0.50 * hh)
    slot_texts = ["眠気", "コール＆レスポン", "ステージングの基", "ステップの基本"]
    ocr_calls = []

    async def fake_ocr_regions(r, f, regs):
        ocr_calls.append(tuple(sorted(regs.keys())))
        if "hand" in regs:
            return {
                "turn": [{"text": "5", "box": regs["turn"][:4]}],
                "hp": [{"text": "11", "box": regs["hp"][:4]}],
                "genki": [{"text": "15", "box": regs["genki"][:4]}],
                "meter": [{"text": "99", "box": regs["meter"][:4]}],
                "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
                "icon": [],
                "before": [],
                "cleared": [],
                "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
                "hand": [
                    {"text": "眠気", "box": (67.0, float(title_y), 36.0, 22.0)},
                    {"text": "コル＆レスポンステジングの基ステップの基本", "box": (138.0, float(title_y), 375.0, 24.0)},
                ],
            }
        out = {}
        for i, txt in enumerate(slot_texts):
            key = f"slot{i}"
            if key in regs:
                sx, sy, sw, sh = regs[key][:4]
                out[key] = [{"text": txt, "box": (float(sx + 4), float(title_y), float(sw - 8), 22.0)}]
        return out

    def fail_reader(*args, **kwargs):
        raise AssertionError("full-frame OCR fallback should not run when per-slot OCR resolves all 4 cards")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 120, "perfect_score": 300},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, deck))
    assert hud["exact_slots"] is True
    assert hud["turns_left"] == 5
    assert hud["hp"] == 11
    assert hud["genki"] == 15
    assert hud["score"] == 21
    assert [name for name, _ in hud["hand"]] == ["眠気", "コール＆レスポンス", "ステージングの基本", "ステップの基本"]
    assert len(ocr_calls) == 2

    # All-or-nothing guard: if any slot reads SELECT or is unresolved, `_read_hand_slots` returns empty.
    async def fake_ocr_selected_slot(r, f, regs):
        out = await fake_ocr_regions(r, f, regs)
        if "slot1" in out:
            out["slot1"] = [{"text": "SELECT", "box": out["slot1"][0]["box"]}]
        return out

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_selected_slot)
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])


def test_lesson_hud_preserves_isolated_four_card_trouble_hand_with_clipped_plus(monkeypatch):
    """Run #16 W4 `Da.レッスン` (SP) regression: a settled 4-card hand (`眠気`, `エキサイト`,
    `シュプレヒコール+`, `視線の基本`) where `card_bands` misses dark `眠気` and splits the 3 bright
    strips into 4 shifted bands, and OCR reads right-clipped `シプレヒコール`/`シュプレヒコール`,
    must preserve all 4 exact cards without falling into `card_bands`/enlarged `disagreed`."""
    archived = CONFIG.data / "produce/evidence/20261226-152154-初-legend-葛城リーリヤ_Agitato_/scene-1415.png"
    if archived.is_file():
        frame = cv2.imread(str(archived))
    else:
        frame = np.zeros((960, 540, 3), np.uint8)
        cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
        cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
        cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
        reg0 = lesson_boxes(frame)
        assert reg0 and "hand" in reg0
        _, hy0, _, hh0 = reg0["hand"][:4]
        edges = [14, 136, 260, 384, 526]
        by0, by1 = max(0, hy0 - round(2.0 * hh0)), hy0 + round(0.9 * hh0)
        for idx, (a, b) in enumerate(zip(edges, edges[1:])):
            frame[by0:by1, a + 2:b - 1] = (175, 175, 180) if idx == 0 else (235, 235, 235)
            frame[by0 + 20:by0 + 70, a + 20:b - 20] = (120, 120, 130) if idx == 0 else (140, 160, 210)
            if idx == 0:
                frame[hy0 + round(0.4 * hh0):by1, a + 2:b - 1] = (79, 77, 86)
        for edge in edges:
            frame[by0:by1, edge - 1:edge + 1] = (30, 30, 30)

    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    assert len(road.card_slots(frame, regions["hand"])) == 4
    _, hy, _, hh = regions["hand"][:4]
    title_y = hy + round(0.44 * hh)
    deck = [
        "エキサイト", "シュプレヒコール+", "ステップの基本", "スポットライト",
        "スリリング", "タイミングの基本+", "存在感+", "思考の基本",
        "成功への道筋", "無自覚チャーム+", "眠気", "視線の基本",
    ]
    spec = {"turns": 8, "clear_score": 85, "perfect_score": 250}

    async def fake_ocr_isolated(r, f, regs):
        return {
            "turn": [{"text": "3", "box": regs["turn"][:4]}],
            "hp": [{"text": "40", "box": regs["hp"][:4]}],
            "genki": [],
            "meter": [{"text": "52", "box": regs["meter"][:4]}],
            "goal": [{"text": "PERFECTまで", "box": regs["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
            "hand": [
                {"text": "眠気", "box": (67.0, float(title_y), 36.0, 22.0)},
                {"text": "エキサイト", "box": (169.0, float(title_y), 82.0, 21.0)},
                {"text": "シプレヒコール", "box": (259.0, float(title_y - 3), 127.0, 26.0)},
                {"text": "視線の基本", "box": (413.0, float(title_y - 3), 84.0, 26.0)},
            ],
        }

    def fail_reader(*args, **kwargs):
        raise AssertionError("full-frame OCR should not run when isolated_labels already succeeded")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_isolated)
    monkeypatch.setattr(road, "card_bands", lambda *a: [186.25, 282.75, 379.25, 475.75])
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson=spec,
        road_tracked_deck=deck,
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, deck))
    assert hud["exact_slots"] is True
    assert hud["turns_left"] == 3 and hud["hp"] == 40 and hud["score"] == 198
    assert [n for n, _ in hud["hand"]] == ["眠気", "エキサイト", "シュプレヒコール+", "視線の基本"]

    # Per-slot fallback: clipped `シュプレヒコール` promotes to `シュプレヒコール+` only when base is absent.
    async def fake_ocr_slots(r, f, regs):
        slot_texts = ["眠気", "エキサイト", "シュプレヒコール", "視線の基本"]
        return {
            f"slot{i}": [{"text": txt, "box": (float(regs[f"slot{i}"][0] + 2), float(title_y), float(regs[f"slot{i}"][2] - 4), 20.0)}]
            for i, txt in enumerate(slot_texts)
            if f"slot{i}" in regs
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_slots)
    _, slot_labels = asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck))
    assert [n for n, _ in slot_labels] == ["眠気", "エキサイト", "シュプレヒコール+", "視線の基本"]

    # Ambiguous deck containing BOTH `シュプレヒコール` and `シュプレヒコール+` must NOT promote.
    ambig_deck = [*deck, "シュプレヒコール"]
    r_ambig = SimpleNamespace(road_tracked_deck=ambig_deck)
    _, ambig_labels = asyncio.run(road._read_hand_slots(r_ambig, frame, regions["hand"], ambig_deck))
    assert [n for n, _ in ambig_labels] == ["眠気", "エキサイト", "シュプレヒコール", "視線の基本"]


def test_lesson_hud_fail_closed_on_selected_lifted_or_partial_four_card_hand(monkeypatch):
    """Fail-closed negative guards: lifted/selected cards, out-of-row/overlapping boxes, and
    ambiguous enlarged upgrade disagreements must still be rejected."""
    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, hy, _, hh = regions["hand"][:4]
    title_y = hy + round(0.44 * hh)
    deck = ["眠気", "エキサイト", "シュプレヒコール+", "視線の基本"]
    spec = {"turns": 8, "clear_score": 85, "perfect_score": 250}

    base_got = {
        "turn": [{"text": "3", "box": regions["turn"][:4]}],
        "hp": [{"text": "40", "box": regions["hp"][:4]}],
        "genki": [],
        "meter": [{"text": "52", "box": regions["meter"][:4]}],
        "goal": [{"text": "PERFECTまで", "box": regions["goal"][:4]}],
        "icon": [],
        "before": [],
        "cleared": [],
        "skip": [{"text": "SKIP", "box": regions["skip"][:4]}],
        "hand": [
            {"text": "眠気", "box": (67.0, float(title_y), 36.0, 22.0)},
            {"text": "エキサイト", "box": (169.0, float(title_y), 82.0, 21.0)},
            {"text": "シプレヒコール", "box": (259.0, float(title_y - 3), 127.0, 26.0)},
            {"text": "視線の基本", "box": (413.0, float(title_y - 3), 84.0, 26.0)},
        ],
    }

    # 1. Selected card via detector (`selected_card` non-None): `select=True`, `exact_slots=False`.
    async def fake_ocr_base(r, f, regs):
        return base_got

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_base)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: (198, 700, 120, 160))
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson=spec,
        service=SimpleNamespace(reader=lambda f: {"elements": []}),
    )
    hud_sel = asyncio.run(road.read_hud(r, deck))
    assert hud_sel["select"] is True and hud_sel["exact_slots"] is False

    # 2. Selected card via `SELECT` OCR text: `select=True`, `exact_slots=False`.
    async def fake_ocr_select_text(r, f, regs):
        return {**base_got, "hand": [*base_got["hand"], {"text": "SELECT", "box": (175.0, float(hy + 4), 60.0, 18.0)}]}

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_select_text)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    hud_sel_txt = asyncio.run(road.read_hud(r, deck))
    assert hud_sel_txt["select"] is True and hud_sel_txt["exact_slots"] is False

    # 3. Partial / mid-animation overlapping boxes (box 2 overlaps box 1): `exact_slots=False`.
    async def fake_ocr_overlap(r, f, regs):
        return {
            **base_got,
            "hand": [
                {"text": "眠気", "box": (67.0, float(title_y), 36.0, 22.0)},
                {"text": "エキサイト", "box": (169.0, float(title_y), 110.0, 21.0)},
                {"text": "シプレヒコール", "box": (259.0, float(title_y - 3), 127.0, 26.0)},
                {"text": "視線の基本", "box": (413.0, float(title_y - 3), 84.0, 26.0)},
            ],
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_overlap)
    monkeypatch.setattr(road, "card_bands", lambda *a: [])
    hud_overlap = asyncio.run(road.read_hud(r, deck))
    assert hud_overlap["exact_slots"] is False


def test_wave73j_lesson_boxes_genki_box_covers_short_stamina_bar_shield():
    """Wave 73J: lesson `genki` ROI must include shifted-left 2-digit shields on short stamina bars
    while failing closed when the dial is missing or clipped off the right edge."""
    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    boxes = lesson_boxes(frame)
    assert boxes and "genki" in boxes
    gx, gy, gw, gh, scale, mode = boxes["genki"]
    assert (scale, mode) == (3, 2)
    # A max_stamina=31 bar shifts the cyan shield left to ~476..512 on a 540px frame;
    # the crop must start at or left of 476 and cover past 512 without overflowing width.
    assert gx <= 476 and gx + gw >= 512 and gx + gw <= frame.shape[1]
    assert gy > 0 and gh >= 20

    # Translation preserves relative genki offset.
    moved = lesson_boxes(np.roll(frame, (16, -7), axis=(0, 1)))
    assert moved["genki"][:2] == (gx - 7, gy + 16)

    # Negative fail-closed: shifting the dial too far right makes genki_w < 0.20*d -> {}.
    far_right = np.roll(frame, 80, axis=1)
    assert lesson_boxes(far_right) == {}


def test_wave73j_lesson_genki_fail_closed_guards():
    """Wave 73J negative fail-closed guards: missing or flickering `genki` must still fail closed
    in `same_battle_decision`, `unchanged_unselected_hand`, and `settled_preview_decision`."""
    frame = np.zeros((960, 540, 3), np.uint8)
    base = {
        "turns_left": 4, "hp": 27, "genki": 89, "score": 112,
        "type": None, "mult": None, "select": False, "skip": True,
        "hand_partial": False, "lesson_dial": True, "exact_slots": True,
        "hand": [("アイコンタクトの基本+", 108.0), ("眠気", 270.0), ("ありがとうの言葉+", 432.0)],
        "frame": frame,
    }
    genki_none = {**base, "genki": None}
    genki_clipped = {**base, "genki": 9}

    assert road.same_battle_decision(base, base) is True
    assert road.same_battle_decision(base, genki_none) is False
    assert road.same_battle_decision(base, genki_clipped) is False
    assert road.unchanged_unselected_hand(base, base, "アイコンタクトの基本+") == pytest.approx(108.0)
    assert road.unchanged_unselected_hand(genki_none, base, "アイコンタクトの基本+") is None
    assert road.unchanged_unselected_hand(base, genki_clipped, "アイコンタクトの基本+") is None
    assert road.settled_preview_decision(base, base, base, "アイコンタクトの基本+") == "refuse"
    assert road.settled_preview_decision(genki_none, base, base, "アイコンタクトの基本+") is None
    assert road.settled_preview_decision(base, genki_clipped, genki_clipped, "アイコンタクトの基本+") is None


def test_wave73j_saved_short_stamina_lesson_lift_replay(tmp_path):
    """Wave 73J `tmp_path`-isolated saved-frame replay: W14 Viレッスン Turn 5 (`max_stamina=31`,
    `genki=89`) reads `genki=89` cleanly and passes stability + swallowed-tap retry checks."""
    traces_dir = CONFIG.data / "road" / "traces"
    src_jpg = traces_dir / "十王星南【赤裸々】-produce-lesson-1798663003.lift-1798663104447786358.jpg"
    src_state = traces_dir / "十王星南【赤裸々】-produce-lesson-1798663003.state.json"
    if not (src_jpg.exists() and src_state.exists()):
        pytest.skip("saved Wave 73J lesson trace frame unavailable")

    iso_jpg = tmp_path / src_jpg.name
    iso_state = tmp_path / src_state.name
    iso_jpg.write_bytes(src_jpg.read_bytes())
    iso_state.write_bytes(src_state.read_bytes())

    from gk.agent.reader import Reader

    state = json.loads(iso_state.read_text())
    names = state["state"]["card_names"]
    spec = {
        "clear_score": state["state"]["clear_score"],
        "perfect_score": state["state"]["perfect_score"],
    }
    frame = cv2.imread(str(iso_jpg))
    assert frame is not None
    r = SimpleNamespace(service=SimpleNamespace(reader=Reader()), road_lesson=spec)
    hud = asyncio.run(road._read_lesson_hud(r, frame, names, spec))

    assert hud["turns_left"] == 4
    assert hud["hp"] == 27
    assert hud["genki"] == 89
    assert hud["score"] == 112
    assert hud["exact_slots"] is True
    assert hud["select"] is False and hud["skip"] is True
    assert [n for n, _ in hud["hand"]] == ["アイコンタクトの基本+", "眠気", "ありがとうの言葉+"]
    assert road.same_battle_decision(hud, hud) is True
    assert road.corroborated_hud(hud, hud) is True
    retry_x = road.unchanged_unselected_hand(hud, hud, "アイコンタクトの基本+")
    assert retry_x is not None and abs(retry_x - 108.0) < 3.0


def _stamp_white_hp(frame: np.ndarray, hp_box: tuple[int, ...], digits: str, *, colour=(255, 255, 255)) -> None:
    """Stamp 1-2 dark-outlined `DIGITS` glyphs inside `hp_box` over a patterned background."""
    from gk.agent.cards import DIGITS

    hx, hy, hw, hh = hp_box[:4]
    # Textured beige wallpaper + dark diagonal piano edge mimicking the live Vo lesson HUD.
    frame[hy:hy + hh, hx:hx + hw] = (175, 200, 222)
    frame[hy + hh - 5:hy + hh, hx:hx + hw] = (24, 26, 30)
    frame[hy + 2:hy + hh - 6:4, hx + 18:hx + hw - 2:4] = (150, 170, 190)
    gw, gh = 11, 17
    for idx, ch in enumerate(digits):
        glyph = cv2.resize(((DIGITS[ch] > 128) * 255).astype(np.uint8), (gw, gh), interpolation=cv2.INTER_NEAREST)
        gx = hx + 4 + idx * (gw + 2)
        gy = hy + 5
        outline = cv2.dilate(glyph, np.ones((3, 3), np.uint8), iterations=1)
        frame[gy:gy + gh, gx:gx + gw][outline > 0] = (35, 35, 35)
        frame[gy:gy + gh, gx:gx + gw][glyph > 0] = colour


def test_wave73k_lesson_hp_recovers_white_digits_and_fails_closed():
    """Wave 73K: `lesson_hp` recovers 1-2 white-outlined stamina digits when OCR returns `None`,
    preserves valid OCR values, and fails closed on empty/noisy/colored/3-digit/out-of-bounds crops."""
    from gk.agent.lesson_hud import lesson_hp

    frame = _synthetic_lesson_frame("4")
    regs = lesson_boxes(frame)
    assert regs and "hp" in regs

    # 1. Valid OCR is returned untouched.
    assert lesson_hp(frame, regs, 17) == 17

    # 2. Single-digit and two-digit white glyphs recover cleanly over textured backgrounds.
    for text, expected in (("8", 8), ("0", 0), ("25", 25)):
        f = frame.copy()
        _stamp_white_hp(f, regs["hp"], text)
        assert lesson_hp(f, regs, None) == expected

    # 3. Negative fail-closed cases.
    hx, hy, hw, hh = regs["hp"][:4]
    # Blank dark region.
    blank = frame.copy()
    blank[hy:hy + hh, hx:hx + hw] = (30, 30, 30)
    assert lesson_hp(blank, regs, None) is None
    # Missing key / out-of-bounds box.
    assert lesson_hp(blank, {}, None) is None
    assert lesson_hp(blank, {"hp": (-1, hy, hw, hh)}, None) is None
    assert lesson_hp(blank, {"hp": (frame.shape[1] - 5, hy, hw, hh)}, None) is None
    # Tiny white specks below min_h.
    specks = blank.copy()
    specks[hy + 8:hy + 12, hx + 6:hx + 10] = (255, 255, 255)
    assert lesson_hp(specks, regs, None) is None
    # Solid white non-digit block failing `_match_digit`.
    block = blank.copy()
    block[hy + 4:hy + 22, hx + 4:hx + 18] = (255, 255, 255)
    assert lesson_hp(block, regs, None) is None
    # Border-touching white background bleed ignored -> None.
    bleed = blank.copy()
    bleed[hy:hy + 20, hx:hx + 14] = (255, 255, 255)
    assert lesson_hp(bleed, regs, None) is None
    # 3 white components (> max_digits=2) -> None.
    three = blank.copy()
    for i in range(3):
        three[hy + 4:hy + 21, hx + 2 + i * 11:hx + 9 + i * 11] = (255, 255, 255)
    assert lesson_hp(three, regs, None) is None
    # High-saturation colored preview digit (not white) -> None.
    colored = frame.copy()
    _stamp_white_hp(colored, regs["hp"], "8", colour=(60, 60, 255))
    assert lesson_hp(colored, regs, None) is None


def test_wave73k_read_hud_recovers_hp_when_ocr_appends_background_noise(monkeypatch):
    """Wave 73K: when `ocr_regions` appends hallucinated Kanji noise (`'8器'`) to a single-digit HP,
    `read_hud` recovers `hp=8` via `lesson_hp` without calling `reader`, while preserving `selected`
    and non-digit fail-closed guards."""
    frame = _synthetic_lesson_frame("4")
    regs = lesson_boxes(frame)
    assert regs and "hp" in regs
    _stamp_white_hp(frame, regs["hp"], "8")
    _, top, _, height = regs["hand"][:4]
    title_y = top + 0.55 * height
    cards = ["仕切り直し+", "あのときの約束", "眠気"]

    async def fake_ocr_regions(r, f, r_map):
        return {
            "turn": [{"text": "4", "box": r_map["turn"][:4]}],
            "hp": [{"text": "8器", "box": r_map["hp"][:4]}],
            "genki": [{"text": "23", "box": r_map["genki"][:4]}],
            "meter": [{"text": "310", "box": r_map["meter"][:4]}],
            "goal": [{"text": "CLEARまで", "box": r_map["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": r_map["skip"][:4]}],
            "hand": [
                {"text": cards[0], "box": (45.0, title_y - 10, 124.0, 22.0)},
                {"text": cards[1], "box": (219.0, title_y - 10, 101.0, 22.0)},
                {"text": cards[2], "box": (385.0, title_y - 10, 90.0, 22.0)},
            ],
        }

    def fail_reader(*args, **kwargs):
        raise AssertionError("reader must not be called when lesson_hp recovers hp or on malformed text")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road, "card_bands", lambda *a: [107.0, 269.5, 432.0])
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 395, "perfect_score": 720},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["hp"] == 8
    assert hud["turns_left"] == 4
    assert hud["genki"] == 23
    assert hud["score"] == 85

    # Selected card must keep `hp=None` (never leak into unselected stamina).
    async def fake_ocr_selected(r, f, r_map):
        res = await fake_ocr_regions(r, f, r_map)
        res["hand"] = [{"text": "SELECT", "box": (235.0, top + 0.1 * height, 70.0, 14.0)}] + res["hand"]
        res["before"] = [{"text": "310", "box": r_map["before"][:4]}]
        return res

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_selected)
    hud_sel = asyncio.run(road.read_hud(r, cards))
    assert hud_sel["select"] is True and hud_sel["hp"] is None

    # Fail-closed: occluded/dark `hp` box + malformed OCR (`"CLEAR"`) stays `hp=None` without calling `reader`.
    hx, hy, hw, hh = regs["hp"][:4]
    dark_hp = frame.copy()
    dark_hp[hy:hy + hh, hx:hx + hw] = (30, 30, 30)

    async def fake_ocr_bad_hp(r, f, r_map):
        res = await fake_ocr_regions(r, f, r_map)
        res["hp"] = [{"text": "CLEAR", "box": r_map["hp"][:4]}]
        return res

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_bad_hp)
    r_bad = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=dark_hp),
        road_lesson={"turns": 8, "clear_score": 395, "perfect_score": 720},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud_bad = asyncio.run(road.read_hud(r_bad, cards))
    assert hud_bad["hp"] is None


def test_wave73k_saved_w16_lesson_hp_noise_replay(tmp_path, monkeypatch):
    """Wave 73K `tmp_path`-isolated saved-frame replay: archived W16 `Vo.レッスン` Turn 5 evidence
    frame (`hud-149.jpg`) recovers `hp=8` via `lesson_hp` even when OCR appends `'8器'`."""
    from gk.agent.lesson_hud import lesson_hp

    src_jpg = (
        CONFIG.data
        / "produce/evidence/20261230-204803-初-legend-十王星南_赤裸々_/hud-149.jpg"
    )
    if not src_jpg.is_file():
        pytest.skip("archived Wave 73K W16 Vo.レッスン evidence frame unavailable")

    iso_jpg = tmp_path / src_jpg.name
    iso_jpg.write_bytes(src_jpg.read_bytes())
    frame = cv2.imread(str(iso_jpg))
    assert frame is not None

    regs = lesson_boxes(frame)
    assert regs and "hp" in regs
    assert lesson_hp(frame, regs, None) == 8

    _, top, _, height = regs["hand"][:4]
    title_y = top + 0.55 * height
    cards = ["仕切り直し+", "あのときの約束", "眠気", "距離感の基本"]

    async def fake_ocr_with_hp_noise(r, f, r_map):
        return {
            "turn": [],
            "hp": [{"text": "8器", "box": r_map["hp"][:4]}],
            "genki": [{"text": "23", "box": r_map["genki"][:4]}],
            "meter": [{"text": "310", "box": r_map["meter"][:4]}],
            "goal": [{"text": "CLEARまで", "box": r_map["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": r_map["skip"][:4]}],
            "hand": [
                {"text": cards[0], "box": (36.0, title_y - 10, 100.0, 22.0)},
                {"text": cards[1], "box": (152.0, title_y - 10, 110.0, 22.0)},
                {"text": cards[2], "box": (312.0, title_y - 10, 40.0, 22.0)},
                {"text": cards[3], "box": (406.0, title_y - 10, 98.0, 22.0)},
            ],
        }

    def fail_reader(*args, **kwargs):
        raise AssertionError("reader should not be called when lesson_hp resolves hp=8")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_with_hp_noise)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 395, "perfect_score": 720},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["turns_left"] == 4
    assert hud["hp"] == 8
    assert hud["genki"] == 23
    assert hud["score"] == 85
    assert hud["exact_slots"] is True
    assert hud["select"] is False and hud["skip"] is True
    assert [n for n, _ in hud["hand"]] == cards
    assert road.same_battle_decision(hud, hud) is True
    assert road.corroborated_hud(hud, hud) is True


def test_wave77c_lesson_turn_extra_turn_plus_three_halo_and_fail_closed():
    """Wave 77C (W12 Vo.レッスン T9 `0 +3`): dim 1px top/bottom anti-aliased halo rows on `+3`
    must still resolve `_lesson_extra_turns == 3` and `lesson_turn_extra == (1, 3)` while
    non-digit halo blobs and plain `0` stay fail-closed."""
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import _lesson_extra_turns, lesson_turn, lesson_turn_extra

    def render_halo_pill(base_digit: str, extra_v: np.ndarray | None) -> tuple[np.ndarray, dict]:
        frame = np.full((120, 180, 3), 130, dtype=np.uint8)
        tx, ty, tw, th = 52, 49, 53, 36
        g_base = cv2.resize(DIGITS[base_digit], (18, 24), interpolation=cv2.INTER_LINEAR) > 127
        frame[ty + 5:ty + 29, tx + 16:tx + 34][g_base] = (255, 255, 255)
        if extra_v is not None:
            orange_core = np.array([50, 175, 250], dtype=np.uint8)
            frame[ty + 15:ty + 18, tx + 38:tx + 48] = orange_core
            frame[ty + 12:ty + 22, tx + 42:tx + 45] = orange_core
            eh, ew = extra_v.shape
            patch_hsv = np.zeros((eh, ew, 3), dtype=np.uint8)
            patch_hsv[:, :, 0] = 18
            nz = extra_v > 0
            patch_hsv[:, :, 1] = np.where(nz, 195, 0)
            patch_hsv[0, :, 1] = np.where(nz[0], 110, 0)
            patch_hsv[-1, :, 1] = np.where(nz[-1], 110, 0)
            patch_hsv[:, :, 2] = extra_v
            patch_bgr = cv2.cvtColor(patch_hsv, cv2.COLOR_HSV2BGR)
            roi = frame[ty + 10:ty + 10 + eh, tx + 52:tx + 52 + ew]
            roi[nz] = patch_bgr[nz]
        regions = {"turn": (tx, ty, tw, th, 3, 1), "meter": (0, 0, 10, 10)}
        return frame, regions

    # Live 15x8 orange '3' intensity patch from W12 Vo.レッスン (`残りターン数 0 +3`) including
    # the dim 1px top/bottom anti-aliased halo rows (rows 0 and 14) that failed direct matching.
    live_three_v = np.array([
        [0, 0, 180, 181, 183, 190, 194, 0],
        [235, 246, 244, 233, 242, 252, 229, 191],
        [215, 222, 221, 226, 245, 245, 193, 0],
        [0, 0, 0, 219, 238, 215, 0, 0],
        [0, 0, 195, 245, 231, 0, 0, 0],
        [0, 190, 238, 239, 227, 211, 0, 0],
        [189, 221, 241, 237, 244, 249, 214, 0],
        [0, 0, 0, 0, 207, 254, 253, 219],
        [0, 0, 0, 0, 0, 216, 250, 243],
        [0, 0, 0, 0, 0, 196, 238, 240],
        [0, 0, 0, 0, 0, 213, 243, 232],
        [0, 0, 0, 0, 190, 242, 243, 209],
        [207, 222, 221, 218, 239, 255, 227, 0],
        [234, 243, 254, 254, 234, 201, 0, 0],
        [183, 187, 189, 185, 0, 0, 0, 0],
    ], dtype=np.uint8)
    frame_0p3, regions = render_halo_pill("0", live_three_v)
    assert _lesson_extra_turns(frame_0p3, regions) == 3
    assert lesson_turn_extra(frame_0p3, regions, 0) == (1, 3)
    assert lesson_turn_extra(frame_0p3, regions, None) == (1, 3)
    assert lesson_turn(frame_0p3, regions, 0) == 1

    # Scheduled turn `1 +3` keeps scheduled countdown `(1, 0)` while `_lesson_extra_turns == 3`.
    frame_1p3, regions_1 = render_halo_pill("1", live_three_v)
    assert _lesson_extra_turns(frame_1p3, regions_1) == 3
    assert lesson_turn_extra(frame_1p3, regions_1, 1) == (1, 0)

    # Exam regions without `meter` ignore orange pixels.
    assert _lesson_extra_turns(frame_0p3, {"turn": regions["turn"]}) == 0
    assert lesson_turn_extra(frame_0p3, {"turn": regions["turn"]}, 0) == (0, 0)

    # Fail-closed: plain `0` without `+N` stays `(0, 0)`.
    frame_0, regions_0 = render_halo_pill("0", None)
    assert _lesson_extra_turns(frame_0, regions_0) == 0
    assert lesson_turn_extra(frame_0, regions_0, 0) == (0, 0)

    # Fail-closed: halo-bordered non-digit blobs (solid block / second '+') must still return 0.
    solid_halo = np.full((15, 8), 240, dtype=np.uint8)
    solid_halo[0, :] = 185
    solid_halo[-1, :] = 185
    frame_solid, regions_solid = render_halo_pill("0", solid_halo)
    assert _lesson_extra_turns(frame_solid, regions_solid) == 0
    assert lesson_turn_extra(frame_solid, regions_solid, 0) == (0, 0)

    second_plus = np.zeros((13, 8), dtype=np.uint8)
    second_plus[5:8, :] = 240
    second_plus[1:-1, 3:5] = 240
    second_plus[0, 3:5] = 185
    second_plus[-1, 3:5] = 185
    frame_pp, regions_pp = render_halo_pill("0", second_plus)
    assert _lesson_extra_turns(frame_pp, regions_pp) == 0
    assert lesson_turn_extra(frame_pp, regions_pp, 0) == (0, 0)


def test_wave77c_read_hud_on_live_paused_extra_turns_frame(tmp_path, monkeypatch):
    """Wave 77C live-frame replay: W12 Vo.レッスン T9 (`残りターン数 0 +3`) parses turns_left=1,
    lesson_extra_turns=3, score=143, hp=33, genki=138, and exact 3-card hand."""
    from pathlib import Path
    from gk.agent.lesson_hud import _lesson_extra_turns

    src_jpg = Path("/tmp/live_paused21.jpg")
    if not src_jpg.is_file():
        pytest.skip("live paused21 frame unavailable")
    iso_jpg = tmp_path / src_jpg.name
    iso_jpg.write_bytes(src_jpg.read_bytes())
    frame = cv2.imread(str(iso_jpg))
    assert frame is not None

    regs = lesson_boxes(frame)
    assert regs and _lesson_extra_turns(frame, regs) == 3

    _, top, _, height = regs["hand"][:4]
    title_y = top + 0.55 * height
    cards = ["成長痛+", "止められない想い", "距離感の基本"]

    async def fake_ocr(r, f, r_map):
        return {
            "turn": [{"text": "0", "box": r_map["turn"][:4]}],
            "hp": [{"text": "33", "box": r_map["hp"][:4]}],
            "genki": [{"text": "138", "box": r_map["genki"][:4]}],
            "meter": [{"text": "12", "box": r_map["meter"][:4]}],
            "goal": [{"text": "CLEARまで", "box": r_map["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": r_map["skip"][:4]}],
            "hand": [
                {"text": cards[0], "box": (60.0, title_y - 10, 95.0, 22.0)},
                {"text": cards[1], "box": (210.0, title_y - 10, 125.0, 22.0)},
                {"text": cards[2], "box": (385.0, title_y - 10, 95.0, 22.0)},
            ],
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 155, "perfect_score": 330},
        service=SimpleNamespace(reader=None),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["turns_left"] == 1
    assert hud["lesson_extra_turns"] == 3
    assert hud["score"] == 143
    assert hud["hp"] == 33
    assert hud["genki"] == 138
    assert hud["exact_slots"] is True
    assert hud["select"] is False and hud["skip"] is True
    assert [n for n, _ in hud["hand"]] == cards


def test_wave77d_chroma_subsampled_plus_two_and_fail_closed():
    """Wave 77D (W12 Vo.レッスン `hud-010.jpg` / `0 +2`): 4:2:0 chroma subsampling can bleed orange
    saturation into the interior hollow of `+2` while leaving the bottom fringe above S>100. Per-pixel
    S*V core thresholding must still recover `_lesson_extra_turns == 2` and `lesson_turn_extra == (1, 2)`
    while non-digit blobs remain fail-closed."""
    from gk.agent.cards import DIGITS
    from gk.agent.lesson_hud import _lesson_extra_turns, lesson_turn_extra

    frame = np.full((120, 180, 3), 130, dtype=np.uint8)
    tx, ty, tw, th = 52, 49, 53, 36
    g_zero = cv2.resize(DIGITS["0"], (18, 24), interpolation=cv2.INTER_LINEAR) > 127
    frame[ty + 5:ty + 29, tx + 16:tx + 34][g_zero] = (255, 255, 255)
    orange_core = np.array([50, 175, 250], dtype=np.uint8)
    frame[ty + 15:ty + 18, tx + 39:tx + 47] = orange_core
    frame[ty + 13:ty + 22, tx + 42:tx + 45] = orange_core

    # Exact 14x8 HSV saturation/value patch from live evidence `hud-010.jpg` (`残りターン数 0 +2`).
    sat_two = np.array([
        [95, 129, 148, 159, 158, 143, 116, 84],
        [126, 155, 161, 165, 165, 157, 148, 117],
        [146, 157, 123, 110, 112, 127, 163, 146],
        [134, 132, 81, 53, 69, 115, 168, 162],
        [77, 70, 23, 12, 55, 112, 166, 159],
        [23, 22, 17, 12, 86, 122, 161, 146],
        [21, 19, 12, 50, 124, 146, 156, 128],
        [37, 12, 41, 97, 146, 157, 130, 100],
        [22, 42, 112, 142, 160, 146, 85, 30],
        [27, 87, 143, 162, 155, 137, 70, 4],
        [89, 127, 158, 163, 144, 126, 78, 32],
        [114, 148, 167, 163, 132, 108, 92, 67],
        [132, 154, 158, 154, 143, 137, 135, 106],
        [118, 132, 125, 124, 124, 128, 129, 102],
    ], dtype=np.uint8)
    val_two = np.array([
        [167, 204, 223, 228, 229, 221, 196, 158],
        [211, 230, 229, 225, 227, 229, 226, 203],
        [229, 232, 201, 174, 177, 205, 233, 224],
        [221, 219, 164, 134, 141, 179, 237, 230],
        [181, 178, 133, 131, 134, 178, 232, 229],
        [134, 128, 134, 129, 146, 197, 231, 223],
        [135, 136, 131, 137, 197, 232, 227, 205],
        [143, 131, 138, 173, 224, 234, 216, 166],
        [139, 133, 178, 218, 233, 219, 174, 128],
        [130, 168, 214, 233, 228, 190, 139, 130],
        [167, 211, 238, 233, 198, 156, 140, 135],
        [206, 227, 235, 227, 209, 192, 193, 171],
        [222, 227, 229, 227, 226, 221, 218, 205],
        [197, 199, 196, 195, 197, 199, 198, 187],
    ], dtype=np.uint8)
    patch_hsv = np.stack([np.full_like(sat_two, 18), sat_two, val_two], axis=-1)
    frame[ty + 11:ty + 25, tx + 52:tx + 60] = cv2.cvtColor(patch_hsv, cv2.COLOR_HSV2BGR)
    regions = {"turn": (tx, ty, tw, th, 3, 1), "meter": (0, 0, 10, 10)}
    assert _lesson_extra_turns(frame, regions) == 2
    assert lesson_turn_extra(frame, regions, 0) == (1, 2)
    assert lesson_turn_extra(frame, regions, None) == (1, 2)

    # Fail-closed: a solid high-saturation orange rectangle still returns 0.
    solid_hsv = np.stack([np.full_like(sat_two, 18), np.full_like(sat_two, 165), np.full_like(val_two, 230)], axis=-1)
    frame_bad = frame.copy()
    frame_bad[ty + 11:ty + 25, tx + 52:tx + 60] = cv2.cvtColor(solid_hsv, cv2.COLOR_HSV2BGR)
    assert _lesson_extra_turns(frame_bad, regions) == 0
    assert lesson_turn_extra(frame_bad, regions, 0) == (0, 0)


def test_wave77d_read_hud_on_live_paused22_plus_two_frame(tmp_path, monkeypatch):
    """Wave 77D live-frame replay: W12 Vo.レッスン (`残りターン数 0 +2`) parses turns_left=1,
    lesson_extra_turns=2, score=189, hp=33, genki=208, and exact 3-card hand."""
    from pathlib import Path
    from gk.agent.lesson_hud import _lesson_extra_turns

    src_jpg = Path("/tmp/live_paused22.jpg")
    if not src_jpg.is_file():
        pytest.skip("live paused22 frame unavailable")
    iso_jpg = tmp_path / src_jpg.name
    iso_jpg.write_bytes(src_jpg.read_bytes())
    frame = cv2.imread(str(iso_jpg))
    assert frame is not None

    regs = lesson_boxes(frame)
    assert regs and _lesson_extra_turns(frame, regs) == 2

    _, top, _, height = regs["hand"][:4]
    title_y = top + 0.55 * height
    cards = ["眠気", "届いて！+", "ラブリーウインク"]

    async def fake_ocr(r, f, r_map):
        return {
            "turn": [{"text": "0", "box": r_map["turn"][:4]}],
            "hp": [{"text": "33", "box": r_map["hp"][:4]}],
            "genki": [{"text": "208", "box": r_map["genki"][:4]}],
            "meter": [{"text": "1", "box": r_map["meter"][:4]}],
            "goal": [{"text": "CLEARまで", "box": r_map["goal"][:4]}],
            "icon": [],
            "before": [],
            "cleared": [],
            "skip": [{"text": "SKIP", "box": r_map["skip"][:4]}],
            "hand": [
                {"text": cards[0], "box": (60.0, title_y - 10, 95.0, 22.0)},
                {"text": cards[1], "box": (210.0, title_y - 10, 110.0, 22.0)},
                {"text": cards[2], "box": (385.0, title_y - 10, 120.0, 22.0)},
            ],
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 190, "perfect_score": 400},
        service=SimpleNamespace(reader=None),
    )
    hud = asyncio.run(road.read_hud(r, cards))
    assert hud["turns_left"] == 1
    assert hud["lesson_extra_turns"] == 2
    assert hud["score"] == 189
    assert hud["hp"] == 33
    assert hud["genki"] == 208
    assert hud["exact_slots"] is True
    assert hud["select"] is False and hud["skip"] is True
    assert [n for n, _ in hud["hand"]] == cards
