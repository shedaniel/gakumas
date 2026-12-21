"""Inert full-mode stream and actual archived campaign. No transport."""
import json
from pathlib import Path
import sys
import time

import pytest

from gk.agent import produce, produce_evidence
from gk.config import CONFIG
from gk.exam import traces
from test_produce import _el, _view

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"tools/agent"))
import produce_replay as replay
from replay_battle import conditioned_draw


def capture(tmp_path,monkeypatch):
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE","full")
    s = produce.ProduceState(run_id="offline",idol="葛城リーリヤ【Agitato】",plan="センス",dry_run=False,
                             week=1,deck=["ステップの基本","眠気"],p_points=80)
    s.campaign_origin=s.run_id
    r = produce_evidence.Recorder.start(tmp_path,s)
    try:
        produce.save_run(tmp_path,s)
        def record(label,screen,rec,apply):
            control = _el("button",label,y=.8)  # synthetic bottom action row
            view = _view(_el("text","1週目"),_el("text","体力 30/40"),control,ts=time.time())
            r.scene(view,produce._view_to_scene(view))
            step=len(s.history)+1
            h=dict(ts=time.time(),step=step,screen=screen,week=s.week,p_points=s.p_points,
                   stats=s.stats,stamina=s.stamina,recommendation=rec,planned_tap=dict(label=label,reason=label))
            r.decision(step,view,h)
            s.guard_audit.append(dict(decision="allow",label=label,reason=label))
            r.sent("tap",time.time(),control)
            apply()
            s.history.append(h)
            produce.save_run(tmp_path,s)
        record("授業","week_schedule",dict(kind="class",action=dict(kind="class"),ranked=[dict(kind="class")]),lambda:None)
        record("受け取る","card_pick",dict(action="confirm_card",pick="楽観的+"),lambda:s.add_card("楽観的+"))
        root = tmp_path/"road/traces"
        root.mkdir(parents=True)
        path = root/"lesson.jsonl"
        stage = dict(idol=s.idol,stage_key="produce-lesson",stamina=30,max_stamina=40,is_lesson=True,
                     clear_score=90,perfect_score=160,deck=s.deck,turns=["vo","vo"],mults=dict(vo=1,da=1,vi=1))
        traces.snapshot_path(path).write_text(json.dumps(stage))
        with path.open("w") as f:
            for i,hp in enumerate((30,32)):
                row = dict(t=time.time(),turn=i+1,turns_left=2-i,hand=["ステップの基本"],play="SKIP",
                           type="vo",mult=100,hud=dict(score=0,hp=hp,genki=0))
                print(json.dumps(row),file=f)
                r.trace(path.name,row)
        s.status="stopped"
        produce.save_run(tmp_path,s)
    finally:
        r.close()
    return path


def test_actual_full_capture_is_replayable_and_pinned(tmp_path,monkeypatch):
    monkeypatch.setattr(produce, "LEGEND_CONSULT_THRESHOLD", 180, raising=False)
    monkeypatch.setattr(produce, "LEGEND_STAMINA_FLOOR_RATIO", 0.32, raising=False)
    monkeypatch.setattr(produce, "LEGEND_OIKOMI_FLOOR_RATIO", 0.55, raising=False)
    path = capture(tmp_path,monkeypatch)
    a = replay.replay(tmp_path,"offline")
    b = replay.replay(tmp_path,"latest",a["manifest"])
    assert replay.encode(a)==replay.encode(b)
    assert a["summary"]["moves"]==2 and a["battles"][0]["observations"][1]["expected"]["hp"]==32
    assert a["weekly"]["receipts"][0]["matched"]
    assert a["weekly"]["actions"][0]["reranked"]["kind"]=="class"
    assert all(q["linked"] for q in a["weekly"]["actions"])
    assert not a["divergences"]
    original = path.read_text()
    path.write_text(original+"\n")
    with pytest.raises(ValueError,match="source manifest mismatch"):
        replay.replay(tmp_path,"latest",a["manifest"])
    path.write_text(original.replace('"hp": 30','"hp": 29'))
    with pytest.raises(ValueError,match="trace prefix"):
        replay.replay(tmp_path,"latest")


