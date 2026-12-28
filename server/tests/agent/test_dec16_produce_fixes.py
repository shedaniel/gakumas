"""Focused unit tests for Dec 16 live Produce fixes (W10-W18)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import actions, card_change, produce, produce_evidence, road, trained_hand, training_debit
from gk.agent.scene import El, View
from gk.exam import customs, sim

ROOT = Path(__file__).resolve().parents[3]


def _el(kind: str, text: str, box: tuple[float, float, float, float], state: str = "", tile_class: str = "") -> El:
    return El(kind=kind, box=box, text=text, state=state, tile_class=tile_class)


def test_completion_screen_requires_history_kanji():
    bare_produce = View(
        [
            _el("button", "プロデュース", (0.35, 0.76, 0.30, 0.08)),
            _el("button", "次へ", (0.35, 0.88, 0.30, 0.06), state="primary"),
        ],
        ts=1.0,
    )
    assert not actions._is_completion_screen(bare_produce)

    real_completion = View(
        [
            _el("button", "プロデュース履歴", (0.10, 0.80, 0.35, 0.06)),
            _el("button", "次へ", (0.55, 0.80, 0.35, 0.06), state="primary"),
        ],
        ts=1.0,
    )
    assert actions._is_completion_screen(real_completion)


def test_passive_card_change_receipt_is_anchor_derived_and_updates_deck():
    st = produce.ProduceState(run_id="r1", idol="葛城リーリヤ【Agitato】", plan="センス")
    st.week = 6
    st.deck = ["アピールの基本", "ポーズの基本", "表現の基本"]
    # Shifted vertically (e.g. Android SafeArea) — anchor order tile < label < dialogue still holds.
    view = View(
        [
            _el("tile", "静かな意志", (0.38, 0.25, 0.24, 0.14), tile_class="card"),
            _el("text", "静かな意志", (0.38, 0.43, 0.24, 0.04)),
            _el("text", "アピールの基本を静かな意志にチェンジしました", (0.10, 0.54, 0.80, 0.05)),
        ],
        ts=50.0,
    )
    got = card_change.passive_receipt(st, view)
    assert got is not None
    tap_el, rec = got
    assert tap_el.text == "アピールの基本を静かな意志にチェンジしました"
    assert rec["outgoing"] == "アピールの基本"
    assert rec["replacement"] == "静かな意志"
    assert st.deck[0] == "静かな意志"

    # Rejects when card label is above the tile (broken layout) or outgoing customized card has multiple copies.
    bad_layout = View(
        [
            _el("text", "静かな意志", (0.38, 0.18, 0.24, 0.04)),
            _el("tile", "静かな意志", (0.38, 0.25, 0.24, 0.14), tile_class="card"),
            _el("text", "アピールの基本を静かな意志にチェンジしました", (0.10, 0.54, 0.80, 0.05)),
        ],
        ts=51.0,
    )
    st.deck[0] = "アピールの基本"
    assert card_change.passive_receipt(st, bad_layout) is None

    st.custom_cards["アピールの基本"] = {"pick_counts": [1, 0, 0]}
    st.deck.append("アピールの基本")
    assert card_change.passive_receipt(st, view) is None

    # Single-copy exact-match customized card replaces cleanly and retires its custom metadata.
    st.deck.pop()
    got_custom = card_change.passive_receipt(st, view)
    assert got_custom is not None
    assert "アピールの基本" not in st.custom_cards


def test_produce_evidence_has_sensitive_exempts_anchored_exam_scoreboard_only():
    exam_hud = [
        {"kind": "text", "text": "1st", "box": [0.10, 0.09, 0.08, 0.03]},
        {"kind": "text", "text": "3rd", "box": [0.60, 0.09, 0.08, 0.03]},
        {"kind": "text", "text": "698802180814951", "box": [0.20, 0.11, 0.40, 0.03]},
        {"kind": "text", "text": "残りターン 5", "box": [0.05, 0.04, 0.20, 0.03]},
        {"kind": "text", "text": "ビジュアル 400%", "box": [0.35, 0.04, 0.30, 0.03]},
        {"kind": "button", "text": "SKIP", "box": [0.82, 0.62, 0.14, 0.05]},
    ]
    assert not produce_evidence.has_sensitive(exam_hud)

    # A 9+ digit string below SKIP (outside scoreboard strip) MUST still flag sensitive.
    leaked_id = [*exam_hud, {"kind": "text", "text": "123456789012", "box": [0.20, 0.75, 0.40, 0.03]}]
    assert produce_evidence.has_sensitive(leaked_id)

    # Real auth wording on a battle HUD MUST still flag sensitive.
    auth_leak = [*exam_hud, {"kind": "text", "text": "パスワード", "box": [0.20, 0.11, 0.30, 0.03]}]
    assert produce_evidence.has_sensitive(auth_leak)

    # Non-battle screen with 9+ digit number MUST still flag sensitive.
    non_battle = [{"kind": "text", "text": "698802180814951", "box": [0.20, 0.11, 0.40, 0.03]}]
    assert produce_evidence.has_sensitive(non_battle)


def test_training_debit_enrich_view_skips_2x_when_1x_already_matches(monkeypatch):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-debit.json").read_text())
    view = produce._as_view(
        {"elements": [dict(row, box=row["box_xywh"], tile_class="card", **{"class": "card"}) for row in rows], "ts": 120}
    )
    called = []

    async def fail_ocr(*_args, **_kwargs):
        called.append(True)
        raise AssertionError("2x preview OCR should not run when 1x preview already matches")

    monkeypatch.setattr(road, "ocr_regions", fail_ocr)
    run = SimpleNamespace(service=SimpleNamespace(reader=lambda _img: {}))
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    out = asyncio.run(training_debit.enrich_view(run, view, frame))
    assert out is view
    assert called == []


def test_training_debit_plan_cancels_unprovable_modal_safely(monkeypatch):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-debit.json").read_text())
    view = produce._as_view(
        {"elements": [dict(row, box=row["box_xywh"], tile_class="card", **{"class": "card"}) for row in rows], "ts": 120}
    )
    st = produce.ProduceState(run_id="sample", idol="葛城リーリヤ【Agitato】", plan="センス")
    st.campaign_origin = "sample"
    st.final_visit_confirmed = True
    st.week = st.total_weeks - 1
    st.deck = ["楽観的+", "楽観的+"]
    st.p_points = 270
    st.tokubetsu_target_card = "楽観的+"
    st.tokubetsu_target_option = "パラメータ追加"
    st.tokubetsu_selected_slot = [4, 6]
    st.tokubetsu_pending_cost = 70
    step, = (x for x in produce._training_steps("楽観的+", st) if x["option_label"] == "パラメータ追加")
    st.tokubetsu_pending_variant = step["record"]

    monkeypatch.setattr(training_debit.training, "tile_evidence", lambda *_: (True, False))
    monkeypatch.setattr(training_debit, "provable_step", lambda *_: False)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()))
    rep = asyncio.run(training_debit.plan(run, view, st, {"parsed": {}}))
    assert rep["recommendation"]["best"]["kind"] == "cancel_unprovable_training"
    assert rep["planned_tap"]["label"] == "メキャンセル"
    assert rep["planned_tap"]["allow_cancel"] is True


def test_trained_hand_battle_score_accepts_four_digit_and_embedded_parameter_gain():
    import re

    master = customs.master_customs()
    found = None
    for name, entry in master.items():
        for var in entry.get("variants") or ():
            rec = {
                "pick_counts": list(var["picks"]),
                "stamina": var.get("stamina"),
                "force_stamina": var.get("force_stamina"),
                "cost": var.get("cost"),
                "flags": list(var.get("flags") or ()),
                "effects": list(var.get("effects") or ()),
            }
            lines = customs.card_lines(name, rec)
            joined = "".join(lines)
            if trained_hand.battle_score(name, rec, joined) is not None:
                found = (name, rec, joined)
                break
        if found:
            break
    assert found is not None
    name, rec, joined = found
    boosted = re.sub(r"パラメータ\+\d+", "パラメータ+1024", joined, count=1)
    assert trained_hand.battle_score(name, rec, boosted) == 1024


def test_road_reconcile_refused_status_corroborates_unplayable_card():
    import random
    from gk.exam import rulelang

    card = rulelang.card_from_rule("トークタイム+", rulelang.card_db()["トークタイム+"])
    state = sim.new_state([card], [1.0] * 5, 20, random.Random(0), start=False)
    state.hand = [0]
    state.good = 2
    mirror = SimpleNamespace(s=state)
    st_obs = {"好調": {"turns": 0}}
    assert sim.playable(mirror.s, 0)
    changes = road._reconcile_refused_status(mirror, 0, st_obs)
    assert changes == ["好調 2→0"]
    assert mirror.s.good == 0
    assert st_obs["好調"]["corroborated"] is True
    assert not sim.playable(mirror.s, 0)
