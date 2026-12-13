"""Offline replay of a linked Produce. No transport, input or network calls."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(Path(__file__).parent)]
from gk.config import CONFIG
from gk.exam import _rust, rulelang, traces
import replay_battle
import replay_weeks
import verify_produce_exit


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",",":"))


def chain(data, selector):
    """Only explicit links, including older snapshots covered by an exact later source list."""
    records = {}
    for p in sorted((data/"produce/runs").glob("*.json")):
        if p.name.startswith(".") or p.is_symlink():
            continue
        record = json.loads(p.read_text())
        if record.get("dry_run") is not False:
            continue
        require(p.stem==record["run_id"], "run filename mismatch")
        records[p.stem] = record
    require(records, "no live campaigns")
    if selector == "latest":
        start = max(records,key=lambda k: records[k]["started_at"])
    elif selector in records:
        start = selector
    else:
        hits = [key for key in records if key.startswith(selector)]
        require(selector and len(hits)==1,"ambiguous or missing run prefix")
        start = hits[0]
    related = {start}
    while True:
        more = {k for k,r in records.items() if r.get("campaign_parent") in related
                or related.intersection(r.get("campaign_sources") or [])}
        if more <= related:
            break
        related |= more
    last = max(related,key=lambda k: records[k]["started_at"])
    ids = [last]
    while True:
        r = records[ids[0]]
        sources = r.get("campaign_sources") or []
        if sources:
            ids = sources+ids
            break
        parent = r.get("campaign_parent")
        if not parent:
            break
        require(parent in records and parent not in ids,"missing parent or cycle")
        ids.insert(0,parent)
    require(len(ids)==len(set(ids)) and related<=set(ids) and set(ids)<=records.keys(),
            "broken or forked lineage")
    rows = [records[k] for k in ids]
    for i, r in enumerate(rows):
        require(all(r.get(k)==rows[0].get(k) for k in ("idol","scenario","difficulty")),
                "mixed campaign identity")
        require(math.isfinite(r["started_at"]) and math.isfinite(r["updated_at"])
                and r["started_at"] <= r["updated_at"] and r["status"]!="running"
                and (not i or rows[i-1]["updated_at"]<=r["started_at"]), "overlap or running segment")
        require(not r.get("campaign_origin") or r["campaign_origin"]==ids[0],"wrong campaign origin")
        require(not r.get("campaign_parent") or (i and r["campaign_parent"]==ids[i-1]),"wrong parent")
        if "campaign_sources" in r:
            require(r["campaign_sources"]==ids[:i],"broken source prefix")
        first = (r.get("history") or [{}])[0]
        for label in ("resume_lesson","resume_exam"):
            if first.get(label):
                require(i and first[label]==ids[i-1],"unexpected resumed battle parent")
        if (receipt:=first.get("resume_shop")) and receipt.get("sources"):
            require(receipt["sources"]==ids[:i],"unexpected shop receipt lineage")
    return rows


def load(data, selector, unknown):
    runs = chain(data,selector)
    files = {}
    def add(path, key=None):
        require(path.is_file() and not path.is_symlink(),"missing or unsafe replay source")
        files[key or str(path.relative_to(data))] = path

    engine = Path(_rust.load().__file__).resolve()
    add(engine,"engine/release")
    for p in sorted(rulelang.rules_dir().glob("*.json")):
        add(p,"engine/"+p.name)
    for k,p in (("master",CONFIG.data/"master/produce_hajime_legend.json"),
                ("policy",CONFIG.data/"models/q_v2.npz"),("grader",ROOT/"target/debug/examples/grade_observation")):
        if p.is_file():
            add(p,"engine/"+k)
    for path in [*sorted((ROOT/"server/gk/exam").glob("*.py")),
                 *sorted((ROOT/"server/gk/agent").glob("*.py")),
                 Path(__file__),Path(replay_weeks.__file__),Path(replay_battle.__file__), Path(verify_produce_exit.__file__)]:
        add(path, "code/"+str(path.resolve().relative_to(ROOT)))
    links = defaultdict(set)
    proofs = defaultdict(list)
    evidence = {}
    for r in runs:
        key = r["run_id"]
        runfile = data/"produce/runs"/(key+".json")
        add(runfile)
        stream = data/"produce/evidence"/key/"events.jsonl"
        events = evidence[key] = []
        if not stream.exists():
            continue
        add(stream)
        for i,line in enumerate(stream.read_text().splitlines(),1):
            entry = json.loads(line)
            require(entry["seq"]==i and (not events or events[-1]["event"]!="end"),"broken evidence order")
            if i==1 or entry["event"]=="start":
                require(i==1 and entry["event"]=="start" and entry["version"]==1
                        and entry["run_id"]==key,"wrong evidence version or owner")
            if entry["event"]=="trace_digest":
                proofs[entry["file"]].append(entry)
            if entry["event"]=="trace":
                name = entry["file"]
                require(name==Path(name).name and name.endswith(".jsonl"),"unsafe trace link")
                ref = (key,entry["trace_ts"],entry["turn"])
                require(ref not in links[name],"duplicate trace link")
                links[name].add(ref)
            events.append(entry)
        if not events or events[-1]["event"]!="end":
            unknown("incomplete_evidence",run=key)
        else:
            end = events[-1]
            require(end["run_id"]==key and end["run_sha256"]==digest(runfile)
                    and end["status"]==r["status"],"evidence does not match saved run")
            if end.get("omitted"):
                unknown("recorder_omissions",run=key,counts=end["omitted"])
            if end.get("dropped"):
                unknown("dropped_evidence",run=key,count=end["dropped"])

    def owner(t):
        return next((r["run_id"] for r in runs if r["started_at"] <= t <= r["updated_at"]),None)

    candidates = []
    folder = data/"road/traces"
    names = set(links)
    # Legacy fallback requires timestamps inside actual active windows,
    # compatible filenames and configs. Never fill gaps by nearest timestamp.
    names.update(p.name for p in folder.glob("*-produce-*.jsonl")
                 if p.name.startswith(runs[0]["idol"]+"-produce-"))
    for name in sorted(names):
        path = folder/name
        if not path.exists():
            unknown("missing_trace", file=name)
            continue
        require(not path.is_symlink(),"trace symlink")
        raw = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        refs = [(owner(x["t"]),x["t"],x.get("turn")) for x in raw]
        if not links[name] and not any(x[0] for x in refs):
            continue
        add(path)
        if not raw or not all(x[0] for x in refs):
            unknown("trace_crosses_boundary",file=name)
            continue
        require(all(x[1]<=y[1] for x,y in zip(refs,refs[1:])),"out-of-order trace")
        require(links[name]<=set(refs),"trace timestamp link mismatch")
        if set(refs) != links[name]:
            unknown("timestamp_only_trace_links", file=name,count=len(set(refs)-links[name]))
        cfg_path = traces.snapshot_path(path)
        cfg = None
        if cfg_path.exists():
            add(cfg_path)
            cfg = json.loads(cfg_path.read_text())
            require(cfg.get("idol")==runs[0]["idol"] and str(cfg.get("stage_key","")).startswith("produce-"),
                    "wrong trace identity")
        if any(x.get("kind") not in traces.MARKS and not (isinstance(x.get("hud"),dict)
               and type(x.get("turn")) is int and "play" in x) for x in raw):
            unknown("unreadable_trace_record", file=name)
            continue
        candidates.append((raw[0]["t"],path,cfg))
    for name,records in proofs.items():
        path = folder/name
        require(path.name==name and (name in links or
                (name.endswith(".config.json") and name[:-12]+".jsonl" in links)), "unbound trace digest")
        if not path.exists():
            unknown("missing_hashed_trace",file=name)
            continue
        require(not path.is_symlink(), "trace symlink")
        content = path.read_bytes()
        for proof in records:
            n = proof["bytes"]
            require(type(n) is int and 0 <= n <= len(content) and
                    hashlib.sha256(content[:n]).hexdigest()==proof["sha256"],"trace prefix mismatch: "+name)
        if records[-1]["bytes"] != len(content):
            unknown("unhashed_suffix",file=name)
    return runs,evidence,sorted(candidates),files,owner


def estimate(data, runs, battles, files, unknown, diverge):
    last = runs[-1]
    mark = next((b.get("ranking") for b in reversed(battles) if b.get("stage")=="produce-final"),None)
    mid = last.get("midterm_result")
    if not mid or not mark or not all(type(mark.get(k)) is int for k in ("score","rank")):
        unknown("missing_grade_inputs")
        return None
    before = next((e for r in reversed(runs) for e in reversed(r["history"])
                   if e["screen"]=="lesson_or_exam" and e["week"]==last["total_weeks"]),None)
    grader = files.get("engine/grader")
    if not before or not grader or last["difficulty"]!="legend" or not last.get("final_score"):
        unknown("grade_unavailable")
        return None
    payload = dict(pre_final_stats=[before["stats"][k] for k in ("vo","da","vi")],
                   midterm=dict(score=mid["midterm_score"],rank=mid["midterm_rank"]),
                   final_exam=mark,evaluation=last["final_score"])
    result = json.loads(subprocess.check_output([grader],input=encode(payload),text=True,timeout=5))
    if result["observed_minus_estimate"]:
        diverge("grade_given_entry_stats",delta=-result["observed_minus_estimate"])
    return dict(assumption="entry_stats_without_unseen_end_rewards",inputs=payload,estimate=result)


def replay(data, selector, pinned=None):
    missing, differences = [], []
    def unknown(kind, **details):
        missing.append(dict(kind=kind,**details))
    def diverge(kind, **details):
        differences.append(dict(kind=kind,**details))
    runs, evidence, sources, files, owner = load(data, selector,unknown)
    def manifest():
        return dict(version=1,root=runs[0]["run_id"],latest=runs[-1]["run_id"],
                    files={k:digest(p) for k,p in sorted(files.items())})
    frozen = manifest()
    if pinned is not None and pinned != frozen:
        changed = [k for k in sorted(set(pinned["files"])|set(frozen["files"]))
                   if pinned["files"].get(k)!=frozen["files"].get(k)]
        raise ValueError("source manifest mismatch: "+", ".join(changed[:10]))
    for run,events in evidence.items():
        for row in events:
            if row["event"]=="manifest":
                changed = [key for key,value in row["on_disk_sha256"].items()
                           if value != frozen["files"].get("engine/"+key)]
                if changed:
                    unknown("capture_version_changed",run=run,files=sorted(changed))
    weeks = replay_weeks.replay(runs,evidence,unknown,diverge)
    battles = []
    for t,p,cfg in sources:
        try:
            battle = replay_battle.replay(p,cfg,owner,unknown,diverge)
            origin = next(r for r in runs if r["run_id"]==owner(t))
            seen = next((h for h in reversed(origin["history"]) if h.get("screen")=="lesson_or_exam"
                         and h["ts"]<=t),None)
            battle["week"] = (seen or origin)["week"]
            battle["week_source"] = "handoff" if seen else "segment"
            battles.append(battle)
        except (ValueError,KeyError,IndexError,RuntimeError,TypeError,AssertionError) as exc:
            unknown("replay_failed",file=p.name,reason=type(exc).__name__,detail=str(exc)[:180])
    if not battles:
        unknown("no_battles")
    last = runs[-1]
    grade = estimate(data,runs,battles,files,unknown,diverge)
    try:
        home = verify_produce_exit.verify(data,last["run_id"])
    except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError):
        unknown("home_unverified")
        home = None
    require(frozen==manifest(),"replay sources changed during analysis")
    first = min((x for x in differences if x["kind"]=="before_hud_correction"),
                key=lambda x:x["ts"],default=None)
    explained = [x for x in differences if x["kind"]=="explained_by_observed_draw"]
    differences = [x for x in differences if x["kind"]!="explained_by_observed_draw"]
    summary = dict(segments=len(runs),weeks=weeks["weeks"],attempts=len(battles),draw_explained=len(explained),
                   moves=sum(b["moves"] for b in battles),unknowns=len(missing),divergences=len(differences),
                   unknown_by_kind=dict(Counter(x["kind"] for x in missing)),
                   divergence_by_kind=dict(Counter(x["kind"] for x in differences)),
                   first_battle_difference=first,final_score=last.get("final_score"),home=home)
    return dict(summary=summary,manifest=frozen,weekly=weeks,battles=battles,grade=grade,
                divergences=differences,draw_explained=explained,unknown=missing)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",nargs="?",default="latest")
    p.add_argument("--repeat",type=int,default=1)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--manifest",type=Path)
    group.add_argument("--manifest-out",type=Path)
    a = p.parse_args()
    if a.repeat < 1:
        p.error("repeat must be positive")
    try:
        pinned = json.loads(a.manifest.read_text()) if a.manifest else None
        selector = pinned["latest"] if pinned and a.run=="latest" else a.run
        result = replay(CONFIG.data,selector,pinned)
        output = encode(result)
        for _ in range(a.repeat-1):
            require(encode(replay(CONFIG.data,selector,result["manifest"])) == output,
                    "repeat diverged")
        if a.manifest_out:
            with a.manifest_out.open("x") as f:
                print(encode(result["manifest"]),file=f)
        print(output)
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError) as exc:
        print(encode(dict(error=str(exc))),file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