def test_missing_receipt_and_branch_are_not_a_success(tmp_path):
    directory=tmp_path/"produce/runs"
    directory.mkdir(parents=True)
    for i in (0,1,2):
        row = dict(run_id=str(i),dry_run=False,started_at=i,updated_at=i+.5,status="stopped",
                   campaign_parent="0" if i else None,campaign_origin="0",history=[])
        (directory/f"{i}.json").write_text(json.dumps(row))
    with pytest.raises(ValueError,match="forked"):
        replay.chain(tmp_path,"0")
    (directory/"0.json").unlink()
    with pytest.raises(ValueError,match="missing parent"):
        replay.chain(tmp_path,"1")


def test_campaign_and_observed_draw():
    if not list((CONFIG.data/"produce/runs").glob("20261212-201257-*Agitato*.json")):
        pytest.skip("requires second campaign")
    result = replay.replay(CONFIG.data,"20261212-101537")
    assert replay.encode(result)==replay.encode(replay.replay(CONFIG.data,"20261212-201257",result["manifest"]))
    assert result["summary"]["moves"]==129
    finals = [b for b in result["battles"] if b.get("stage")=="produce-final"]
    assert len(finals)==2 and finals[0]["file"]!=finals[1]["file"]
    assert result["summary"]["home"] is None and result["grade"] is None
    assert [r["expected"] for r in result["weekly"]["receipts"] if r["kind"]=="ack_custom_receipt"] == [200,160,120,80]
    case = next(b for b in result["battles"] if b.get("stage")=="produce-midterm")
    obs = case["observations"][2]
    assert obs["simulated_hand"]==["ステップの基本+","眠気"]
    assert obs["expected"]["score"]==597 and obs["observed"]["score"]==0
    assert obs["observed_draw"]==dict(card="大声援+",score=0,hp=28,genki=0)
    path = CONFIG.data/"road/traces"/case["file"]
    rows,_=traces.read_file(path)
    cfg=traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows[2]["hand_partial"]=True
    assert conditioned_draw(rows,cfg,2) is None
    rows[2]["hand_partial"]=False
    rows[2]["hand"][-1]="not in this deck"
    assert conditioned_draw(rows,cfg,2) is None
    rows[2]["hand"][-1]="楽観的+" # two copies still possible
    assert conditioned_draw(rows,cfg,2) is None


def test_missing_trace_or_older_capture_version_is_reported(tmp_path,monkeypatch):
    monkeypatch.setattr(produce, "LEGEND_CONSULT_THRESHOLD", 180, raising=False)
    monkeypatch.setattr(produce, "LEGEND_STAMINA_FLOOR_RATIO", 0.32, raising=False)
    monkeypatch.setattr(produce, "LEGEND_OIKOMI_FLOOR_RATIO", 0.55, raising=False)
    path = capture(tmp_path,monkeypatch)
    stream = tmp_path/"produce/evidence/offline/events.jsonl"
    events = [json.loads(l) for l in stream.read_text().splitlines()]
    manifest, = [e for e in events if e["event"]=="manifest"]
    manifest["on_disk_sha256"]["release"] = "0"*64
    stream.write_text("".join(replay.encode(e)+"\n" for e in events))
    path.unlink()
    result = replay.replay(tmp_path,"latest")
    categories = result["summary"]["unknown_by_kind"]
    assert categories["capture_version_changed"] == categories["missing_trace"] == 1
    assert not result["battles"] and categories["no_battles"] == 1


def test_recorded_training_debit_crosses_resume_and_invalid_balance_is_visible():
    events = []
    flags = []
    for i,(kind,points) in enumerate((("confirm_customize",270),("ack_custom_receipt",199))):
        step = dict(ts=i,step=1,week=17,screen="consult",p_points=points,
                    planned_tap=dict(label="training",reason="observed"),
                    recommendation=dict(best=dict(kind=kind,target="存在感+",cost=70,balance=points)))
        events.append(dict(run_id=str(i),week=17,history=[step],
                           guard_audit=[dict(label="training",reason="observed",decision="allow")]))
    result = replay.replay_weeks.replay(events,{"0":[],"1":[]},lambda *a,**kw:None,
                                      lambda kind,**kw:flags.append((kind,kw)))
    assert result["receipts"][0]["expected"]==200
    assert flags[0][0]=="training_receipt" and flags[0][1]["observed"]==199
