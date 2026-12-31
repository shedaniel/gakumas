"""Opt-in constraints for the monitored Dance comparison. No transport or service control."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
import re
from pathlib import Path
import shutil

from gk.agent.scene import like, norm
from gk.config import runs_dir

ROOT = Path(__file__).resolve().parents[3]
DANCE = ROOT / "tools/exam/agitato_dance_early.json"
RECORDING_BUDGET = 16 * 1024**3
RESERVE = 16 * 1024**3
ARGUMENTS = dict(scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス",
                 loadout=str(DANCE), target_preset="20", deals="32", think="1", max_steps="3000")


def enabled():
    return os.getenv("GK_SUPERVISED_AGITATO") == "1"


def storage(data):
    parent = data/"produce"
    folder = parent/"evidence"
    if folder.is_symlink() or folder.exists() and not folder.is_dir():
        raise ValueError("unsafe evidence directory")
    path = folder if folder.exists() else parent
    if not os.access(path, os.W_OK|os.X_OK):
        raise ValueError("cannot persist recording")
    free = shutil.disk_usage(path).free
    if free < RECORDING_BUDGET + RESERVE:
        raise ValueError("need 16 GiB for this segment plus 16 GiB to keep free")
    if any(folder.glob("*/.active")):
        raise ValueError("unclosed recording needs review")
    return free


def validate(data, args):
    """Before a live segment, including any fresh entry or named resume."""
    if any(str(args.get(key,"")) != value for key,value in ARGUMENTS.items()):
        raise ValueError("use the exact supervised Dance settings and absolute loadout path")
    if (os.getenv("GK_PRODUCE_EVIDENCE")!="full" or os.getenv("GK_W17_FORECAST")!="1"
            or os.getenv("GK_DANCE_SHA256")!=hashlib.sha256(DANCE.read_bytes()).hexdigest()):
        raise ValueError("recording, W17 comparison or candidate changed")
    storage(data)


def starts_campaign(report):
    label = norm((report.get("planned_tap") or {}).get("label", ""))
    return ((report.get("recommendation") or {}).get("action") == "start_produce"
            or "プロデュース開始" in label)


def boost_heading(view):
    """Return the unique verified boost-item panel heading element, or None."""
    if view.dialog:
        return None
    headings = [e for e in view.elements if norm(e.text) in ("獲得量上昇アイテム", "獲得量上昇")]
    if len(headings) != 1:
        return None
    heading = headings[0]
    x, y = heading.centre
    width, height = heading.box[2:]
    if norm(heading.text) == "獲得量上昇" and not any(
        norm(e.text) == "アイテム" and abs(e.centre[0] - x) < width / 2
        and 0 < e.centre[1] - y < 2 * height for e in view.elements
    ):
        return None
    return heading


def start_hold(view, report, recorder, raw):
    """Return a reason to withhold the AP start. Never toggle boost items."""
    if (report.get("recommendation") or {}).get("action") != "start_produce":
        return "start control outside the verified setup step"
    raw = raw or {}
    receipt = raw.get("produce_frame") or {}
    if (not recorder or not recorder.full or recorder.dropped or not recorder.last_scene
            or recorder.last_scene != view.ts or raw.get("ts") != view.ts
            or receipt.get("ts") != view.ts or receipt.get("run_id") != recorder.run_id
            or not re.fullmatch(r"scene-\d{3,4}\.png", receipt.get("file",""))):
        return "missing full recording of setup"
    try:
        path = recorder.folder/receipt["file"]
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != receipt.get("sha256"):
            return "setup recording does not match the current screen"
    except OSError:
        return "setup image unavailable"
    parsed = report["parsed"]
    before,after = parsed.get("ap_before"),parsed.get("ap_after")
    if before is None or after is None or not before>after>=0:
        return "unclear AP cost"
    headings = [e for e in view.elements if norm(e.text) in ("獲得量上昇アイテム", "獲得量上昇")]
    if view.dialog or len(headings) != 1:
        return "boost item panel not verified"
    heading = headings[0]
    x, y = heading.centre
    width, height = heading.box[2:]
    if norm(heading.text) == "獲得量上昇" and not any(
            norm(e.text) == "アイテム" and abs(e.centre[0]-x) < width/2
            and 0 < e.centre[1]-y < 2*height for e in view.elements):
        return "incomplete boost heading"
    controls = [e for e in view.elements if norm(e.text) in ("使う", "使わない")]
    if (len(controls) != 2 or len({e.box for e in controls}) != 2
            or any(not x < e.centre[0] <= x+3*width or abs(e.centre[1]-y) > 2*height for e in controls)):
        return "both boost controls must be visible beside the panel"
    for e in controls:
        if e.state in ("selected","checked","active","primary") or e.badge:
            return "active or ambiguous boost item"
    if not all(e.state=="unchecked" or norm(e.text)=="使わない" for e in controls):
        from gk.agent.boost_evidence import gray_ticks_off
        if not gray_ticks_off(path, controls):
            return "boost switch is not verified off"
    return None


async def from_title(run, first, state, guard):
    """Advance only a verified title and a clearly identified login bonus, never an empty area."""
    from gk.agent import day_reset, produce

    current = first
    sent = set()
    for _ in range(48):
        if current.is_home or produce._campaign_reopen(current):
            return current
        if guard.classify(current).dangerous:
            raise ValueError("blocked screen during title transition")
        event = day_reset.step(current)
        if event and event[0] in ("title", "login") and event[0] not in sent:
            kind, _ = event
            fresh = await run.scene(
                lambda v: v.ts > current.ts and (day_reset.step(v) is not None or not day_reset.is_title(v)),
                "second title or login observation", timeout=35,
            )
            other = day_reset.step(fresh)
            if other and other[0] == kind and not guard.classify(fresh).dangerous:
                await produce.guarded_tap(run, guard, fresh, other[1], f"verified {kind} transition",
                                          capability={"kind": "recover_title"}, state=state)
                sent.add(kind)
            current = fresh
            continue
        if current.dialog:
            return current
        current = await run.scene(lambda v: v.ts > current.ts, "wait for Home after title", timeout=15)
    raise ValueError("title transition did not reach Home")


def empty_rental_plus(view, frame):
    """The rental cell has dark artwork. Require its own add glyph, not the dim OCR button."""
    import cv2
    from gk.agent import produce, slot20
    from gk.agent.scene import El

    scene = produce._view_to_scene(view)
    grid = slot20.setup_slot_grid(scene, False)
    preset = slot20.preset_counter(scene)
    cells = [
        e for e in view.elements
        if ("レンタルのみ" in norm(e.text) or like(e.text, "レンタルのみ"))
    ]
    if view.dialog or not grid or not preset or preset[1:]!=(20,20) or len(cells)!=1:
        return None
    x0,y0,x1,y1=grid.cells[-1]
    cx,cy=cells[0].centre
    if not x0<cx<x1 or not y0<cy<y1:
        return None
    h,w=frame.shape[:2]
    left,top,right,bottom=round(x0*w),round(y0*h),round(x1*w),round(y1*h)
    white=(frame[top:bottom,left:right].min(axis=2)>215).astype("uint8")
    boxes=cv2.connectedComponentsWithStats(white)[2]
    crosses=[]
    for x,y,a,b,area in boxes[1:]:
        if not (.18*(bottom-top)<b<.46*(bottom-top) and .8*b<a<1.25*b and .15<area/(a*b)<.5):
            continue
        glyph=white[y:y+b,x:x+a]
        if (glyph.mean(axis=1).max()>.8 and glyph.mean(axis=0).max()>.8
                and abs(x+a/2-(right-left)/2)<.15*(right-left)):
            crosses.append(El("icon",((left+x)/w,(top+y)/h,a/w,b/h),"empty rental slot"))
    return crosses[0] if len(crosses)==1 else None


def challenge_explanation(view):
    """Recognize the read-only slot-unlock explanation above a setup page."""
    labels = [norm(e.text) for e in view.elements]
    close = [e for e in view.all("button") if norm(e.text)=="閉じる" and e.state=="secondary"]
    if (not view.dialog and len(close)==1 and "チャレンジPアイテム" in labels and "解放条件" in labels
            and "解放済み" in labels and any("レッスン" in t for t in labels)
            and all(e == close[0] or e.state in ("dim", "disabled") for e in view.all("button"))):
        return close[0]
    return None


async def leave_explanation(run, first, state, guard):
    from gk.agent import produce
    fresh=await run.scene(lambda v:v.ts>first.ts,"confirm read-only Challenge explanation")
    button=challenge_explanation(fresh)
    if button is None or guard.classify(fresh).dangerous:
        raise ValueError("changed Challenge explanation")
    await produce.guarded_tap(run, guard, fresh, button, "close verified read-only Challenge explanation",
                              capability={"kind": "cancel"}, lease="setup", state=state)
    return await run.scene(lambda v:v.ts>fresh.ts and not v.dialog and not challenge_explanation(v)
                          and any("選択" in e.text or "編成" in e.text for e in v.elements),
                          "return to the existing setup",timeout=20)


def rental_notice(v):
    labels=[norm(e.text) for e in v.elements]
    return (v.dialog and norm(v.dialog.text)=="レンタル可能"
            and "レンタルメモリーを編成せず次へ進みますか?" in labels
            and any("キャンセル" in norm(e.text) for e in v.all("button")))


def restore_setup(data, st, source, view):
    """Authorize either setup surface against the same closed, unspent segment."""
    from gk.agent import campaign_state

    rows = campaign_state.segments(data, st)
    if not rows or rows[-1]["run_id"] != source:
        raise ValueError("not the latest setup segment")
    previous = rows[-1]
    history = previous["history"]
    if (not campaign_state._identity(previous, st) or previous.get("campaign_origin")
            or previous["status"] != "stopped" or not previous["slot20_done"].get("step3_memory")
            or not history or any(h.get("screen") not in ("setup_wizard", "setup_modal")
                                  or starts_campaign(h) for h in history)):
        raise ValueError("missing unspent memory setup")

    folder = data / "produce/evidence" / source
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    run = (runs_dir(data) / (source + ".json")).read_bytes()
    if (not events or (folder / ".active").exists() or json.loads(run) != previous
            or events[0]["event"] != "start" or events[0]["mode"] != "full"
            or events[0]["run_id"] != source or events[-1]["event"] != "end"
            or events[-1]["run_id"] != source or events[-1]["status"] != "stopped"
            or events[-1]["dropped"] != 0 or events[-1].get("omitted", {}).get("unlinked_tap")
            or events[-1]["run_sha256"] != hashlib.sha256(run).hexdigest()
            or any(e["seq"] != i for i, e in enumerate(events, 1))
            or not view.ts > max(previous["updated_at"], events[-1]["ts"], *(h["ts"] for h in history))):
        raise ValueError("incomplete or stale setup recording")
    for event in events[1:-1]:
        if event["event"] in ("start", "end"):
            raise ValueError("multiple setup recordings")
        if event["event"] == "decision" and starts_campaign(event):
            raise ValueError("previous start decision")
        if event["event"] == "input":
            label = (event.get("target") or {}).get("text")
            if event["kind"] == "poke" or (event["kind"] == "tap" and
                    (not label or "プロデュース開始" in norm(label))):
                raise ValueError("unverified or previous start input")

    memories = json.loads(DANCE.read_text())["memories"]
    expected = [dict(idx=m["idx"], plan=m["plan"], idol_card_id=m["idol_card_id"],
                     phase="EndAuditionMid" if m["card"]["after_midterm"] else "ProduceStart")
                for m in memories]
    targets = [e["intended"] for e in events if e["event"] == "setup" and e["stage"] == "step3_memory"]
    if targets != [expected]:
        raise ValueError("memory receipt mismatch")
    if final_setup(view):
        names = Counter(norm(m["card"]["name"]) for m in memories)
        if Counter(norm(e.text) for e in view.all("tile") if e.tile_class != "item") != names:
            raise ValueError("final memory identities differ")
    elif not rental_notice(view):
        raise ValueError("missing verified setup surface")
    st.slot20_done["step3_memory"] = True
    st.prior_history = list(history)


def final_setup(view):
    labels=[norm(e.text) for e in view.elements]
    return ("4.開始確認" in labels and "[Agitato]" in labels and
            any("プロデュース開始" in t for t in labels) and not view.dialog)
