"""Offline regression tests for tall 成長効果 tooltip detection, safe deselect, SELECT resume, and Logic lift OCR."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from gk.agent import battle_targets, exam_resume, road, trained_hand
from gk.agent.scene import El, View
from gk.config import CONFIG


def test_tooltip_detects_tall_growth_effect_panel_and_deselects_above():
    # Synthetic 540x960 frame with a tall 398x393 (h/w = 0.987) white 成長効果 preview panel at y=235.
    frame = np.full((960, 540, 3), 120, dtype=np.uint8)
    frame[235:628, 71:469] = (250, 250, 250)
    panel = battle_targets.tooltip(frame)
    assert panel == (71, 235, 398, 393)

    # Lesson deselect point must sit cleanly between top goal ring (~175) and panel top (235).
    des = road._stage_deselect(frame, hud_bottom=175, default_x=269, default_y=196, panel=panel)
    assert des == (270, 205)
    assert 175 < des[1] <= panel[1] - 20

    # Exam deselect point must also stay cleanly above the tall panel.
    exam_des = road._stage_deselect(frame, hud_bottom=138, default_x=270, default_y=205, panel=panel)
    assert 138 < exam_des[1] <= panel[1] - 20


def test_wait_ready_deselects_already_selected_lesson_card_on_resume(monkeypatch):
    pokes: list[tuple[int, int]] = []
    frame = np.full((960, 540, 3), 120, dtype=np.uint8)
    selected_hud = {
        "lesson_dial": True, "turns_left": 1, "score": None, "preview_left": 106, "before_left": None,
        "hp": None, "genki": None, "skip": True, "select": True, "deselect": (270, 205),
        "hand": [("おまもりミラクル+", 107.0), ("ファンサの基本+", 432.0)], "exact_slots": False, "frame": frame,
    }
    clean_hud = {
        "lesson_dial": True, "turns_left": 1, "score": 224, "hp": 37, "genki": 8,
        "skip": True, "select": False, "deselect": (270, 196),
        "hand": [("おまもりミラクル+", 107.0), ("星屑センセーション+", 270.0), ("ファンサの基本+", 432.0)],
        "exact_slots": True, "frame": frame,
    }
    reads = iter([selected_hud, clean_hud, clean_hud])

    async def fake_read_hud(_r, _names):
        return dict(next(reads))

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", lambda *_a: asyncio.sleep(0))
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)

    r = SimpleNamespace(
        road_lesson={"turns": 8, "clear_score": 155, "perfect_score": 330, "max_stamina": 45},
        road_produce=True,
        poke=lambda x, y: asyncio.sleep(0, result=pokes.append((x, y))),
    )
    hud = asyncio.run(road._wait_ready(r, [], timeout=10))
    assert pokes == [(270, 205)]
    assert hud["select"] is False
    assert hud["turns_left"] == 1
    assert hud["score"] == 224
    assert [n for n, _ in hud["hand"]] == ["おまもりミラクル+", "星屑センセーション+", "ファンサの基本+"]


def test_trained_hand_logic_pct_growth_stamina_reduction_and_growth_footer():
    minna_rec = {
        "source": "master",
        "effects": [{"kind": "value", "line": "好印象の120%分パラメータ上昇", "to": "好印象の200%分パラメータ上昇"}],
    }
    assert trained_hand.battle_pct_score(
        "みんな大好き+", minna_rec, "やる気消費2好印象の220%分パラメータ上昇スキルカード使用数追加+1"
    ) == 220
    # Must reject uncustomized 120% or equal 200% (handled by exact instances.matches).
    assert trained_hand.battle_pct_score(
        "みんな大好き+", minna_rec, "やる気消費2好印象の120%分パラメータ上昇スキルカード使用数追加+1"
    ) is None

    tome_rec = {
        "source": "master",
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
    }
    # Stamina cost reduced in battle (4 -> 3) while edited 好印象+8 matches literally.
    assert trained_hand.battle_reduced_stamina(
        "止められない想い+", tome_rec, "体力消費3やる気+4好印象+8スキルカード使用数追加+1"
    ) == 3
    # Must reject uncustomized 好印象+5 even with reduced stamina cost.
    assert trained_hand.battle_reduced_stamina(
        "止められない想い+", tome_rec, "体力消費3やる気+4好印象+5スキルカード使用数追加+1"
    ) is None
    # Must not bypass a card whose custom edit itself modifies 体力消費.
    cost_edit_rec = {
        "source": "master",
        "effects": [{"kind": "value", "line": "体力消費4", "to": "体力消費2"}],
    }
    assert trained_hand.battle_reduced_stamina(
        "止められない想い+", cost_edit_rec, "体力消費1やる気+4好印象+5スキルカード使用数追加+1"
    ) is None


def test_w14_saved_lift_artifacts_when_present():
    traces_dir = CONFIG.data / "road/traces"
    cfg_path = traces_dir / "葛城リーリヤ【白線】-produce-lesson-1797603909.config.json"
    if not cfg_path.is_file():
        return
    cfg = json.loads(cfg_path.read_text())
    mixed = trained_hand.mixed(cfg)
    deck = cfg["deck"]
    lifts = sorted(traces_dir.glob("*1797603909.lift-*.json"))
    assert len(lifts) == 3
    for p in lifts:
        d = json.loads(p.read_text())
        frame = cv2.imread(str(p.with_suffix(".jpg")))
        view = View.parse(d["scene"])
        panel = battle_targets.tooltip(frame)
        assert panel is not None, p.name
        name, sx = d["meant"], d["slot_x"]
        if name in mixed:
            assert trained_hand.preview_copy(frame, view, sx, name, mixed[name]) is True, p.name
        else:
            prev = exam_resume.preview(frame, view, deck)
            assert prev is not None and prev[0] == name, p.name
