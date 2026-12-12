import asyncio
from types import SimpleNamespace

import pytest

from gk.agent import card_change, produce
from gk.agent.scene import El, View


OLD = "ステップの基本"
NEW = "楽観的+"


def state():
    return produce.ProduceState(run_id="change", week=11, plan="センス", idol="葛城リーリヤ【Agitato】",
                                deck=[OLD, OLD, "思考の基本+"])


def view(*texts, ts=3):
    return View([El("text", (.2, .22+i*.08, .6, .03), t) for i, t in enumerate(texts)], ts)


def test_confirm_needs_same_preview_and_receipt_replaces_one_copy():
    st = state()
    scene = view(OLD, ts=2)
    btn = El("button", (.3, .85, .4, .1), "チェンジ", "primary")
    scene.elements.append(btn)
    rep = dict(recommendation=dict(action="confirm_change", change=OLD),
               planned_tap=dict(label=btn.text, point=list(btn.centre)), parsed=dict(selected_name=OLD))
    assert not card_change.confirmation(st, scene, rep)
    card_change.remember(st, view(ts=1), {"change": OLD})
    assert card_change.confirmation(st, scene, rep)
    # 091931 selected ステップの基本 then called the preview イメチェン.
    assert not card_change.confirmation(st, scene, dict(rep, parsed=dict(selected_name="イメチェン")))
    assert not card_change.confirmation(st, scene, dict(rep, parsed=dict(selected_name=OLD+"+")))
    card_change.remember(st, scene, rep["recommendation"])
    before = list(st.deck)
    triggers = dict(st.challenge_triggers)
    assert not card_change.receipt(st, view("にチェンジ", ts=2))
    assert st.deck == before
    line, record = card_change.receipt(st, view(NEW+"にチェンジしました！"))
    assert record["outgoing"] == OLD and record["replacement"] == NEW
    assert st.deck == [NEW, OLD, "思考の基本+"] and st.challenge_triggers == triggers
    assert not card_change.receipt(st, view(line.text, ts=4))


@pytest.mark.parametrize("texts", [("にチェンジ",), ("未確認にチェンジ",), ("楽観的", NEW, "にチェンジ"),
                                   ("別の札が楽観的にチェンジ",)])
def test_no_invented_card_from_an_unverified_receipt(texts):
    st = state()
    card_change.remember(st, view(ts=1), dict(action="confirm_change", change=OLD))
    assert not card_change.receipt(st, view(*texts))
    assert st.deck == state().deck


def test_controller_advances_by_change_line_after_verified_receipt():
    st = state()
    card_change.remember(st, view(ts=1), dict(action="confirm_change", change=OLD))
    v = view(NEW, "にチェンジしました！")
    r = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 1, produce.ProduceGuard()))
    assert r["screen"] == "popup_reward" and r["recommendation"]["replacement"] == NEW
    assert produce._anchored_tap(v, r["planned_tap"])
    assert st.deck == [NEW, OLD, "思考の基本+"]
