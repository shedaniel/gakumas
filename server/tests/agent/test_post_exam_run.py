"""Bounded replay from archived Agitato receipts. No game transport, live state or real requests.

The retry decision is recorded, not simulated here. The retry battle and its
animations are a deliberate gap between the two sections. The later tape omits
unrecorded frames and explicitly identifies its synthetic observations.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import time
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import final_retry as retry, produce as p
from gk.agent.scene import El, View

ROOT=Path(__file__).resolve().parents[3]/"data"
REVIEWS=ROOT/"produce/reviews"
RUNS=ROOT/"produce/runs"
IDOL="葛城リーリヤ【Agitato】"


def file(pattern):
    paths=list(ROOT.glob(pattern))
    if not paths:
        pytest.skip("requires archived Agitato evidence: "+pattern)
    assert len(paths)==1
    return paths[0]


def checkpoint(prefix):
    return file(f"produce/runs/20261212-{prefix}-*Agitato*.json")


def actual(tag):
    if isinstance(tag,int):
        path=file(f"produce/reviews/20261212-*-{tag}-*.json")
    else:
        path=file(f"produce/reviews/20261212-{tag}.json")
    return path,p._as_view(json.loads(path.read_text())["payload"])


def journal_action(label,step,header):
    # The action survives in the log, the raw UI does not. Never mix this
    # reconstructed frame into the original evidence.
    event=json.loads(checkpoint("200548").read_text())["history"][step-1]
    target=event["planned_tap"]
    assert target["label"]==label
    x,y=target["point"]
    return None,View([El("text",(.2,.1,.6,.06),header),El("button",(x-.1,y-.035,.2,.07),label,"primary")],0)


class Offline:
    def __init__(self,tmp,frames):
        self.service=SimpleNamespace(cfg=SimpleNamespace(data=tmp))
        self.frames=iter(frames)
        self.actions=[]
        self.tapped_at=0
        self.args={"dry_run":"0","idol":IDOL,"plan":"センス","max_steps":"40","target_preset":"20","loadout":"keep"}

    async def scene(self,want=lambda _:True,what=None,timeout=None):
        for path,v in self.frames:
            self.view=deepcopy(v)
            self.view.ts=time.time()
            self.path=path
            if want(self.view):
                return self.view
        raise AssertionError(f"unexpected request for {what} after {self.actions}")

    async def step(self,*args):
        pass

    async def frame(self):
        assert self.path is not None, self.actions
        return cv2.imread(str(self.path.with_suffix('.jpg')))

    async def tap(self,el,reason,*,point=None,hold=None):
        assert el in self.view.elements and el.state!="dim",el
        self.actions.append(el.text)
        self.tapped_at=time.time()


def recorded_retry(tmp_path,monkeypatch):
    monkeypatch.setattr(p, "_is_post_produce_memory_screen", lambda *_a, **_kw: False)
    original=json.loads(checkpoint("193028").read_text())
    saved=json.loads(checkpoint("193519").read_text())
    recorded=saved["history"][0]["final_retry"]
    cfg=json.loads(file("road/traces/*-1797101489.config.json").read_text())
    state=p.ProduceState.from_dict(original)
    state.run_id=saved["run_id"]
    retry.capture(state,cfg,{"outcome":"不合格","is_lesson":False},cfg["saved"])
    assert state.retry_context and not state.retry_context["restriction"]
    def recorded_forecast(ctx,obs):
        assert obs==recorded["observed"] and obs["rank"]==6
        return recorded["forecast"]
    monkeypatch.setattr(retry,"_evaluate",recorded_forecast)
    run=Offline(tmp_path,[actual(11008),actual(11008),actual("afterretry"),actual("afterretry")])
    guard=p.ProduceGuard()

    async def submit(screen):
        view=await run.scene()
        report={"screen":screen}
        reviewed=await retry.review(run,tmp_path,state,guard,view,report)
        tap=report["planned_tap"]
        assert tap["final_retry"]
        await p.guarded_tap(run,guard,reviewed,p._el_for_planned_tap(reviewed,tap),tap["reason"],
                            point=tuple(tap["point"]),state=state,data_dir=tmp_path,verified_retry=True)
    asyncio.run(submit("exam_ranking"))
    assert state.retry_context["pending_ticket"]
    asyncio.run(submit("setup_modal"))
    assert run.actions==["再挑戦","決定"]
    assert state.retry_entry=={"drinks":cfg["drinks"],"stamina":36}
    assert len(list((tmp_path/"produce/retries").glob("*.json")))==2
    assert state.retry_context is None


def linked_result(tmp):
    source=checkpoint("195812")
    saved=json.loads(source.read_text())
    runs=tmp/"produce/runs"
    runs.mkdir(parents=True)
    (tmp/"produce/reviews").mkdir()
    for key in [*saved["campaign_sources"],source.stem]:
        shutil.copyfile(RUNS/(key+".json"),runs/(key+".json"))
    claim=retry._claim_path(ROOT,saved["campaign_origin"])
    dest=retry._claim_path(tmp,saved["campaign_origin"])
    dest.parent.mkdir(parents=True,exist_ok=True)
    for path in (claim,claim.with_suffix(".confirmation.json")):
        assert dest.with_name(path.name).is_file()
    trace=file("road/traces/*-1797104494.jsonl")
    (tmp/"road/traces").mkdir(parents=True)
    shutil.copyfile(trace,tmp/"road/traces"/trace.name)
    rollover=json.loads((REVIEWS/(source.stem+".rollover.json")).read_text())
    assert rollover["trace"]==trace.name and rollover["origin"]==saved["campaign_origin"]
    # Rebuild the pointer only. Active battle storage may belong to a later game.
    (tmp/"road/current.json").write_text(json.dumps({"trace":trace.name,"stage_key":"produce-final","idol":IDOL}))
    return source.stem


def post_frames():
    # The production ranking button was independently recovered from its
    # orange-pill crop. Reconstruct only this missing element from the journal.
    path,rank=actual(11529)
    _,button=journal_action("次へ",14,"")
    rank.elements.append(button.elements[-1])
    return [actual(11419),actual(11420),actual(11475),actual(11476),
            actual("w18titleafter"),actual("w18titleafter"),actual(11517),
            (path,rank),actual(11531),actual(11537),actual(11595),
            actual(11601),actual(11602),actual(11602),journal_action("生成",89,"MEMORY"),
            journal_action("生成",89,"MEMORY"),
            actual(11620),actual(11621),actual("w18complete")]


def synthetic_home():
    # A post-completion Home check is synthetic. No Home image was archived.
    return View([El("button",box,label,"primary") for box,label in [
        ((.5,.78,.2,.04),"プロデュース"),((.8,.12,.2,.04),"ミッション"),((.8,.2,.2,.04),"プレゼント")]],time.time())


def test_rollover_to_completion(tmp_path,monkeypatch):
    recorded_retry(tmp_path,monkeypatch)
    run=Offline(tmp_path,[*post_frames(), actual("w18complete"), (None,synthetic_home())])
    run.args["resume_campaign"]=linked_result(tmp_path)
    result=asyncio.run(p.produce_play(run))
    assert run.actions==["×タイトルへ","+ TAP TO START +","ログインボーナス","再開する","次へ",
                         "プロデュース 終了","TAPで次へ","TAPで次へ","次へ","決定","生成","TAP","次へ","次"],result
    assert result.startswith("produce complete:")
    stored=json.loads(max((tmp_path/"produce/runs").glob("*.json"),key=lambda file:file.stat().st_mtime_ns).read_text())
    assert stored["memory_generated"] and stored["final_score"]==13607 and stored["status"]=="done"
    evidence = stored["history"][-1]
    assert evidence["home_after_exit"]["observed"] and evidence["planned_tap"] is None
    assert evidence["home_after_exit"]["home_ts"] > evidence["home_after_exit"]["summary_ts"]
    home = synthetic_home()
    state=p.ProduceState.from_dict(stored)
    assert state.post_produce
    report=p.scout_scene(home,state)
    assert report["planned_tap"] is None and report["recommendation"]["action"]=="finish"


def test_changed_payment_and_destructive_prompt_never_commit(tmp_path,monkeypatch):
    recorded_retry(tmp_path,monkeypatch)
    run=Offline(tmp_path,[])
    run.args["resume_campaign"]=linked_result(tmp_path)
    # Replace the saved ordinary photo-save prompt by a destructive disturbance.
    path,blocked=actual(11602)
    blocked.elements.append(El("text",blocked.elements[0].box,"既存のメモリーを上書き"))
    run.frames=iter([*post_frames()[:12],(path,blocked)])
    result=asyncio.run(p.produce_play(run))
    assert "existing memory needs review" in result
    assert "決定" not in run.actions and "生成" not in run.actions
    _,prompt=actual("afterretry")
    prompt.elements.append(El("text",prompt.elements[0].box,"ジュエル消費"))
    assert not retry._payment(prompt)


@pytest.mark.parametrize("fault", ["stale", "modal", "missing", "timeout"])
def test_exit_evidence_never_replays_input(fault):
    from gk.agent import day_reset
    from gk.agent.actions import Failed

    home = synthetic_home()
    summary_ts = home.ts - 1
    if fault == "stale":
        home.ts = summary_ts
    if fault == "modal":
        home.elements.append(El("dialog", home.elements[0].box, "上書き"))
    if fault == "missing":
        home.elements.clear()

    async def read(want, what):
        if fault == "timeout":
            raise Failed("offline timeout")
        assert not want(home)
        return home

    assert asyncio.run(day_reset.observe_exit(SimpleNamespace(scene=read), summary_ts)) == {
        "observed": False, "summary_ts": summary_ts}
