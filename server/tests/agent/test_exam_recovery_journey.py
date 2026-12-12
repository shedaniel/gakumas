"""Replay the last retry hand through one verified play in the real controller loop."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import pytest

from gk.agent import battle_targets, road, trained_hand
from gk.agent.scene import View
from gk.config import CONFIG
from gk.exam import instances, search, sim, traces


def recorded(number):
    path = next((CONFIG.data/"produce/reviews").glob(f"*-retrytail-{number}-*.json"), None)
    if not path or not path.with_suffix(".jpg").exists():
        pytest.skip("requires archived W18 retry captures")
    return json.loads(path.read_text())["payload"], cv2.imread(str(path.with_suffix(".jpg")))


def test_conflicting_second_copy_leaves_all_zones_intact():
    plain, custom = object(), object()
    name = "楽観的+"
    cards = [SimpleNamespace(name=name, effect=v) for v in [plain, plain, custom]]
    s = SimpleNamespace(hand=[0,1], deck=[2], discard=[], mods=[None]*3, cards=cards, lib={name:cards[0]})
    with pytest.raises(ValueError):
        instances.align_hand(s, {str(i):dict(name=name,custom=True) for i in (0,1)})
    assert (s.hand, s.deck, s.discard) == ([0,1],[2],[])


def test_carry_needs_complete_evidence():
    hand = [("楽観的+",1), ("眠気",2)]
    hud = dict(turns_left=1, score=77125, hp=19, genki=9, skip=True)
    row = dict(turns_left=1,hand=["楽観的+","存在感+","眠気"],hand_count=3,hand_partial=False,
               play_slot=1,play="存在感+",hud={"score":63984},
               hand_instances={"0":{"name":"楽観的+","custom":False}},
               sim_after={"stamina":19,"genki":9,"plays_left":1})
    for bad in (dict(row,hud={"score":None}),dict(row,hand_count=None),
                dict(row,hand_instances={"0":None}),dict(row,turns_left=2)):
        assert trained_hand.carried_proof(bad,hud,hand,{"楽観的+":1}) == {}


@pytest.mark.parametrize("missing", [True, False], ids=["unreadable-copy","ordinary-copy"])
def test_retry_last_turn_reaches_next_verified_play(tmp_path,monkeypatch,missing):
    """Images and trace from the same retry. Inject a missing effect into one replay of the lift."""
    journey(tmp_path,monkeypatch,missing=missing)


def test_195427_deselection_resumes_to_verified_play(tmp_path,monkeypatch):
    """11369 precedes the stop; the same lifted card survives in 11370 and 11371.
    The old failing HUD output is missing. Withhold its anchor once on the actual
    held preview and join the recorded later continuation after one dismissal.
    """
    path, = (CONFIG.data/"produce/runs").glob("20261212-195427-*Agitato*.json")
    segment = json.loads(path.read_text())
    assert segment["status"] == "failed"
    before, held, settled = [recorded(n)[0]["ts"] for n in (11369,11370,11371)]
    assert segment["started_at"] < before < segment["updated_at"] < held < settled
    journey(tmp_path,monkeypatch,lost_stage=True)


def journey(tmp_path,monkeypatch,*,missing=False,lost_stage=False):
    plain, winner = "楽観的+", "天下無双"
    preview = 11370 if lost_stage else 11383
    opening = 11369 if lost_stage else 11409
    frames = {i:recorded(i) for i in (opening,preview,11407,11409,11410,11411,11412)}
    if lost_stage:
        frames[11371] = recorded(11371)
    if missing:
        raw = frames[11383][0]
        raw["elements"] = [e for e in raw["elements"] if e.get("text") != "集中+1"]
    path, = (CONFIG.data/"road/traces").glob("*-produce-final-1797104494.jsonl")
    cfg = json.loads(path.with_suffix(".config.json").read_text())
    rows = [r for line in path.read_text().splitlines() if (r:=json.loads(line)).get("turn")==12 and r.get("play")]
    first, after = rows[:2]
    assert first["play"] == winner and first["sim_after"]["score"] == after["hud"]["score"] == 53725
    (tmp_path/"zukan").mkdir()
    (tmp_path/"zukan/zukan.json").write_text('{"kinds":{"item":[]}}')
    (tmp_path/"road/stages").mkdir(parents=True)
    (tmp_path/"road/traces").mkdir()
    (tmp_path/"logs").mkdir()
    # Replay the exact preceding decisions to recover ongoing triggers. Never
    # pass the final two choices, results or the recorded after-state into the mirror.
    prefix, _ = traces.read_file(path)
    prefix = [r for r in prefix if r["turn"] < 12]
    temp_trace = tmp_path/"road/traces"/path.name
    temp_trace.write_text("".join(json.dumps(r)+"\n" for r in prefix))
    traces.snapshot_path(temp_trace).write_text(json.dumps(cfg))
    monkeypatch.setattr(road,"current_battle",lambda _:dict(idol=cfg["idol"],stage_key="produce-final",trace=path.name))
    measured = []
    actions = []
    current = opening
    def labels(i, row):
        els = View.parse(frames[i][0]).elements
        return [(n,next(e.centre[0] for e in els if e.text==n and e.kind!="tile")*frames[i][1].shape[1])
                for n in row["hand"]]
    initial = labels(11369 if lost_stage else 11407, first)
    result = labels(11411, after)

    def hud():
        played = current in (11411,11412)
        data = after if played else first
        img = frames[current][1]
        skip = road.battle_skip_button(View.parse(frames[current][0]))
        return dict(data["hud"],turns_left=1,type="vi",mult=1982,hand=list(result if played else initial),
                    hand_partial=False,skip=bool(skip),select=current in (preview,11371,11410),frame=img,
                    deselect=(img.shape[1]/2,skip.box[1]*img.shape[0]*.45))

    async def frame():
        return frames[current][1]

    async def poke(x,y):
        nonlocal current
        if current in (opening,11409):
            name = min(initial,key=lambda a:abs(x-a[1]))[0]
            actions.append(("select",name))
            current = {plain:preview,winner:11410}[name]
        elif current in (preview,11371):
            if lost_stage:
                assert current == 11371
                img = frames[current][1]
                panel = battle_targets.tooltip(img)
                assert battle_targets.selected_card(img,initial[1][1])
                assert panel[0] < x < panel[0]+panel[2] and 0 < y < panel[1]
            else:
                assert (x,y) == hud()["deselect"]
            actions.append(("dismiss",plain))
            current = 11409
        else:
            assert current == 11410 and (x,y) == battle_targets.selected_card(frames[current][1],initial[0][1])
            actions.append(("confirm",winner))
            current = 11411

    async def read(*a,**kw):
        nonlocal current
        out = hud()
        if lost_stage and current == preview:
            out.update(skip=False,deselect=None)
            current = 11371
        elif current == 11411:
            current = 11412
        return out

    async def title(r,f,regions):
        # Simulate crop OCR from the archived full-frame boxes.
        assert current in (preview,11410)
        top = battle_targets.tooltip(f)[1]
        return {"title":[dict(text=e.text,box=[e.box[0]*f.shape[1],e.box[1]*f.shape[0],
                                           e.box[2]*f.shape[1],e.box[3]*f.shape[0]])
                         for e in View.parse(frames[current][0]).elements
                         if e.text in (plain,winner) and top<e.centre[1]*f.shape[0]<top+.1*battle_targets.tooltip(f)[2]]}

    def rank(s,*args,**kw):
        measured.append([s.cards[i].name for i in s.hand])
        # A controlled high estimate for the unreadable copy must lose eligibility.
        values = {n:v for n,v,*_ in first["ranked"]}
        if missing:
            values[plain] = max(values.values())+1
        return {**{i:(values[s.cards[i].name],1) for i in s.hand},sim.REST:(values["SKIP"],1)}

    class Played(Exception):
        pass

    async def changed(run, limit, shown):
        if shown:
            assert current == 11412  # two post-play reads have confirmed the smaller hand
            raise Played()
        return True

    async def scene(*a,**kw):
        return View.parse(frames[current][0])

    r = SimpleNamespace(args={"idol":cfg["idol"], "master_check":"0"},service=SimpleNamespace(
        cfg=SimpleNamespace(data=tmp_path),send=AsyncMock(),reader=lambda f:frames[current][0]),
        road_stage=None,step=AsyncMock(),frame=frame,poke=poke,scene=scene,_scene=scene,tapped_at=0)
    schedule=dict(current=12,pct={k:round(v*100) for k,v in cfg["mults"].items()},later={},events={},pass_rank=3)
    piles={"手札":cfg["deck"],"山札":[],"捨札":[],"除外":[],"counts":{},"items":{}}
    statuses={"集中":{"n":61},"好調":{"turns":51},"絶好調":{"turns":3},
              "パラメータ上昇量増加":{"pct":15}}
    for key,value in dict(read_piles=piles,read_customs={},read_statuses=statuses,read_schedule=schedule,
                         nap=None,attach_deal=None).items():
        monkeypatch.setattr(road,key,AsyncMock(return_value=value))
    for key,fn in dict(read_hud=read,wait_ready=read,ocr_regions=title,skip_changes=changed).items():
        monkeypatch.setattr(road,key,fn)
    monkeypatch.setattr(search,"evaluate",rank)
    trained = {e["name"]:e for e in cfg["custom_instances"].values()}
    spec = dict(kind="final",week=18,turns=12,deck=cfg["deck"],
                custom_cards={n:e["record"] for n,e in trained.items()},
                custom_card_slots={n:e["slot"] for n,e in trained.items()},
                custom_receipts={n:dict(variant=e["record"],slot=e["slot"],copies=cfg["deck"].count(n))
                                 for n,e in trained.items()})
    with pytest.raises(Played):
        asyncio.run(road.play_battle(r,budget=0.1,battle_spec=spec))
    assert actions == [("select",plain),("dismiss",plain),("select",winner),("confirm",winner)]
    trace = (tmp_path/"road/traces"/r.road_trace).read_text().splitlines()
    mark, played = [json.loads(line) for line in trace[len(prefix):]]
    assert mark["kind"] == "resume" and mark["replayed"] == len(prefix) and mark["config"] == "snapshot"
    assert measured == [first["hand"]]
    assert played["play"] == winner and played["lifts"][-1][2] == "ok"
    assert played["sim_after"]["score"] == after["hud"]["score"]
    if missing:
        assert not any(row[0]==plain for row in played["ranked"])
    else:
        assert played["hand_instances"] == first["hand_instances"]


@pytest.mark.parametrize("change",["turn","score","order","partial","shift","same"])
def test_corrected_slot_expires_with_the_observation(change):
    before = dict(hand=[("思考の基本",100),("眠気",200)],skip=True,turns_left=2,
                  hp=24,score=220,genki=5,type="vo",mult=1374)
    slots = []
    previous = road._slot_observation(slots,None,before)
    road.record_verified_slot(slots,before["hand"][0][1],"思考の基本+")
    if change == "turn":
        before["turns_left"] -= 1
    elif change == "score":
        before["score"] += 1
    elif change == "order":
        before["hand"][0] = ("別のカード",100)
    elif change == "partial":
        before["hand_partial"] = True
    elif change == "shift":
        before["hand"][0] = ("思考の基本",125)
    road._slot_observation(slots,previous,before)
    result = road.apply_verified_slots(before["hand"],slots)
    if change == "same":
        assert result[0][0] == "思考の基本+"
    else:
        assert not slots and result == before["hand"]
