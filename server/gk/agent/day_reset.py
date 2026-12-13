"""Guarded passage from the daily reset to the same final or result."""
from pathlib import Path
import json
import time

from gk.agent.scene import norm
from gk.agent import campaign_state,final_retry


def interruption(v):
    labels={norm(e.text) for e in v.elements}
    if not {"日付変更","日付が変わりました。"}<=labels:
        return None
    hits=[e for e in v.all("button") if norm(e.text) in ("×タイトルへ","タイトルへ","Xタイトルへ") and e.state=="secondary"]
    return hits[0] if len(hits)==1 else None


def evidence(root,st,source):
    if not source or Path(source).name!=source or st.campaign_parent!=source or st.week!=st.total_weeks:
        raise ValueError("no exact final segment")
    row=json.loads((root/"produce"/"runs"/(source+".json")).read_text())
    cur=json.loads((root/"road"/"current.json").read_text())
    if (row["status"]!="failed" or row["history"][-1]["screen"]!="lesson_or_exam"
            or row["last_battle_spec"]["kind"]!="final" or cur["stage_key"]!="produce-final"
            or cur["idol"]!=st.idol or Path(cur["trace"]).name!=cur["trace"]):
        raise ValueError("wrong final checkpoint")
    trace=root/"road"/"traces"/cur["trace"]
    play=json.loads(trace.read_text().splitlines()[-1])
    claim=final_retry._claim_path(root,st.campaign_origin).with_suffix(".confirmation.json")
    proof=json.loads(claim.read_text())
    if (play.get("turn")!=row["last_battle_spec"]["turns"] or play.get("turns_left")!=1
            or not row["started_at"]<=play["t"]<=row["updated_at"]
            or proof["origin"]!=st.campaign_origin or proof["run_id"] not in st.campaign_sources
            or proof["phase"]!="confirm" or proof["idol"]!=st.idol):
        raise ValueError("unverified final attempt")
    return {"source":source,"trace":cur["trace"],"origin":st.campaign_origin,"last":play["t"]}


def is_title(v):
    labels=[norm(e.text).upper() for e in v.elements]
    return any("VER." in t for t in labels) and any(
        "CRIWARE" in t or "BANDAI" in t or "プロデューサーID" in t for t in labels)


def step(v):
    if (target:=interruption(v)):
        return "reset", target
    labels=[norm(e.text) for e in v.elements]
    bonuses=[e for e in v.elements if norm(e.text)=="ログインボーナス" and e.kind in ("text","icon")]
    if (len(bonuses)==1 and any(t.upper()=="LOGINBONUS" for t in labels)
            and not v.dialog and not any("購入" in t or "消費" in t or "交換" in t for t in labels)):
        return "login",bonuses[0]
    if v.dialog:
        return None
    choices=[e for e in v.elements if norm(e.text).upper().strip("+◇✦◆・⋆*") in
             ("タップしてスタート","TAPTOSTART","タップでスタート")]
    if len(choices)==1 and is_title(v):
        return "title",choices[0]
    return None


async def recover(r,root,st,guard,source,view):
    from gk.agent import produce as p
    campaign_state.restore(root,st,expected_id=source,interrupted_battle=True)
    info=evidence(root,st,source)
    mark=root/"produce"/"reviews"/(source+".rollover.json")
    if mark.exists():
        if json.loads(mark.read_text())!=info:
            raise ValueError("day-change checkpoint differs")
    elif not interruption(view):
        raise ValueError("expected exact day-change screen")
    sent=set()
    blank=0
    for _ in range(90):
        if guard.classify(view).dangerous:
            raise ValueError("unsafe transition")
        event=step(view)
        if event and event[0] not in sent:
            label,target=event
            fresh=await r.scene(lambda v:v.ts>view.ts and (label!="title" or bool(step(v)) or not is_title(v)),"verify daily reset control",timeout=35)
            again=step(fresh)
            if (not again or again[0]!=label or (label!="title" and norm(again[1].text)!=norm(target.text))
                    or guard.classify(fresh).dangerous):
                view=fresh
                continue
            if st.dry_run:
                return fresh
            if not mark.exists():
                mark.parent.mkdir(exist_ok=True,parents=True)
                with mark.open("x") as out:
                    json.dump(info,out)
            await p.guarded_tap(r,guard,fresh,again[1],"return from daily reset to the existing final",
                                state=st,data_dir=root)
            sent.add(label)
            blank=0
            view=fresh
        elif not event:
            if p._campaign_reopen(view) or p.inspect_produce_screen(view,guard=guard).kind in ("result","exam_ranking"):
                return view
            if view.elements and not p._has_loading_text(view) and not is_title(view):
                blank+=1
                if blank>=10:
                    raise ValueError("unrecognized daily transition")
        view=await r.scene(lambda v:v.ts>view.ts,"wait for same final after daily change",timeout=18)
    raise ValueError("daily transition unresolved")


