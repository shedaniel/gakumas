"""Unit and regression tests for trained_hand single-copy lift skipping and OCR timing spans."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np

from gk.agent import battle_targets, road, trained_hand
from gk.agent.timing import clock


def _master_record(effect_to: str = "パラメータ+6") -> dict:
    return {
        "source": "master",
        "picks": ["パラメータ追加"],
        "pick_counts": [0, 0, 1],
        "effects": [{"kind": "add", "to": effect_to, "after": "好調状態の場合、集中+1"}],
    }


def test_single_copy_verified_custom_skips_lift_targets():
    rec = _master_record()
    cfg = {
        "deck": ["楽観的+", "シュプレヒコール+", "アピールの基本"],
        "custom": {"シュプレヒコール+": rec},
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "pile_text"},
        },
    }
    # Full custom lookup still knows both cards (for training_suffix ++ recognition).
    assert set(trained_hand.mixed(cfg)) == {"楽観的+", "シュプレヒコール+"}
    # Neither single-copy verified card needs pre-rank lift disambiguation.
    assert trained_hand.lift_targets(cfg) == {}


def test_multi_copy_custom_card_still_requires_lift():
    rec = _master_record()
    cfg = {
        "deck": ["楽観的+", "楽観的+", "シュプレヒコール+", "アピールの基本"],
        "custom": {"シュプレヒコール+": rec},
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "exchangeable"},
        },
    }
    targets = trained_hand.lift_targets(cfg)
    assert set(targets) == {"楽観的+"}
    assert targets["楽観的+"] == rec


def test_unresolved_or_non_master_single_copy_fails_closed():
    rec = _master_record()
    cfg_unresolved_list = {
        "deck": ["楽観的+", "アピールの基本"],
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "exchangeable"},
        },
        "custom_unresolved": ["楽観的+"],
    }
    assert set(trained_hand.lift_targets(cfg_unresolved_list)) == {"楽観的+"}

    cfg_unresolved_flag = {
        "deck": ["楽観的+", "アピールの基本"],
        "custom_instances": {
            "0": {"name": "楽観的+", "record": dict(rec, unresolved=True), "slot": [1, 2], "basis": "exchangeable"},
        },
    }
    assert set(trained_hand.lift_targets(cfg_unresolved_flag)) == {"楽観的+"}


def test_current_slots_wraps_reader_in_ocr_span(monkeypatch):
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    seen_spans: list[str] = []

    def fake_reader(_f):
        seen_spans.append(clock(run).cur)
        return {"elements": []}

    async def fake_frame():
        return frame

    run = SimpleNamespace(frame=fake_frame, service=SimpleNamespace(reader=fake_reader))
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: None)
    monkeypatch.setattr(road, "visible_exam_slots", lambda _v, _f, hand, deck=None: hand)

    hud = {"hand": [("楽観的+", 120.0)], "frame": frame}
    out = asyncio.run(trained_hand.current_slots(run, hud, ["楽観的+"]))
    assert out["hand"] == [("楽観的+", 120.0)]
    assert seen_spans == ["ocr"]
    assert clock(run).counts["ocr"] == 1


def test_carried_proof_carries_multi_copy_identity_across_extra_play():
    hand = [("楽観的+", 100.0), ("眠気", 200.0)]
    hud = {"turns_left": 2, "score": 12000, "hp": 18, "genki": 6, "skip": True}
    proof = {"0": {"name": "楽観的+", "custom": True}}
    row = {
        "turns_left": 2,
        "hand": ["楽観的+", "存在感+", "眠気"],
        "hand_count": 3,
        "hand_partial": False,
        "play_slot": 1,
        "play": "存在感+",
        "hud": {"score": 11000},
        "hand_instances": proof,
        "sim_after": {"stamina": 18, "genki": 6, "plays_left": 1},
    }
    records = {"楽観的+": _master_record()}
    assert trained_hand.carried_proof(row, hud, hand, records) == proof
    # Does not carry if the played card itself was in records.
    assert trained_hand.carried_proof(row, hud, hand, {"楽観的+": _master_record(), "存在感+": _master_record()}) == {}
