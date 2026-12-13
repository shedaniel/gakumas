"""Exercise the reduced waits with archived HUD and inventory evidence, without live inputs."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import pytest

from gk.agent import pile_scan, road, shop_resume
from gk.config import CONFIG
from gk.exam import traces
from test_late_hud import replay


@pytest.fixture
def held_lesson(tmp_path, monkeypatch):
    path = next((CONFIG.data/"road/traces").glob("*-1797091626.jsonl"),None)
    if not path:
        pytest.skip("requires W12 opening")
    segment, = (CONFIG.data/"produce/runs").glob("20261212-160414-*Agitato*.json")
    prior = json.loads(segment.read_text())
    root = tmp_path/"road/traces"
    root.mkdir(parents=True)
    trace = root/path.name
    rows, _ = traces.read_file(path)
    trace.write_text("".join(json.dumps(r)+"\n" for r in rows[:5]))
    cfg = json.loads(traces.snapshot_path(path).read_text())
    traces.snapshot_path(trace).write_text(json.dumps(cfg))
    cur = dict(idol=prior["idol"], stage_key="produce-lesson", trace=trace.name)
    monkeypatch.setattr(road,"current_battle",lambda _:cur)
    grid = shop_resume.scene(CONFIG.data/"produce/reviews/20261212-w12grid.json")
    frame = cv2.imread(str(CONFIG.data/"produce/reviews/20261212-w12t3.jpg"))
    r = SimpleNamespace(args=dict(idol=prior["idol"]), service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                        lesson_trace_windows=[(prior["started_at"],prior["updated_at"])],tapped_at=grid.ts-1,
                        frame=AsyncMock(return_value=frame),scene=AsyncMock(return_value=grid),
                        poke=AsyncMock(),tap=AsyncMock(),wheel=AsyncMock(),road_produce=True)
    post = rows[5]
    scene = shop_resume.scene(CONFIG.data/"produce/reviews/20261212-w12t3.json")
    hand = [(n, next(e.centre[0]*frame.shape[1] for e in scene.elements if e.text == n and e.kind!="tile"))
            for n in post["hand"]]
    hud = dict(post["hud"], turns_left=post["turns_left"], lesson_dial=True, skip=True, hand=hand, frame=frame)
    assert hud["score"] == 128 and rows[4]["sim_after"]["score"] == 134
    return r,hud,prior["last_battle_spec"],grid,trace


def test_w12_validated_replay_avoids_second_list(held_lesson,monkeypatch):
    r,hud,spec,grid,trace=held_lesson
    assert road.cached_lesson_opening(r,hud,spec) is None
    monkeypatch.setattr(road,"nap",AsyncMock())
    fresh = dict(hud)
    monkeypatch.setattr(road,"wait_ready",AsyncMock(return_value=fresh))
    scan = AsyncMock(side_effect=AssertionError("unexpected second list scan"))
    monkeypatch.setattr(road,"read_popup_texts",scan)
    got = asyncio.run(road.read_piles(r,[],[],lesson_resume=(hud,spec)))
    assert got["verified_hud"] is fresh
    assert got["verified_lesson"] == json.loads(traces.snapshot_path(trace).read_text())
    assert hud["score"] == 128 and got["deck_read"]["tab_count"] == 21
    r.poke.assert_awaited_once_with(*pile_scan.inventory_button(r.frame.return_value))
    assert r.tap.await_count==1 and r.tap.await_args.args[0].text=="閉じる"
    r.wheel.assert_not_awaited()
    scan.assert_not_awaited()


@pytest.mark.parametrize("problem",["stale","turn","partial","name","resource","old_score","no_close",
                                    "new_count","wrong_art","wrong_hand","unverified_lift","wrong_campaign"])
def test_w12_conflict_requires_real_scan(held_lesson,problem):
    r,hud,spec,grid,trace=held_lesson
    if problem=="stale":
        r.tapped_at=grid.ts
    elif problem=="turn":
        hud["turns_left"]-=1
    elif problem=="partial":
        hud["hand_partial"]=True
    elif problem=="name":
        hud["hand"][0]=("ステップの基本",None)
    elif problem=="resource":
        hud["genki"]+=1
    elif problem=="old_score":
        hud["score"]=1
    elif problem=="no_close":
        grid.elements=[e for e in grid.elements if e.text!="閉じる"]
    elif problem=="new_count":
        grid.find("スキルカード(22)").text="スキルカード(23)"
    elif problem=="wrong_art":
        grid.all("tile")[0].text="天下無双"
    elif problem=="wrong_hand":
        next(e for e in grid.all("tile") if e.text=="眠気").text="楽観的"
    elif problem=="unverified_lift":
        rows,_=traces.read_file(trace)
        rows[-1]["lifts"]=[]
        trace.write_text("".join(json.dumps(r)+"\n" for r in rows))
    else:
        r.lesson_trace_windows=[]
    assert not road.cached_lesson_opening(r,hud,spec,grid=grid)


@pytest.mark.parametrize("key",["105104-t5","reopen-w10t4dial","w18t11"])
def test_after_status_is_fresh_or_no_input_since_verified_pair(monkeypatch,key):
    view, initial = replay(key)
    initial.update(exact_slots=True, selection_view=view, rivals=[])
    reader=AsyncMock(side_effect=[dict(initial) for _ in range(3)])
    monkeypatch.setattr(road,"read_hud",reader)
    monkeypatch.setattr(road,"nap",AsyncMock())
    r=SimpleNamespace(road_produce=True,road_lesson=dict(turns=8),tapped_at=view.ts-2,_scene=AsyncMock(return_value=view))
    first=asyncio.run(road.wait_ready(r,[]))
    assert first["double_checked"] and reader.await_count==2
    assert asyncio.run(road._post_status_hud(r,[],first,first["turns_left"],observed_status=False,
                                           uncertain=False)) is first
    assert reader.await_count==2
    fresh=asyncio.run(road._post_status_hud(r,[],first,first["turns_left"],observed_status=True,uncertain=False))
    assert fresh is not first and reader.await_count==3
    assert asyncio.run(road._selection_scene(r,fresh)) is view and not r._scene.called
    r.tapped_at=view.ts
    asyncio.run(road._selection_scene(r,fresh))
    r._scene.assert_awaited_once()


def test_remote_pages_preserve_scroll_order_even_if_second_finishes_first(monkeypatch):
    import threading
    gate=threading.Event()
    order=[]
    class Reader:
        remote_up=True
        def __call__(self,i):
            if i==0:
                assert gate.wait(2.)
            order.append(i)
            if i==1:
                gate.set()
            return {"elements":[dict(text=str(min(i,2)),box=(.1,.3,.1,.1))]}
    run=SimpleNamespace(service=SimpleNamespace(reader=Reader()),road_produce=True,
                        frame=AsyncMock(side_effect=range(6)),wheel=AsyncMock())
    async def nap(*args):
        await asyncio.sleep(.005)
    monkeypatch.setattr(road,"nap",nap)
    pages=asyncio.run(road.read_popup_texts(run,5,(None,None),to_end=True))
    assert order[:2]==[1,0] and [p[0]["text"] for p in pages]==["0","1","2","2"]
    assert run.wheel.await_count==4
