"""Opt-in constraints for the monitored Dance comparison. No transport or service control."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
import shutil

from gk.agent.scene import norm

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
    labels = [norm(e.text) for e in view.elements]
    if view.dialog or "獲得量上昇アイテム" not in "".join(labels):
        return "boost item panel not verified"
    controls = [e for e in view.elements if norm(e.text) in ("使う","使わない")]
    if len(controls)!=2 or len({e.box for e in controls})!=2:
        return "both boost controls must be visible"
    for e in controls:
        if e.state in ("selected","checked","active","primary") or e.badge:
            return "active or ambiguous boost item"
        if e.state!="unchecked" and norm(e.text)!="使わない":
            return "boost switch is not explicitly off"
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
                                          state=state)
                sent.add(kind)
            current = fresh
            continue
        if current.dialog:
            return current
        current = await run.scene(lambda v: v.ts > current.ts, "wait for Home after title", timeout=15)
    raise ValueError("title transition did not reach Home")
