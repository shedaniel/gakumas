"""Payment decisions require the exact training card, effect and P arithmetic."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.config import CONFIG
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
    path = CONFIG.data / "produce/reviews/20261212-w17debit.json"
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


def level_one():
    st = context()
    name = st.tokubetsu_target_card
    record = st.tokubetsu_pending_variant
    slot = st.tokubetsu_selected_slot
    st.custom_cards[name] = record
    st.custom_card_slots[name] = list(slot)
    st.custom_receipts[name] = {"slot":list(slot),"variant":record,"copies":2}
    st.p_points = 200
    st.tokubetsu_target_option = None
    st.tokubetsu_pending_cost = None
    st.tokubetsu_pending_variant = None
    st.tokubetsu_customize_count = 1
    return st


@pytest.mark.parametrize("invalid",["name","debit","variant","wrong_action","repeated",None])
def test_completion_uses_attested_debit_only(invalid):
    st = level_one()
    st.p_points = 270
    st.custom_receipts.clear()
    name = st.tokubetsu_target_card
    text = ("国民的アイドル+" if invalid=="name" else name)+"をカスタマイズしました"
    decision = {"kind":"confirm_customize" if invalid!="wrong_action" else "tap_customize",
                "target":name, "option":"パラメータ追加", "cost":70,
                "variant":st.custom_cards[name] if invalid!="variant" else {}}
    st.history = [{"recommendation":{"best":decision}, "week":17, "p_points":270,
                   "planned_tap":{"label":"実行する"}}]
    if invalid=="repeated":
        st.history.append({"planned_tap":{"label":text}})
    view = p._as_view({"elements":[{"kind":"text", "text":t} for t in
                                   (text, "270", "-70" if invalid!="debit" else "-80")]})
    reply = debit.collect(view,st)
    assert bool(reply["planned_tap"]) == (not invalid)
    assert st.p_points == (270 if invalid else 200)
    if not invalid:
        assert reply["planned_tap"]["label"] == text
        assert st.custom_receipts[name]["copies"] == 2
        assert p.ProduceState.from_dict(st.to_dict()).custom_receipts == st.custom_receipts


@pytest.mark.parametrize("invalid",["changed_fee","wrong_turn_count","lost_effect",None])
def test_cumulative_receipt(monkeypatch,invalid):
    rows = json.loads((ROOT / "crates/gk-produce/tests/fixtures/training-plus.json").read_text())
    changes = {"changed_fee":("40","80"),"wrong_turn_count":("好調5ターン","好調4ターン"),
               "lost_effect":("パラメータ+6","")}
    if invalid:
        before, after = changes[invalid]
        for row in rows:
            if row.get("text")==before:
                row["text"]=after
    view = p._as_view({"elements": [dict(row, box=row["box_xywh"], **{"class":"card"}) for row in rows], "ts":120})
    monkeypatch.setattr(debit.training,"tile_evidence",lambda *_:(True,False))
    st = level_one()
    step, = (x for x in p._training_steps("楽観的+",st) if x["option_label"]=="好調+")
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_cost = step["cost"]
    el = debit.verify(view, st, step, object())
    if invalid:
        assert el is None
        return
    assert el
    st.training_authorization = (view.ts,el.centre)
    request = asyncio.run(debit.plan(SimpleNamespace(frame=lambda:asyncio.sleep(0,result=object())),
                                     view,st,{"parsed":{}}))
    assert request["planned_tap"]["reason"] == "confirm verified training at 40P 楽観的+ 好調+ 0,1,1"


@pytest.mark.parametrize("positive",[True, False])
def test_repeat_ranks_only_one_changed_copy_against_keeping_current(monkeypatch, positive):
    st = level_one()
    cfg = dict(st.to_state_cfg(), custom={}, custom_instances={"0":{
        "name":"楽観的+", "record":st.custom_cards["楽観的+"], "slot":[4,6], "basis":"exchangeable"}})
    steps = p._training_steps("楽観的+", st)

    def rank(config,name,variants,**kw):
        assert name=="楽観的+" and not config.get("custom_instances") and not config.get("custom")
        assert config["deck"].count(name)==2
        assert variants[-1][0]=="keep_current"
        return [p.produce_pick.PickEval(label, 2000, gain, .8, .01)
                for (label,_),gain in zip(variants,[1200,1800,1400 if positive else 2200])]
    monkeypatch.setattr(p.produce_pick,"rank_customs",rank)
    audit={"ranked":[]}
    result=p._rank_training(cfg,"楽観的+",steps,audit,128)
    assert len(audit["ranked"])==2
    assert "win_rate_vs_base" not in audit["ranked"][0]
    if positive:
        assert result[0]["record"]["pick_counts"]==[0,1,1] and result[1]==400
    else:
        assert result is None


def retained():
    st = level_one()
    name = st.tokubetsu_target_card
    prior = next(step for step in p._training_steps(name,st) if step["option_label"]=="好調+")
    st.custom_cards[name] = prior["record"]
    st.custom_receipts[name]["variant"] = prior["record"]
    st.p_points = 160
    next_level = next(step for step in p._training_steps(name,st) if step["option_label"]=="好調+")
    st.tokubetsu_pending_variant = next_level["record"]
    st.tokubetsu_target_option = next_level["option_label"]
    st.tokubetsu_pending_cost = next_level["cost"]
    def action(kind, label, points, **fields):
        return {"week":17,"screen":"consult","planned_tap":{"label":label},"p_points":points,
                "recommendation":{"best":{"kind":kind,"target":name,"cost":40,**fields}}}
    st.prior_history=[
        action("confirm_customize","実行する",200,option="好調+",variant=prior["record"]),
        action("ack_custom_receipt",name+"をカスタマイズしました",160,balance=160),
        action("tap_customize_confirm","実行する",160,option="好調+",variant=next_level["record"],automatic_preview=True)]
    return st,next_level


@pytest.mark.parametrize("invalid",["different_slot","other_card","lost_ack","changed_effect","stale",
                                   "unsigned_unsupported","missing_flag","other_option","repeated",None])
def test_retained_preview_requires_verified_chain(monkeypatch,invalid):
    st,step=retained()
    rows=json.loads((ROOT/"crates/gk-produce/tests/fixtures/training-retained.json").read_text())
    view=p._as_view({"elements":[dict(row,box=row["box_xywh"],**{"class":"card"}) for row in rows],"ts":120})
    monkeypatch.setattr(debit.training,"tile_evidence",lambda *_:(True,False))
    monkeypatch.setattr(debit,"typed_guard",lambda:invalid!="unsigned_unsupported")
    if invalid=="different_slot":
        st.tokubetsu_selected_slot=[5,6]
    if invalid=="other_card":
        st.prior_history[1]["recommendation"]["best"]["target"]="存在感+"
    if invalid=="lost_ack":
        del st.prior_history[1]
    if invalid=="changed_effect":
        view.elements=[replace(e,text="好調5ターン") if e.text=="好調6ターン" else e for e in view.elements]
    if invalid=="stale":
        st.prior_history[0]["p_points"]=270
    if invalid=="missing_flag":
        st.prior_history[-1]["recommendation"]["best"].pop("automatic_preview")
    if invalid=="other_option":
        st.prior_history[0]["recommendation"]["best"]["option"]="集中+"
    if invalid=="repeated":
        st.history=[st.prior_history[-1]]
    el=debit.verify(view,st,step,object())
    if invalid:
        assert el is None
        return
    assert el and debit.automatic_preview(st)
    st.training_authorization=(view.ts,el.centre)
    request=asyncio.run(debit.plan(SimpleNamespace(frame=lambda:asyncio.sleep(0,result=object())),
                                   view,st,{"parsed":{}}))
    reason="confirm verified training at 40P 楽観的+ 好調+ 0,2,1"
    assert request["planned_tap"]["reason"]==reason
    assert st.training_execution==(view.ts,el.centre,reason)
    assert request["recommendation"]["best"]["automatic_preview"]
    assert "training_execution" not in st.to_dict()


def test_no_untyped_debit_even_at_verified_price(payment, monkeypatch):
    state, view = payment
    monkeypatch.setattr(debit, "typed_guard", lambda: False)
    assert debit.verify(view, state, debit.quoted_step(state), object()) is None


def test_catalog_wrap_preserves_observations(payment):
    state, view = payment
    line = view.find("パラメータ+6")
    x, y, w, h = line.box
    line.text = "パラメータ"
    suffix = replace(line, text="+6", box=(x, y+h/2, w, h))
    view.elements.insert(0, suffix)
    joined = debit.receipt_lines(view)
    assert any(e.text == "パラメータ+6" for e in joined.elements)
    assert line.text == "パラメータ" and suffix in view.elements
    suffix.text = "+999"
    assert suffix in debit.receipt_lines(view).elements