def completed(v):
    labels="".join(norm(e.text) for e in v.elements if e.kind in ("text","button"))
    return (not v.dialog and "プロデュース完了" in labels and "PLV" in labels.upper()
            and ("履歴" in labels or "アチーブメント" in labels))


def completion_next(v,frame):
    """Accept a clipped 次 label only on the completed Produce summary."""
    import cv2
    if not completed(v):
        return None
    choices=[e for e in v.all("button") if norm(e.text) in ("次","次へ") and e.state=="primary"]
    if len(choices)!=1:
        return None
    target=choices[0]
    history=[e for e in v.elements if "履歴" in norm(e.text) and e.centre[0]>target.centre[0]
             and abs(e.centre[1]-target.centre[1])<target.box[3]]
    if len(history)!=1:
        return None
    height,width=frame.shape[:2]
    x,y,w,h=(round(a*b) for a,b in zip(target.box,(width,height,width,height)))
    if not (0<=x<x+w<=width and 0<=y<y+h<=height and 2.3<w/h<4.5):
        return None
    orange=cv2.inRange(cv2.cvtColor(frame[y:y+h,x:x+w],cv2.COLOR_BGR2HSV),(4,160,215),(24,255,255))
    if (orange>0).mean()<.60:
        return None
    return target


def restore_completed(root,state,source):
    records=campaign_state.segments(root,state)
    if not records or records[-1]["run_id"]!=source:
        raise ValueError("not the latest result")
    last=records[-1]
    if (not campaign_state._identity(last,state) or last["status"]!="stopped"
            or not last["post_produce"] or not last["memory_generated"] or last["dry_run"]
            or last["week"]!=last["total_weeks"] or not last["final_score"]
            or len(last["history"])<2 or not last.get("campaign_origin")
            or any(e["screen"]!="result" or e.get("planned_tap") is not None for e in last["history"][-2:])):
        raise ValueError("not a verified pending completion")
    from gk.agent.produce import ProduceState
    if state.campaign_origin and state.campaign_origin != last["campaign_origin"]:
        raise ValueError("different campaign already attached")
    lineage = campaign_state._lineage(records, state)
    restored=ProduceState.from_dict(last)
    campaign_state.restore_inventory(state, restored, last)
    state.prior_history = [event for row in lineage for event in row.get("history", [])]
    state.resume_evidence = dict(restored.resume_evidence or {}, segment=source, drinks="persisted")
    state.final_rank,state.final_score=last.get("final_rank"),last["final_score"]
    state.post_produce=state.memory_generated=True
    state.campaign_origin=last["campaign_origin"]
    state.campaign_parent=source
    state.campaign_sources=[row["run_id"] for row in lineage]
    state.weekly_forecasts=restored.weekly_forecasts


def completed_trace(root, trace):
    """A day change can bypass the normal end marker. Ignore only an attested completed trace."""
    if not trace or Path(trace).name!=trace:
        return False
    root=Path(root)
    for marker in (root/"produce"/"reviews").glob("*.rollover.json"):
        try:
            info=json.loads(marker.read_text())
            if info.get("trace")!=trace or marker.name!=info["source"]+".rollover.json":
                continue
            for path in (root/"produce"/"runs").glob("*.json"):
                if path.stat().st_mtime<marker.stat().st_mtime:
                    continue
                result=json.loads(path.read_text())
                if (result.get("campaign_origin")==info["origin"] and
                        info["source"] in result.get("campaign_sources",[]) and result.get("status")=="done"
                        and not result.get("dry_run") and result.get("final_score") and result.get("memory_generated")):
                    return True
        except (KeyError,ValueError,TypeError,OSError):
            continue
    return False


async def observe_exit(run, summary_ts):
    """A bounded, read-only receipt, independent of completion and any future launch."""
    from gk.agent.actions import Failed
    from gk.agent.produce import classify_produce_screen

    def returned(view):
        return (view.ts > summary_ts and view.is_home and not completed(view)
                and classify_produce_screen(view) == "lobby")

    try:
        home = await run.scene(returned, what="Home after Produce")
    except (Failed, TimeoutError):
        return {"observed": False, "summary_ts": summary_ts}
    if not returned(home):
        return {"observed": False, "summary_ts": summary_ts}
    return {"observed": True, "summary_ts": summary_ts, "home_ts": home.ts,
            "controls": [home.find("プロデュース").text, (home.find("ミッション") or home.find("プレゼント")).text]}
