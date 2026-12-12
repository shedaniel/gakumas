"""Payment decisions require the exact training card, effect and P arithmetic."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import produce as p, training_debit as debit

ROOT = Path(__file__).resolve().parents[3]


def context():
    state = p.ProduceState(run_id="sample", idol="葛城リーリヤ【Agitato】", plan="センス")
    state.campaign_origin = "sample"
    state.final_visit_confirmed = True
    state.week = state.total_weeks - 1
    state.deck = ["楽観的+", "楽観的+"]
    state.p_points = 270
    state.tokubetsu_target_card = "楽観的+"
    state.tokubetsu_target_option = "パラメータ追加"
    state.tokubetsu_selected_slot = [4, 6]
    state.tokubetsu_pending_cost = 70
    step, = (x for x in p._training_steps("楽観的+", state) if x["option_label"] == "パラメータ追加")
    state.tokubetsu_pending_variant = step["record"]
    return state


@pytest.fixture
def payment(monkeypatch):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-debit.json").read_text())
    view = p._as_view({"elements": [dict(row, box=row["box_xywh"], tile_class="card", **{"class":"card"})
                                 for row in rows], "ts": 120})
    monkeypatch.setattr(debit.training, "tile_evidence", lambda *_: (True, False))
    st = context()
    assert debit.verify(view, st, debit.quoted_step(st), object())
    return st, view


@pytest.mark.parametrize(("found","changed"), [
    ("-70", "-80"), ("70", "90"), ("200", "220"), ("270", "280"), ("パラメータ+6", "パラメータ+5"),
    ("楽観的+", "楽観的"), ("楽観的", "静かな意志"), ("メキャンセル", "次へ"), ("実行する", "購入"),
    ("カスタマイズ実行確認", ""), ("パラメータ追加", "集中追加")])
def test_mismatch_blocks(payment, found, changed):
    st, view = payment
    view.elements = [replace(el, text=changed) if el.text == found else el for el in view.elements]
    assert debit.verify(view, st, debit.quoted_step(st), object()) is None


@pytest.mark.parametrize(("name","value"),[("campaign_origin",""),("final_visit_confirmed",False),
                                            ("tokubetsu_selected_slot",None),("p_points",255),
                                            ("tokubetsu_pending_cost",90),("week",9)])
def test_checkpoint_required(payment, name, value):
    st, view = payment
    step = debit.quoted_step(st)
    setattr(st, name, value)
    assert debit.verify(view, st, step, object()) is None


def test_authorization_is_single_use_even_on_failure(payment):
    st, view = payment
    def request():
        run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()))
        return asyncio.run(debit.plan(run, view, st, {"parsed":{}}))["planned_tap"]
    assert request() is None
    match = debit.verify(view, st, debit.quoted_step(st), object())
    st.training_authorization = (view.ts-1, match.centre)
    assert request() is None and st.training_authorization is None
    st.training_authorization = (view.ts, match.centre)
    assert request()["label"] == "実行する"
    assert request() is None
    assert st.p_points == 270 and not st.custom_cards


def test_original_frame_without_mock():
    path = ROOT / "data/produce/reviews/20261212-w17debit.json"
    if not path.exists() or not path.with_suffix(".jpg").exists():
        pytest.skip("local W17 capture")
    st = context()
    view = p._as_view(json.loads(path.read_text())["payload"])
    result = debit.verify(view, st, debit.quoted_step(st), cv2.imread(str(path.with_suffix(".jpg"))))
    assert result and result.text == "実行する"


@pytest.mark.parametrize("case", ["changed_leader", "same_read", "consumed", "stale", "different_budget", "good"])
def test_immediate_selection_rechecked_before_debit(payment, monkeypatch, case):
    st, view = payment
    step = debit.quoted_step(st)
    second = replace(view, ts=view.ts + int(case!="same_read"))
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", view.ts-(31 if case=="stale" else 1),
                                     250 if case=="different_budget" else 270)
    if case == "consumed":
        st.tokubetsu_pending_confirm = None
    monkeypatch.setattr(p, "_rank_training", lambda *_: None if case=="changed_leader" else (step, 1.0))
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=object()),
                          scene=lambda *_: asyncio.sleep(0, result=second))
    result = asyncio.run(debit.continue_review(run, st, view, 32))
    assert st.tokubetsu_pending_confirm is None
    assert bool(st.training_authorization) == (case == "good")
    payment = asyncio.run(debit.plan(run, result, st, {"parsed":{}}))
    assert payment["screen_info"]["cues"] == [debit.HEADER]
    assert bool(payment["planned_tap"]) == (case == "good")
    assert st.training_authorization is None


def test_only_proven_customization_slots_restore():
    st = context()
    st.custom_cards["楽観的+"] = debit.quoted_step(st)["record"]
    st.custom_card_slots["楽観的+"] = [4, 6]
    saved = st.to_dict()
    restored = p.ProduceState.from_dict(saved)
    assert "custom_card_slots" in p.campaign_state.DURABLE
    assert restored.custom_card_slots == {"楽観的+":[4,6]}
    assert restored.training_authorization is None
    saved["custom_card_slots"] = {"楽観的+":[4, None], "存在感+":[1,2]}
    assert not p.ProduceState.from_dict(saved).custom_card_slots
