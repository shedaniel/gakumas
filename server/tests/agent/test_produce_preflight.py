"""Private staging, before-start safety and supervision. No systemd or service contacts."""
import hashlib
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from gk.agent import supervised as profile
from gk.agent.scene import El, View

ROOT = Path(__file__).resolve().parents[3]
APP = runpy.run_path(str(ROOT/"tools/agent/produce_preflight.py"))
Watch = runpy.run_path(str(ROOT/"tools/agent/watch_produce_stop.py"))["EvidenceWatch"]


def test_candidate_guard_and_disposable_camera():
    assert APP["candidate"]()["memories"] == [174,4,172,81]
    assert APP["safety"]()["blocked_probes"] == 5
    assert "verified" in APP["capture_smoke"]()


def test_private_inert_staging(tmp_path):
    directory=tmp_path/"isolated"
    APP["stage"](directory,"test-revision")
    plan=json.loads((directory/"plan.json").read_text())
    assert not plan["launch_authorized"] and not plan["unattended"] and plan["arguments"]["dry_run"]=="1"
    assert plan["arguments"]["target_preset"]=="20"
    assert Path(plan["arguments"]["loadout"]).samefile(profile.DANCE)
    assert not directory.stat().st_mode & 0o077
    for role in ("actions","perception"):
        content=(directory/f"gk-{role}.conf").read_text()
        assert "ExecStart" not in content and "GK_PRODUCE_EVIDENCE=full" in content
        assert ("GK_W17_FORECAST=1" in content)==(role=="actions")
    with pytest.raises(FileExistsError):
        APP["stage"](directory,"new")


def test_no_free_space_or_active_writer(tmp_path,monkeypatch):
    (tmp_path/"produce").mkdir()
    monkeypatch.setattr(profile.shutil,"disk_usage",lambda p:SimpleNamespace(free=profile.RECORDING_BUDGET))
    with pytest.raises(ValueError,match="16 GiB"):
        profile.storage(tmp_path)
    monkeypatch.setattr(profile.shutil,"disk_usage",lambda p:SimpleNamespace(free=100*1024**3))
    folder=tmp_path/"produce/evidence/prior"
    folder.mkdir(parents=True)
    (folder/".active").touch()
    with pytest.raises(ValueError,match="unclosed"):
        profile.storage(tmp_path)


def test_wrong_launch_profile_or_candidate_never_validates(tmp_path,monkeypatch):
    monkeypatch.setattr(profile,"storage",lambda _:None)
    monkeypatch.setenv("GK_W17_FORECAST","1")
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE","full")
    monkeypatch.setenv("GK_DANCE_SHA256",APP["digest"](profile.DANCE))
    profile.validate(tmp_path,profile.ARGUMENTS)
    for key,value in [("target_preset","1"),("loadout","auto"),("loadout","keep"),("idol",""),("difficulty","normal")]:
        with pytest.raises(ValueError):
            profile.validate(tmp_path,dict(profile.ARGUMENTS,**{key:value}))
    monkeypatch.setenv("GK_DANCE_SHA256","stale")
    with pytest.raises(ValueError):
        profile.validate(tmp_path,profile.ARGUMENTS)


@pytest.mark.parametrize("flag",["checked","selected","active","dim","","primary"])
def test_boost_unknown_or_on_refuses_start(tmp_path,flag):
    view=View([El("text",(.1,.2,.2,.1),"獲得量上昇アイテム"),
               El("icon",(.4,.2,.1,.1),"使う","unchecked"),
               El("icon",(.6,.2,.1,.1),"使う",flag)],1.)
    report={"parsed":{"ap_before":100,"ap_after":80},"recommendation":{"action":"start_produce"}}
    rec=SimpleNamespace(full=True,dropped=0,last_scene=1.,folder=tmp_path,run_id="test")
    raw=dict(ts=1.,produce_frame=dict(ts=1.,file="scene-001.png",run_id="test",sha256=hashlib.sha256(b"").hexdigest()))
    (tmp_path/"scene-001.png").touch()
    assert profile.start_hold(view,report,rec,raw)
    view.elements[-1].state="unchecked"
    assert profile.start_hold(view,report,rec,raw) is None
    assert profile.start_hold(view,report,rec,dict(raw,ts=2.))
    assert profile.start_hold(view,report,rec,{})
    rec.dropped=1
    assert profile.start_hold(view,report,rec,raw)


def test_real_step_four_icons_do_not_certify_boost_state(tmp_path):
    view=View.parse(json.loads((Path(__file__).parent/"fixtures/setup/step4-confirm.json").read_text()))
    (tmp_path/"scene-001.png").touch()
    report={"parsed":{"ap_before":100,"ap_after":80},"recommendation":{"action":"start_produce"}}
    rec=SimpleNamespace(full=True,dropped=0,last_scene=view.ts,folder=tmp_path,run_id="test")
    raw=dict(ts=view.ts,produce_frame=dict(ts=view.ts,file="scene-001.png",run_id="test",sha256=hashlib.sha256(b"").hexdigest()))
    reason=profile.start_hold(view,report,rec,raw)
    assert reason and "boost" in reason


