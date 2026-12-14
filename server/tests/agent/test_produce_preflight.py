"""Private staging, before-start safety and supervision. No systemd or service contacts."""
import hashlib
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from gk.config import CONFIG
from gk.agent import supervised as profile
from gk.agent.scene import El, View

ROOT = Path(__file__).resolve().parents[3]
APP = runpy.run_path(str(ROOT/"tools/agent/produce_preflight.py"))
Watch = runpy.run_path(str(ROOT/"tools/agent/watch_produce_stop.py"))["EvidenceWatch"]


def test_candidate_guard_and_disposable_camera(monkeypatch):
    import os

    # An offline worktree may use a separately built release. Verify that the
    # production check rejects it before using that build for the five probes.
    override = os.environ.get("GK_PY_SO")
    if override and Path(override).resolve() not in (APP["SO"], APP["TERMINAL_SO"]):
        with pytest.raises(ValueError, match="unexpected native library"):
            APP["safety"]()
        monkeypatch.setitem(APP["safety"].__globals__, "SO", Path(override).resolve())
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
    original = view.elements[-1].box
    view.elements[-1].box = (.6, .8, .1, .1)
    assert profile.start_hold(view, report, rec, raw)
    view.elements[-1].box = original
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


def test_recorded_gray_pair_only_allows_supported_boost_evidence(tmp_path):
    src = CONFIG.data/"shots/produce/06_step4_confirm.jpg"
    if not src.exists():
        pytest.skip("requires archived setup")
    view=View.parse(json.loads((Path(__file__).parent/"fixtures/setup/step4-confirm.json").read_text()))
    path=tmp_path/"scene-002.png"
    path.write_bytes(src.read_bytes())
    report={"parsed":{"ap_before":100,"ap_after":80},"recommendation":{"action":"start_produce"}}
    rec=SimpleNamespace(full=True,dropped=0,last_scene=view.ts,folder=tmp_path,run_id="test")
    raw=dict(ts=view.ts,produce_frame=dict(ts=view.ts,file=path.name,run_id="test",sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    assert profile.start_hold(view,report,rec,raw) is None
    next(e for e in view.elements if e.text=="使う").state="checked"
    assert profile.start_hold(view,report,rec,raw)


def test_verified_early_drink_needs_confirmation_and_full_effect():
    import json
    from gk.agent import produce
    path=CONFIG.data/"produce/reviews/20261213-w1event.json"
    if not path.is_file():
        pytest.skip("requires opening whey popup")
    v=produce._as_view(json.loads(path.read_text())["payload"])
    name="初星ホエイプロテイン"
    st=produce.ProduceState("check",idol=profile.ARGUMENTS["idol"],plan="センス",drinks=[name])
    st.campaign_origin="check"
    event={"screen":"drink_pick","ts":v.ts-10,"planned_tap":{"label":"受け取る"},"week":st.week,
           "recommendation":{"action":"confirm_drink","pick":name,"resulting_drinks":[name]}}
    st.prior_history=[event,{"screen":"unknown","week":st.week}]
    assert produce._accepted_drink_receipt(v,st)[1]==name
    st.history.append({"week":st.week,"screen":"popup_reward","planned_tap":{"label":name}})
    assert produce._accepted_drink_receipt(v,st) is None
    st.history.clear()
    v.elements=[e for e in v.elements if "追加" not in e.text]
    assert produce._accepted_drink_receipt(v,st) is None


def test_empty_rental_plus_needs_grid_and_add_glyph():
    import cv2
    from gk.agent import produce
    path=CONFIG.data/"produce/reviews/20261213-support5.json"
    if not path.is_file():
        pytest.skip("requires empty rental panel")
    v=produce._as_view(json.loads(path.read_text())["payload"])
    frame=cv2.imread(str(path.with_suffix(".jpg")))
    assert profile.empty_rental_plus(v,frame)
    assert profile.empty_rental_plus(v,frame*0) is None
    v.elements=[e for e in v.elements if "レンタル" not in e.text]
    assert profile.empty_rental_plus(v,frame) is None


def test_school_effect_wrapped_backwards_and_icon_noise():
    import json
    from gk.agent import produce
    path=CONFIG.data/"produce/reviews/20261213-w1class.json"
    if not path.is_file():
        pytest.skip("requires the Dance opening class")
    v=produce._as_view(json.loads(path.read_text())["payload"])
    state=produce.ProduceState("audit",idol=profile.ARGUMENTS["idol"],plan="センス")
    report=produce.scout_scene(v,state)
    assert report["recommendation"]["action"] == "wait_event_effects"
    assert report["planned_tap"] is None


def test_rental_notice_requires_four_owned_memory_receipt():
    import json
    from gk.agent import produce
    path=CONFIG.data/"produce/reviews/20261213-memory4.json"
    if not path.is_file():
        pytest.skip("requires the actual rental-notice scene")
    v=produce._as_view(json.loads(path.read_text())["payload"])
    assert profile.rental_notice(v)
    v.elements=[el for el in v.elements if "編成せず" not in el.text]
    assert not profile.rental_notice(v)


@pytest.mark.parametrize("surface", ["rental", "final"])
@pytest.mark.parametrize("fault", [
    None, "incomplete", "dropped", "digest", "changed", "duplicate", "start", "input", "stale",
])
def test_pre_ap_receipt(tmp_path, monkeypatch, surface, fault):
    from gk.agent import produce

    monkeypatch.setattr(produce, "exact_idol", lambda _: SimpleNamespace(id="idol", plan="センス"))
    identity = {k: profile.ARGUMENTS[k] for k in ("idol", "plan", "scenario", "difficulty")}
    state = SimpleNamespace(run_id="new", slot20_done={}, prior_history=[], **identity)
    history = [dict(screen="setup_wizard", ts=2, recommendation={"action": "setup_next"})]
    if fault == "start":
        history[0]["recommendation"]["action"] = "start_produce"
    run = dict(identity, run_id="old", dry_run=False, started_at=1, updated_at=3, status="stopped",
               slot20_done={"step3_memory": True}, history=history)
    path = tmp_path / "produce/runs/old.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(run))
    memories = json.loads(profile.DANCE.read_text())["memories"]
    intended = [dict(idx=m["idx"], idol_card_id=m["idol_card_id"], plan=m["plan"],
                     phase="EndAuditionMid" if m["card"]["after_midterm"] else "ProduceStart")
                for m in memories]
    if fault == "changed":
        intended[0]["idol_card_id"] = "different"
    if fault == "duplicate":
        intended[1] = intended[0]
    events = [dict(event="start", mode="full", run_id="old"),
              dict(event="setup", stage="step3_memory", intended=intended)]
    if fault == "input":
        events.append(dict(event="input", kind="tap", target={"text": "プロデュース開始"}))
    if fault != "incomplete":
        events.append(dict(event="end", run_id="old", status="stopped", ts=4, dropped=int(fault == "dropped"),
                           run_sha256="bad" if fault == "digest" else hashlib.sha256(path.read_bytes()).hexdigest()))
    log = tmp_path / "produce/evidence/old/events.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("".join(json.dumps(dict(e, seq=i)) + "\n" for i, e in enumerate(events, 1)))
    box = (.1, .1, .2, .1)
    if surface == "final":
        elements = [El("text", box, t) for t in ("4.開始確認", "[Agitato]", "プロデュース開始")]
        elements.extend(El("tile", box, m["card"]["name"]) for m in memories)
    else:
        elements = [El("dialog", box, "レンタル可能"), El("button", box, "キャンセル"),
                    El("text", box, "レンタルメモリーを編成せず次へ進みますか?")]
    view = View(elements, 4 if fault == "stale" else 5)
    if fault:
        with pytest.raises(ValueError):
            profile.restore_setup(tmp_path, state, "old", view)
        assert not state.slot20_done and not state.prior_history
        return
    profile.restore_setup(tmp_path, state, "old", view)
    assert state.slot20_done["step3_memory"] and state.prior_history == history
    if surface == "final":
        for wrong in (elements[-1].text.rstrip("+"), elements[-2].text):
            elements[-1].text = wrong
            with pytest.raises(ValueError, match="identities"):
                profile.restore_setup(tmp_path, state, "old", view)


def test_challenge_explanation_requires_only_close():
    box = (.1, .1, .2, .1)
    view = View([El("text", box, t) for t in ("チャレンジPアイテム", "解放条件", "解放済み", "レッスン")], 1)
    close = El("button", box, "閉じる", "secondary")
    view.elements.append(close)
    assert profile.challenge_explanation(view) == close
    view.elements.append(El("button", box, "変更", "secondary"))
    assert profile.challenge_explanation(view) is None


def test_passive_text_and_schedule_are_not_grants():
    from gk.agent import produce

    state = produce.ProduceState("offline", campaign_origin="origin")
    state.history = [dict(week=state.week, ts=1, screen="week_schedule", planned_tap={"label": "授業"})]
    view = View([El("text", (.1, .2, .5, .1), "授業終了時"),
                 El("text", (.1, .3, .5, .1), "好調5ターン")], 2)
    for cue in ("card_popup", "pitem_popup"):
        assert produce._reward_line(view, {"parsed": {}, "recommendation": {"cues": [cue]}}) is None
    view.elements.extend([El("text", (.1, .1, .2, .05), "授業"),
                          El("tile", (.3, .2, .4, .2), "楽観的", tile_class="card"),
                          El("text", (.3, .45, .4, .05), "楽観的+"),
                          El("button", (.3, .55, .4, .05), "楽観的+", "primary"),
                          El("text", (.3, .7, .4, .05), "重複不可")])
    assert produce._single_card_reveal(view, state) is None
    state.deck = ["眠気", "楽観的+"]
    state.history.append(dict(week=state.week, ts=1.5, screen="card_pick", planned_tap={"label": "受け取る"},
                              recommendation={"action": "confirm_card", "pick": "楽観的+"}, offer_deck=["眠気"]))
    assert produce._single_card_reveal(view, state)[1] == "楽観的+"
    state.history.append(dict(week=state.week, screen="week_schedule"))
    assert produce._single_card_reveal(view, state) is None
