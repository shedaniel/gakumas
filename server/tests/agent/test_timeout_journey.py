"""Stitched timeout recoveries using archived HUDs, lift receipts and observed next hands.

Use an inert transport. Full-modal motion was not recorded. A retained lift or
drink confirmation substitutes for that transport only, never for the next HUD.
"""
import asyncio
import json
import random
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import road
from gk.config import CONFIG
from gk.exam import resolve, sim, traces
from test_late_hud import host, replay


CASES = [
    ("105104-t5", 1797072730, 5, "大胆不敵+"),
    ("reopen-w10t2", 1797087333, 2, "スリリング+"),
    ("reopen-w10t4dial", 1797087333, 4, "ひと呼吸"),
    ("w14t2", 1797093340, 2, "drink:初星ホエイプロテイン"),
    ("w18t11", 1797101489, 11, "大胆不敵+"),
]


@pytest.mark.parametrize("key,stamp,turn,expected",CASES,ids=[r[0] for r in CASES])
def test_five_timeouts_to_recorded_action_and_visible_effect(monkeypatch,tmp_path,key,stamp,turn,expected):
    view, hud = replay(key)
    other, second = replay("w18t11b") if key=="w18t11" else (view,dict(hud))
    path = next((CONFIG.data/"road/traces").glob(f"*-{stamp}.jsonl"),None)
    if not path:
        pytest.skip("requires recorded battle trace")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, marks = traces.read_file(path)
    i = next(i for i,row in enumerate(rows) if row["turn"] == turn and row["play"] == expected)
    assert any(mark["kind"]=="resume" and mark["at"]==i and mark["turn"]==turn for mark in marks)
    row = rows[i]
    assert view.ts <= row["t"] and row["turns_left"] == hud["turns_left"]
    assert row["hand"] == [n for n,_ in hud["hand"]]
    assert all(row["hud"][k]==hud[k] for k in ("hp","score","genki"))
    run = host(monkeypatch,[replace(view,ts=0),view,view,other],[dict(hud,hand=[]),hud,second])
    run.frame = lambda: asyncio.sleep(0,result=hud["frame"])
    run.service = SimpleNamespace(cfg=SimpleNamespace(logs=tmp_path,data=CONFIG.data))
    got = asyncio.run(road.wait_ready(run, cfg["deck"],timeout=0))
    assert road.same_battle_decision(got, hud)
    # Reconstruct prior battle effects using no subsequent choices or next HUD.
    state = traces.run(rows[:i+1],cfg,follow=True,upto=i)[-1]["state"]
    assert (state.score,state.stamina,state.genki)==(got["score"],got["hp"],got["genki"])
    mirror = road.Mirror.__new__(road.Mirror)
    mirror.s, mirror.rng = state, random.Random(stamp)
    names = [n for n,_ in got["hand"]]
    assert [state.cards[j].name for j in state.hand]==names
    actions = []
    if row["play"].startswith("drink:"):
        # The physical drink row shrank after the prior use. Identify its
        # current slot from the saved image, then check the original receipt.
        icons,complete=road.battle_drink_read(got,got,CONFIG.data/"zukan")
        assert complete and [n for _,n,_ in icons]==row["drink_slots"]
        state.drinks=road.resolve_drinks(row["drink_slots"])
        action=sim.drink_action(row["drink_slot"])
        assert road.action_name(state,action)==row["ranked"][0][0]==expected
        before=state.plays_left
        monkeypatch.setattr(road,"use_drink",AsyncMock(return_value=True))
        run._scene = AsyncMock(return_value=replace(view,ts=float("inf")))
        # No post-use toolbar image survived. Supply its detector receipt from
        # the closing inventory, retaining the real pre-use image checks.
        assert not any(r["play"].startswith("drink:") for r in rows[i+1:])
        remaining = marks[-1]["remaining_drinks"]
        post = object()
        read_icons, complete_bar = road.read_battle_drinks, road.complete_drink_bar
        monkeypatch.setattr(road, "read_battle_drinks", lambda frame, **kw:
                            [(j, n, None) for j, n in enumerate(remaining)] if frame is post
                            else read_icons(frame, **kw))
        monkeypatch.setattr(road, "complete_drink_bar", lambda frame, hits:
                            frame is post or complete_bar(frame, hits))
        monkeypatch.setattr(road, "read_hud", AsyncMock(side_effect=[got, dict(got, frame=post)]))
        assert asyncio.run(road.play_ranked_drink(run,mirror,action,{action:(1,1)},got,names,None))
        road.use_drink.assert_awaited_once()
        assert road.use_drink.await_args.kwargs["coord"]==icons[row["drink_slot"]][2]
        actions.append(expected)
        state=mirror.s
        i+=1
        row=rows[i]
        assert len(mirror.remaining_drinks())==len(icons)-1
        assert state.plays_left==before+1==row["sim_before"]["plays_left"]
        assert row["turn"]==turn and row["hand"]==names
    # Use the recorded policy ordering; no search or external input.
    legal={road.action_name(state,j):j for j in sim.legal_actions(state)}
    choice=next(n for n,*_ in row["ranked"] if n in legal)
    assert choice==row["play"]
    action=legal[choice]
    x=road._playable_card_x(state,action,got["hand"],row.get("hand_instances"))
    (recorded_x,title,verdict),=row["lifts"]
    assert abs(x-recorded_x)<.05*got["frame"].shape[1] and verdict=="ok"
    if resolve.card_key(title)!=resolve.card_key(choice):
        assert title == choice+"+" and choice.endswith("+") and any(e.text==title for e in view.elements)
    verdict=road.lift_verdict(title,choice,sorted(sim.load_cards()))
    assert verdict=="ok"
    monkeypatch.setattr(road,"select_card",AsyncMock(return_value=(verdict,title)))
    _,result,_=asyncio.run(road._checked_selection(run,x,choice,names,cfg["deck"],[],[],got,names))
    assert result=="ok"
    road.select_card.assert_awaited_once()
    actions.append(choice)
    sim.apply(state,action,mirror.rng)
    nxt=rows[i+1]
    assert nxt["t"]>row["t"] and nxt.get("prev_landed") is not False
    observed=dict(nxt["hud"],hand=[(n,None) for n in nxt["hand"]],turns_left=nxt["turns_left"],
                  select=False,skip=True,frame=None)
    # The subsequent HUD is a trace observation. Repeat it to model the
    # independent stability reads because no intervening video was retained.
    monkeypatch.setattr(road,"read_hud",AsyncMock(side_effect=[observed,dict(observed)]))
    monkeypatch.setattr(road,"_skip_visible",lambda *_:False)
    monkeypatch.setattr(road,"skip_changes",AsyncMock())
    monkeypatch.setattr(road,"nap",AsyncMock())
    assert asyncio.run(road.landed(run,names,(names,got["turns_left"])))
    assert actions == ([expected,"楽観的+"] if key=="w14t2" else [expected])
    assert choice not in nxt["hand"] and state.score==observed["score"]
    assert state.stamina==observed["hp"]
    if key=="w14t2":
        # The temporary ++ cost is visible but the old mirror only knew +.
        assert observed["genki"]==got["genki"]-1 and observed["turns_left"]==got["turns_left"]
    else:
        assert state.genki==observed["genki"]
    assert any(observed[k]!=got[k] for k in ("hp","genki","score","turns_left"))
