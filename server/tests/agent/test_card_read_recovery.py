"""Offline checks of the changed-title → reread → rerank path. No game connection."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from gk.agent import battle_targets, exam_resume, road, trained_hand
from gk.agent.actions import Failed
from gk.agent.scene import El, View
from gk.exam import search, sim


def hand(*labels):
    frame = np.zeros((240, 160, 3), np.uint8)
    return dict(frame=frame, turns_left=7, hp=17, genki=10, type="vi", mult=1982, score=5874,
                hand=[(n, (i+.5)*frame.shape[1]/len(labels)) for i,n in enumerate(labels)],
                skip=True, hand_partial=False, select=False)


def runner(frame):
    return SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock(), tap=AsyncMock(),
                           step=AsyncMock(), service=SimpleNamespace(reader=lambda f: {"elements":[]}))


@pytest.mark.parametrize("change,expected", [
    ("stable","exclude"), ("upgrade","replan"), ("new_card","replan"), ("turn","replan"),
    ("later_score","replan"), ("terminal","replan"),
])
def test_independent_stable_hud_recovery(monkeypatch,change,expected):
    before = hand("眠気","思考の基本","楽観的")
    after = dict(stable=before, upgrade=hand("眠気","思考の基本+","楽観的"),
                 new_card=hand("眠気","ひと呼吸","楽観的"),
                 turn=dict(before,turns_left=6), later_score=dict(before,score=6020),terminal=None)[change]
    run = runner(before["frame"])
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=after))
    monkeypatch.setattr(battle_targets,"tooltip",lambda _: None)
    monkeypatch.setattr(battle_targets,"selected_card",lambda *_: None)
    result = asyncio.run(road.reconsider_exam_lift(run,[],before,before["hand"][1][1]))
    assert result == expected
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


@pytest.mark.parametrize("matches", [True,False])
def test_unreadable_preview_dismisses_only_the_anchored_card(monkeypatch,matches):
    before = hand("眠気","ひと呼吸")
    run = runner(before["frame"])
    x = before["hand"][1][1]
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=before))
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=before))
    monkeypatch.setattr(road,"_deselect_lift",AsyncMock())
    monkeypatch.setattr(battle_targets,"tooltip",lambda _: (1,2,10,15))
    monkeypatch.setattr(battle_targets,"selected_card",lambda f,at: (x,0) if matches and at == x else None)
    result = asyncio.run(road.reconsider_exam_lift(run,[],before,x))
    assert result == ("exclude" if matches else None)
    assert road._deselect_lift.await_count == int(matches)
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


def test_exact_temporary_upgrade_corrects_only_the_observed_slot(monkeypatch):
    before=hand("眠気","思考の基本","楽観的")
    run=runner(before["frame"])
    name,x=before["hand"][1]
    enhanced=name+"+"
    deck=[n for n,_ in before["hand"]]
    slots=[]
    anchor=(before["frame"].shape[1]/2, before["frame"].shape[0]/3)
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("unknown",enhanced)))
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=dict(before,deselect=anchor,select=True)))
    monkeypatch.setattr(road,"nap",AsyncMock())
    monkeypatch.setattr(exam_resume,"preview",lambda *_: (enhanced,x))
    monkeypatch.setattr(battle_targets,"selected_card",lambda f,pos:(pos,0))
    _,verdict,title=asyncio.run(road._checked_selection(run,x,name,deck,deck,slots,[],before,deck))
    assert (verdict,title)==("replan",enhanced)
    assert [n for n,_ in road.apply_verified_slots(before["hand"],slots)] == ["眠気",enhanced,"楽観的"]
    assert deck == ["眠気",name,"楽観的"]
    run.poke.assert_awaited_once_with(*anchor)
    run.tap.assert_not_awaited()


def test_exclusion_retains_another_legal_card_and_only_then_ranks_skip():
    cards=[SimpleNamespace(name=n) for n in ("眠気","思考の基本","楽観的","ひと呼吸")]
    state=SimpleNamespace(cards=cards)
    ranked=search.Stats({i:(100-i,3) for i in range(len(cards))})
    ranked[sim.REST]=(0,1)
    ranked.value={i:m[0] for i,m in ranked.items()}
    refused={c.name:"unverified" for c in cards[:-1]}
    road.drop_refused(state,ranked,refused)
    assert search.best(ranked)==3
    road.drop_refused(state,ranked,{cards[-1].name:"unverified"})
    assert search.best(ranked)==sim.REST


@pytest.mark.parametrize("state",["enabled","dim","ambiguous","dialog"])
def test_fallback_skip_needs_one_live_enabled_control(state):
    skip=El("button",(.1,.2,.1,.07),"SKIP","dim" if state=="dim" else "secondary")
    controls=[skip]
    if state=="ambiguous":
        controls.append(skip)
    if state=="dialog":
        controls.append(El("dialog",skip.box,"confirm"))
    run=SimpleNamespace(_scene=AsyncMock(return_value=View(controls,2.0)),tap=AsyncMock())
    if state=="enabled":
        asyncio.run(road.tap_battle_skip(run))
        assert run.tap.await_args.args[0] is skip
    else:
        with pytest.raises(Failed):
            asyncio.run(road.tap_battle_skip(run))
        run.tap.assert_not_awaited()


def test_mixed_title_disagreement_is_recoverable_without_confirmation(monkeypatch):
    before=hand("楽観的+","思考の基本")
    run=runner(before["frame"])
    name,x=before["hand"][0]
    state=SimpleNamespace(hand=[0,1],cards=[SimpleNamespace(name=n) for n,_ in before["hand"]])
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("wrong","ひと呼吸+")))
    monkeypatch.setattr(battle_targets,"tooltip",lambda _:None)
    with pytest.raises(trained_hand.CardReadMismatch) as mismatch:
        asyncio.run(trained_hand.identify(run,state,before,before["hand"],[name],{name:{}}))
    assert mismatch.value.name == name and mismatch.value.x == x
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()


def archive(stamp):
    import cv2
    import json
    from gk.config import CONFIG

    path=next((CONFIG.data/"road/traces").glob(f"*-produce-final-*.lift-{stamp}.json"),None)
    if not path or not path.with_suffix(".jpg").is_file():
        pytest.skip("requires saved final card preview")
    return json.loads(path.read_text()),cv2.imread(str(path.with_suffix(".jpg")))


@pytest.mark.parametrize("stamp", ["1797101906590113385","1797104694181402706"])
def test_recorded_upgrade_corrects_before_any_play(monkeypatch,stamp):
    reading,frame=archive(stamp)
    run=runner(frame)
    run.service.reader=lambda f:reading["scene"]
    target=reading["meant"]
    x=reading["slot_x"]
    deck=[target]
    before=dict(hand=[(target,x)],skip=True,turns_left=7)
    slots=[]
    anchor=(frame.shape[1]/2,frame.shape[0]/3)
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=("unknown",target+"+")))
    monkeypatch.setattr(road,"read_hud",AsyncMock(return_value=dict(before,frame=frame,select=True,deselect=anchor)))
    monkeypatch.setattr(road,"nap",AsyncMock())
    _,verdict,title=asyncio.run(road._checked_selection(run,x,target,deck,deck,slots,[],before,deck))
    assert (verdict,title)==("replan",target+"+")
    assert road.apply_verified_slots(before["hand"],slots)==[(title,x)]
    assert deck==[target]
    run.poke.assert_awaited_once_with(*anchor)
    run.tap.assert_not_awaited()


def test_recorded_ambiguous_lift_can_be_dismissed_once_and_reranked(monkeypatch):
    reading,frame=archive("1797102137886996416")
    run=runner(frame)
    before=hand("眠気",reading["meant"],"楽観的")
    newer=hand("眠気",reading["meant"]+"+","楽観的")
    monkeypatch.setattr(road,"observe_late_hud",AsyncMock(return_value=newer))
    monkeypatch.setattr(road,"_deselect_lift",AsyncMock())
    result=asyncio.run(road.reconsider_exam_lift(run,[],before,reading["slot_x"]))
    assert result=="replan"
    road._deselect_lift.assert_awaited_once_with(run)
    run.tap.assert_not_awaited()
    run.poke.assert_not_awaited()
