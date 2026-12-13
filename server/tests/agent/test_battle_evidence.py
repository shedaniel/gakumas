"""The optional battle recorder must observe the frame already used by the controller."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock
import time

import numpy as np
import pytest

from gk.agent import road
from gk.agent.scene import View, El
from test_late_hud import replay


def run_with(recorder):
    return SimpleNamespace(road_produce=True, proc=SimpleNamespace(id="produce-play"),
                           produce_evidence=recorder, service=SimpleNamespace(reader=Mock()))


@pytest.mark.parametrize("key",["105104-t5","reopen-w10t2"])
def test_direct_battle_capture_uses_the_recognized_frame_once(monkeypatch,key):
    scene, recorded = replay(key)
    original = recorded["frame"]
    later = np.bitwise_not(original)
    reads, snapshots, timestamps = [], [], []

    def remember(hud, frame, captured):
        assert frame is hud["frame"] is original
        snapshots.append((hud["turns_left"], hud["hp"], frame.copy(), captured))

    r = run_with(SimpleNamespace(hud=remember))
    async def frame():
        timestamps.append(time.time())
        return original if len(timestamps)==1 else later
    r.frame = frame
    r.service.reader.side_effect = AssertionError("unexpected extra full-scene read")
    if recorded["lesson_dial"]:
        r.road_lesson = dict(turns=8,clear_score=85,perfect_score=250)
    async def ocr(run, frame, regions):
        assert frame is original
        reads.append(time.time())
        got = {k:[] for k in regions}
        for k,v in dict(turn=recorded["turns_left"],hp=recorded["hp"],genki=recorded["genki"],
                        goal="PERFECTまで",meter=107,skip="SKIP",mult="ダンス1209%").items():
            if k in regions:
                got[k]=[dict(text=str(v),box=regions[k][:4])]
        if "hand" in regions:
            for name,_ in recorded["hand"]:
                el, = [e for e in scene.elements if e.text==name and e.kind!="tile"]
                got["hand"].append(dict(text=el.text,box=tuple(w*frame.shape[1-i%2] for i,w in enumerate(el.box))))
        return got
    monkeypatch.setattr(road,"ocr_regions",ocr)
    started=time.time()
    hud=asyncio.run(road.read_hud(r, [n for n,_ in recorded["hand"]]))
    assert len(timestamps)==1 and len(snapshots)==1
    assert len(reads)==(1 if recorded["lesson_dial"] else 2)
    turn,hp,observed,stamp=snapshots[0]
    assert (turn,hp)==(recorded["turns_left"],recorded["hp"])
    assert started<=stamp<=timestamps[0]<=min(reads)
    assert hud["frame"] is original and np.array_equal(observed,original)
    assert not np.array_equal(observed,later)


@pytest.mark.parametrize("case",["ordinary_road","scout","unknown","no_turn","no_health_or_score",
                                "no_hand","no_skip","wrong_frame","dialog","drink"])
def test_unverified_or_other_procedure_is_never_archived(case):
    recorder=Mock()
    r=run_with(recorder)
    frame=np.zeros((20,20,3),np.uint8)
    hud=dict(turns_left=1,hp=5,score=0,skip=True,hand=[("眠気",10)],frame=frame)
    if case=="ordinary_road":
        r.road_produce=False
    elif case=="scout":
        r.proc.id="produce-scout"
    elif case=="unknown":
        del r.proc
    elif case=="no_turn":
        hud["turns_left"]=None
    elif case=="no_health_or_score":
        hud.update(hp=None,score=None)
    elif case=="no_hand":
        hud["hand"]=[]
    elif case=="no_skip":
        hud["skip"]=False
    elif case=="wrong_frame":
        hud["frame"]=frame.copy()
    else:
        el=El("dialog" if case=="dialog" else "button",(.2,.2,.4,.1),"Pドリンク詳細")
        hud["selection_view"]=View([el],1.)
    assert road._observed_hud(r,hud,frame,1.) is hud
    recorder.hud.assert_not_called()


def test_trace_is_linked_only_after_write_and_recorder_errors_are_isolated(tmp_path,caplog):
    frame=np.zeros((20,20,3),np.uint8)
    hud=dict(turns_left=1,hp=None,score=0,skip=True,hand=[("眠気",10)],frame=frame)
    recorder=Mock()
    r=run_with(recorder)
    r.service.cfg=SimpleNamespace(data=tmp_path)
    r.road_trace="example.jsonl"
    path=tmp_path/"road/traces"/r.road_trace
    row=dict(turn=12,t=1.25,play="眠気")
    observed=[]
    def linked(name, payload):
        observed.append((name,payload,json.loads(path.read_text())))
        raise RuntimeError("private error detail")
    recorder.trace.side_effect=linked
    recorder.hud.side_effect=RuntimeError("private error detail")
    assert road._observed_hud(r,hud,frame,1.2) is hud
    recorder.hud.assert_called_once()
    road.trace(r,row)
    assert observed==[(r.road_trace,row,row)] and "private error detail" not in caplog.text
    r.road_produce=False
    road.trace(r,row)
    recorder.trace.assert_called_once()
    r.road_produce=True
    r.road_trace="missing/subdirectory.jsonl"
    with pytest.raises(FileNotFoundError):
        road.trace(r,row)
    recorder.trace.assert_called_once()


def test_real_recorder_preserves_the_source_array_without_a_second_grab(tmp_path,monkeypatch):
    import cv2
    import hashlib
    import threading
    from gk.agent import produce_evidence
    from gk.agent.produce import ProduceState

    monkeypatch.delenv("GK_PRODUCE_EVIDENCE",raising=False)
    monkeypatch.setattr(produce_evidence,"HUD",1)
    segment=ProduceState(run_id="verified",dry_run=False,week=12)
    gate=threading.Event()
    save=produce_evidence._image
    def delayed_save(path,frame):
        # Force the encoder to work only after the caller has reused the buffer.
        assert gate.wait(3)
        return save(path,frame)
    monkeypatch.setattr(produce_evidence,"_image",delayed_save)
    recorder=produce_evidence.Recorder.start(tmp_path,segment)
    assert recorder is not None
    r=run_with(recorder)
    r.service.cfg=SimpleNamespace(data=tmp_path)
    r.road_trace="verified-lesson.jsonl"
    _,hud=replay("105104-t5")
    source=hud["frame"]
    expected=source.copy()
    try:
        blocked=View([El("text",(.1,.1,.5,.1),"ログイン")],1)
        road._observed_hud(r,hud,source,1,blocked)
        assert recorder.n_hud==0
        road._observed_hud(r,hud,source,2)
        assert recorder.n_hud==1
        source.fill(0)
        hud["hand"].clear()
        road._observed_hud(r,dict(hud,select=True),source,3)
        road.trace(r,dict(t=4,turn=5,play="大胆不敵+",extra="excluded"))
    finally:
        gate.set()
        recorder.close()
    events=[json.loads(line) for line in (recorder.folder/"events.jsonl").read_text().splitlines()]
    reads=[e for e in events if e["event"]=="hud"]
    assert [e["captured"] for e in reads]==[2,3]
    assert reads[0]["hud"]["hand"]==["眠気","思考の基本","大胆不敵+"]
    assert not set(reads[0]["hud"]) & {"frame","selection_view","deselect"}
    image,=[e for e in events if e["event"]=="hud_image"]
    path=recorder.folder/image["image"]["file"]
    assert image["captured"] == 2 and hashlib.sha256(path.read_bytes()).hexdigest()==image["image"]["sha256"]
    assert np.array_equal(cv2.imread(str(path)),expected)
    link,=[e for e in events if e["event"]=="trace"]
    assert link["file"]==r.road_trace and link["trace_ts"]==4 and link["turn"]==5
    assert "excluded" not in str(events) and recorder.omitted["hud_image"]==1