@pytest.mark.parametrize("mode",["running","queued","viewer","busy","missing"])
def test_no_reload_during_activity(mode):
    seen={"status":{"game":{"state":"stopped"},"capture":{"streams":{}}},
          "layers":{"actions":True,"perception":True,"gamehost":True},"action-queue":{"items":[]}}
    assert APP["idle"](seen)
    if mode=="running": seen["status"]["game"]["state"]="running"
    if mode=="queued": seen["action-queue"]["items"].append({})
    if mode=="viewer": seen["status"]["capture"]["streams"]["1"]={}
    if mode=="busy": seen["action-run"]={"state":"running"}
    if mode=="missing": seen["layers"]["perception"]=False
    with pytest.raises(ValueError):
        APP["idle"](seen)


def test_listener_requires_recorded_image_and_final_receipt(tmp_path):
    watcher=Watch(tmp_path)
    folder=tmp_path/"produce/evidence/test"
    folder.mkdir(parents=True)
    journal=folder/"events.jsonl"
    assert watcher.read("test")
    def send(**message):
        with journal.open("a") as f:
            print(json.dumps(message),file=f)
    send(seq=1,event="start",run_id="test",mode="full",version=1)
    assert watcher.read("test")
    (folder/"scene-000.png").write_bytes(b"offline")
    send(seq=2,event="scene",image={"file":"scene-000.png","sha256":hashlib.sha256(b"offline").hexdigest()})
    assert not watcher.read("test") and watcher.image and not watcher.closed
    (tmp_path/"produce/runs").mkdir()
    (tmp_path/"produce/runs/test.json").write_text("{}")
    send(seq=3,event="end",run_id="test",status="done",dropped=0,run_sha256=hashlib.sha256(b"{}").hexdigest())
    assert not watcher.read("test") and watcher.closed


def test_watcher_rejects_stale_or_broken_capture(tmp_path):
    folder=tmp_path/"produce/evidence/alert"
    folder.mkdir(parents=True)
    journal=folder/"events.jsonl"
    journal.write_text(json.dumps(dict(seq=1,event="start",run_id="alert",mode="sampled",version=1))+"\n")
    assert "mode" in Watch(tmp_path).read("alert")
    journal.write_text(json.dumps(dict(seq=1,event="start",run_id="alert",mode="full",version=1))+"\n")
    with journal.open("a") as out:
        print(json.dumps(dict(seq=3,event="scene")),file=out)
    assert "gap" in Watch(tmp_path).read("alert")


def test_unknown_start_route_is_still_blocked():
    ambiguous={"planned_tap":{"label":"プロデュース開始 100→80"},"recommendation":{"action":"choose_difficulty"}}
    assert profile.starts_campaign(ambiguous)
    assert profile.start_hold(None,ambiguous,None,None)
    assert not profile.starts_campaign({"planned_tap":{"label":"プロデュース再開"}})


def test_alert_workflow_on_inert_websocket(tmp_path, monkeypatch, capsys):
    import asyncio
    import time
    monitor = runpy.run_path(str(ROOT / "tools/agent/watch_produce_stop.py"))
    now = time.time() + 1
    msg = dict(proc="produce-play", id=99, started=now)
    messages = iter([
        {"topic":"action-run", "payload":dict(msg,state="running")},
        {"topic":"produce", "payload":{"updated":now+1, "run_id":"isolated", "active":True, "status":"running"}},
        {"topic":"produce", "payload":{"updated":now+2, "run_id":"isolated", "active":False, "status":"done"}},
        {"topic":"action-run", "payload":dict(msg,state="done")},
    ])
    class InputOnly:
        async def __aenter__(self):
            return self
        async def __aexit__(self,*args):
            return None
        async def recv(self):
            return json.dumps(next(messages))

    monkeypatch.setattr(monitor["websockets"],"connect",lambda *a,**k:InputOnly())
    result = asyncio.run(monitor["watch"](True,120,evidence=Watch(tmp_path)))
    assert result["state"]=="recording_incomplete"
    assert "attached" in capsys.readouterr().out


def test_supervised_launch_needs_a_visible_title_and_does_not_repeat():
    import asyncio
    from gk.agent import produce
    from unittest.mock import AsyncMock

    title = View([El("text",(.1,.2,.2,.1),"Ver. 3.6.1"),El("text",(.2,.3,.2,.1),"BANDAI"),
                  El("text",(.3,.5,.25,.04),"+ TAP TO START")],1.)
    hidden=View(title.elements[:-1],0.)
    home=View([El("text",(.1,.2,.2,.1),"プロデュース"),El("text",(.2,.3,.2,.1),"ミッション")],4.)
    frames=iter([title,View(title.elements,2.),View(title.elements,3.),home])
    async def read(want,*args,**kwargs):
        v=next(frames)
        assert want(v)
        return v
    run=SimpleNamespace(scene=read,tap=AsyncMock())
    assert asyncio.run(profile.from_title(run,hidden,produce.ProduceState("audit"),produce.ProduceGuard())) is home
    assert run.tap.await_count==1 and run.tap.await_args.args[0]==title.elements[-1]
