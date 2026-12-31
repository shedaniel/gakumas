#!/usr/bin/env python3
"""Read-only deployment check. Optional --stage only writes an inert, private plan."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import io
import logging
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "tools/exam")]
ROLES = ("actions", "perception")
from gk.agent.supervised import ARGUMENTS,DANCE,storage as reserve
SO = ROOT / "target/release/libgk_py.so"
TERMINAL_SO = ROOT / "tmp/terminal-live/release/libgk_py.so"


def terminal_settings():
    if os.environ.get("GK_PY_SO") != str(TERMINAL_SO):
        return {}
    opts = {"GK_PY_SO": str(TERMINAL_SO)}
    origin = os.environ.get("GK_TERMINAL_ORIGIN")
    if origin:
        if (Path(origin).name != origin or any(c.isspace() or c in '%"\\' for c in origin)
                or not (ROOT / "data/produce/runs" / (origin + ".json")).is_file()):
            raise ValueError("unknown migration origin")
        opts["GK_TERMINAL_ORIGIN"] = origin
    return opts



def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint():
    h = hashlib.sha256()
    for path in [TERMINAL_SO if terminal_settings() else SO, DANCE, *sorted((ROOT/"server/gk").rglob("*.py")),
                 *sorted((ROOT/"server/gk/exam/rules").glob("*.json"))]:
        h.update(str(path.relative_to(ROOT)).encode() + b"\0" + digest(path).encode())
    return h.hexdigest()


def settings(role, revision):
    env = {"GK_PRODUCE_EVIDENCE": "full", "GK_PRODUCE_SNAPSHOT": revision}
    if role == "actions":
        env.update(terminal_settings())
        env.update(GK_W17_FORECAST="1", GK_SUPERVISED_AGITATO="1", GK_DANCE_SHA256=digest(DANCE))
    return env


def staged_files(revision):
    names = {}
    for role in ROLES:
        conf = ["[Service]", "UnsetEnvironment=PYTHONPATH GK_PY_SO GK_DISTILL_POLICY"]
        conf += [f"Environment={k}={v}" for k,v in settings(role,revision).items()]
        if role == "actions" and terminal_settings():
            conf[1] = "UnsetEnvironment=PYTHONPATH GK_DISTILL_POLICY"
        names[f"gk-{role}.conf"] = "\n".join(conf) + "\n"
    names["plan.json"] = json.dumps({
        "snapshot": revision, "arguments": dict(ARGUMENTS,dry_run="1"), "candidate_sha256": digest(DANCE),
        "launch_authorized": False, "unattended": False,
    }, ensure_ascii=False, indent=2)+"\n"
    return names


def stage(directory, revision):
    require("systemd" not in directory.resolve().parts and not directory.name.endswith(".d"),"stage outside unit search paths")
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, content in staged_files(revision).items():
        with (directory/name).open("x") as out:
            out.write(content)


def capture_smoke():
    import numpy as np
    from gk.agent import produce, produce_evidence as ev
    # A disposable data tree outside GK_DATA. No Run or game transport.
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, GK_PRODUCE_EVIDENCE="full"):
        root=Path(tmp)
        rec=ev.Recorder.start(root, produce.ProduceState("smoke",dry_run=False))
        require(rec and rec.full,"full recorder unavailable")
        try:
            raw={"ts":time.time(),"elements":[dict(kind="text",text="ミッション",box=[0,0,1,1])]}
            request=rec.request()
            require(request and request["mode"]=="full","no image request")
            frame=np.zeros((960,540,3),np.uint8)
            raw["produce_frame"]=ev.perception_image(root,request,raw,frame)
            rec.scene(produce._as_view(raw),raw)
        finally:
            rec.close()
        rows=[json.loads(line) for line in (rec.folder/"events.jsonl").read_text().splitlines()]
        scene, = [r for r in rows if r["event"]=="scene"]
        require(rows[0]["mode"]=="full" and rows[0]["version"]==1 and rows[-1]["event"]=="end"
                and rows[-1]["dropped"]==0 and not rows[-1]["omitted"]
                and scene["image"] and digest(rec.folder/scene["image"]["file"])==scene["image"]["sha256"]
                and not rec.folder.stat().st_mode & 0o077 and not (rec.folder/".active").exists(),
                "scene, image link, private permissions or close failed")
    return "full v1 local scene and image verified in disposable storage"


def candidate():
    import agitato_candidate
    from gk.agent import produce
    with contextlib.redirect_stdout(io.StringIO()):
        agitato_candidate.verify()
    d=json.loads(DANCE.read_text())
    require(d["idol"]==ARGUMENTS["idol"] and d["preset_slot"]==20 and
            d["plan"]==ARGUMENTS["plan"] and str(agitato_candidate.CANDIDATE)==ARGUMENTS["loadout"],
            "wrong dance candidate")
    require(Path(produce.__file__).resolve()==ROOT/"server/gk/agent/produce.py","wrong controller import")
    return dict(path=str(DANCE), supports=[s["id"] for s in d["supports"]],
                memories=[m["idx"] for m in d["memories"]], rental_unverified=d["rental_support"]["id"],
                challenge_unverified=d["challenge"])


def check_loadout(path: Path, data: Path) -> dict:
    """Offline formation smoke test with disposable campaign evidence and a real Rust rollout."""
    from gk.agent import produce, slot20, terminal
    from gk.config import runs_dir

    winner = slot20.load_winner(path, data / "inventory", master_dir=data / "master")
    info = produce.exact_idol(winner.idol)
    require(info and info.id == winner.setup.get("idol_id", info.id), "unknown or mismatched idol")
    problems = slot20.plan_problems(winner, info.plan, master_dir=data / "master")
    require(not problems, "; ".join(problems))
    require(winner.setup.get("preset_slot", 20) == slot20.TARGET_PRESET, "wrong preset")
    with tempfile.TemporaryDirectory() as tmp:
        origin = "offline-preflight"
        state = produce.ProduceState(origin, idol=winner.idol, plan=info.plan, campaign_origin=origin,
                                     week=1, stamina=45, max_stamina=45, p_points=80,
                                     deck=produce._starter_deck_for(info.plan, "legend",
                                                                    signature_card=info.signature_card_name,
                                                                    family=info.family or info.specialty))
        state.run_data_dir = Path(tmp)
        start = dict(run_id=origin, idol=winner.idol, dry_run=False, terminal_setup=winner.setup,
                     history=[dict(recommendation=dict(action="start_produce", challenge_empty_slots=0),
                                   planned_tap=dict(label="プロデュース開始"))])
        (runs_dir(tmp, mkdir=True) / f"{origin}.json").write_text(json.dumps(start))
        setup = terminal.setup_for(state)
        require(setup["memories"] == winner.bound_setup()["memories"], "terminal and picker disagree")
        report = terminal.evaluate(state, [{"kind": "save"}], deals=1)
        require(len(report["ranked"]) == 1 and report["best_index"] == 0, "missing Rust result")
    return dict(idol=winner.idol, plan=info.plan, plan_problems=problems,
                memories=[(m["idx"], m["card"]["name"]) for m in setup["memories"]],
                produce_terminal=report["policy"])


def storage(data):
    for name in ("produce","produce/retries","produce/runs","road/traces"):
        path=data/name
        require(path.is_dir() and os.access(path,os.W_OK|os.X_OK),f"cannot persist {name}")
    free=reserve(data)
    return {"free_GiB":free//1024**3, "prior_retry_files":len(list((data/"produce/retries").glob("*.json")))}


def safety():
    from gk.agent import produce_guard as guard
    from gk.exam import _rust
    lib=_rust.load()
    require(Path(lib.__file__).resolve()==(TERMINAL_SO if terminal_settings() else SO),"unexpected native library")
    for words, label in [(["ジュエル消費確認","ジュエルを100使用しますか？"],"はい"),
                          (["AP回復","APが不足しています"],"回復する"),
                          (["ショップ","プレミアムパス","¥3,000"],"購入する"),
                          (["開始確認"],"獲得量上昇アイテム"),(["メモリー変換"],"変換する")]:
        try:
            guard.check_tap(words,label,"offline guard probe")
        except guard.GuardBlocked:
            continue
        raise ValueError(f"guard did not refuse {label}")
    return {"release_sha256":digest(TERMINAL_SO if terminal_settings() else SO),"blocked_probes":5}


def command(*args):
    return subprocess.check_output(args,text=True,timeout=8,stderr=subprocess.DEVNULL)


def service(role,data,revision):
    unit=f"gk-{role}.service"
    raw=command("systemctl","--user","show",unit,"-p","MainPID","-p","InvocationID","-p","ActiveState")
    props=dict(line.split("=",1) for line in raw.splitlines())
    require(props["ActiveState"]=="active" and int(props["MainPID"])>0,"not running")
    proc=Path("/proc")/props["MainPID"]
    require((proc/"cwd").resolve()==ROOT/"server","wrong checkout")
    # The user environment may contain secrets. Only check deployment settings.
    keys=set(settings(role,revision))|{"GK_DATA","GK_BACKEND","GK_PY_SO","PYTHONPATH","GK_DISTILL_POLICY"}
    env={key:value for row in (proc/"environ").read_text(errors="replace").split("\0")
         for key,_,value in [row.partition("=")] if key in keys}
    mismatches=[k for k,v in settings(role,revision).items() if env.get(k)!=v]
    mismatches += [k for k in ("GK_PY_SO","PYTHONPATH","GK_DISTILL_POLICY") if env.get(k) and k not in settings(role, revision)]
    if Path(env.get("GK_DATA",str(ROOT/"data"))).resolve()!=data.resolve():
        mismatches.append("GK_DATA")
    if env.get("GK_BACKEND","x11")!="x11":
        mismatches.append("GK_BACKEND")
    require(not mismatches,"reload required for "+", ".join(mismatches))
    lines=command("journalctl","--user","-o","cat","--no-pager","-u",unit,
                  "_SYSTEMD_INVOCATION_ID="+props["InvocationID"],"--grep=Produce evidence mode=")
    require("Produce evidence mode=full schema=1" in lines,"missing current recording startup receipt")
    return {"pid":int(props["MainPID"]),"mode":"full","schema":1}


def idle(seen):
    require(all(seen["layers"].get(k) for k in ("actions","perception","gamehost")),"a layer is offline")
    status=seen["status"]
    require(status["game"]["state"]=="stopped","game is not stopped")
    require(not status["capture"]["streams"],"active viewers")
    require(seen["action-queue"]["items"]==[],"pending actions")
    require(seen.get("action-run",{}).get("state","idle") in {"idle","failed","done","cancelled"},
            "controller busy")
    require(not seen.get("produce",{}).get("active"),"Produce active")
    return "game stopped, queue empty, no active controller or viewer"


async def gateway():
    import websockets
    seen={}
    async with websockets.connect("ws://127.0.0.1:7000/ws/rpc",max_size=32*1024**2,open_timeout=5) as ws:
        end=time.monotonic()+3
        while time.monotonic()<end:
            try:
                row=json.loads(await asyncio.wait_for(ws.recv(),.5))
            except asyncio.TimeoutError:
                continue
            require(row["topic"]!="input","input observed")
            seen[row["topic"]]=row["payload"]
    return idle(seen)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--stage",type=Path,help="write inert files only to a NEW directory")
    group.add_argument("--check-stage",type=Path,help="also verify the private staged files")
    group.add_argument("--check-loadout", type=Path, nargs="+", help="offline slot 20 and Rust checks only")
    opt=parser.parse_args()
    data=Path(os.getenv("GK_DATA",ROOT/"data")).resolve()
    result={"checks":{},"blocked":{},"launch_authorized":False,"unattended_proven":False,
            "live_evidence_verified":False}
    def check(name,fn):
        try:
            result["checks"][name]=fn()
        except Exception as exc:
            result["blocked"][name]=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
    if opt.check_loadout:
        for path in opt.check_loadout:
            check(str(path), lambda: check_loadout(path, data))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(result["blocked"]))
    revision=fingerprint()
    check("dance",candidate)
    guard_logger=logging.getLogger("gk.agent.produce_guard")
    guard_logger.disabled=True
    try:
        check("guards",safety)
    finally:
        guard_logger.disabled=False
    check("storage",lambda:storage(data))
    check("recorder",capture_smoke)
    if opt.stage and not result["blocked"]:
        check("staged",lambda:stage(opt.stage,revision) or str(opt.stage))
    if opt.check_stage:
        def compare():
            require(all((opt.check_stage/n).read_text()==s for n,s in staged_files(revision).items()),
                    "staged plan is stale or incomplete")
            return str(opt.check_stage)
        check("staged",compare)
    for name in ROLES:
        check(name,lambda:service(name,data,revision))
    check("idle",lambda:asyncio.run(gateway()))
    result["state"]="blocked" if result["blocked"] else "prepared_offline"
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return int(bool(result["blocked"]))


if __name__=="__main__":
    raise SystemExit(main())
