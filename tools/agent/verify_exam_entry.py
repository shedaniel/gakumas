"""Re-read one saved final. Preserve all earlier observations and all run archives."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import subprocess
from functools import cache

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"server"))
from gk.agent import exam_entry, weekly
from gk.agent.reader import Reader
from gk.config import CONFIG


def correction(data, run_id, prefix, *, persist=False):
    chain = weekly.load_segments(data, run_id)
    old, record = chain[-2:]
    spec = old.get("last_battle_spec") or {}
    handoff = record["history"][0]
    entered = old["history"][-1]
    if (not old.get("campaign_origin") or spec.get("kind") != "final" or spec.get("week") != 18
            or handoff.get("resume_exam") != old["run_id"] or handoff.get("week") != 18
            or any(e.get("screen") != "lesson_or_exam" or e.get("planned_tap") for e in (entered, handoff))
            or entered["stats"] != handoff["stats"] or not weekly._valid_result(old.get("midterm_result"))):
        raise ValueError("requires an explicitly linked final handoff")
    directory = data / "produce/reviews"
    def archive(name):
        path = directory / f"{prefix}{name}.json"
        return json.loads(path.read_text())
    first, judge, reconfirm = (archive(k) for k in ("opening", "judge", "hud"))
    if not old["started_at"] <= first["ts"] < judge["ts"] <= entered["ts"] < reconfirm["ts"] < handoff["ts"]:
        raise ValueError("observation outside the verified entry interval")
    image = cv2.imread(str(directory / f"{prefix}opening.jpg"))
    reader = Reader(url="")
    readings = [exam_entry.opening(reader(cv2.resize(image, None, fx=s, fy=s)), record["idol"]) for s in (1.,1.5)]
    if readings[0] != readings[1]:
        raise ValueError("inconsistent image readings")
    stats, pct = readings[0]
    axis_map = {"ビジュアル":"vi","ダンス":"da","ボーカル":"vo"}
    for hud in (judge, reconfirm):
        texts = [e.get("text") for e in hud["payload"]["elements"]]
        axes = [k for n,k in axis_map.items() if n in texts]
        if len(axes) != 1 or str(spec["turns"]) not in texts or f"{pct[axes[0]]}%" not in texts:
            raise ValueError("missing matching opening turn HUD")
    if not all(stats[k] >= entered["stats"][k] for k in weekly.AXES):
        raise ValueError("stat regression")
    saved = weekly.read_saved(data, record)
    prior = [r for r in saved if r["week"] < 18]
    current = [r for r in saved if r["week"] == 18]
    if len(current) != 1 or current[0]["source_run"] not in (record["run_id"], old["run_id"]):
        raise ValueError("missing prior exam estimate")
    growth, equipped = weekly._context(old)
    obs = weekly.observation(dict(handoff, stats=stats), record, prior, midterm=old["midterm_result"],
                             growth=growth, equipped=equipped, triggers=old["challenge_triggers"], battle=spec)
    if not obs or obs["stats"] != stats:
        raise ValueError("stale or conflicting exam history")
    obs["assumptions"].append("verified_final_entry")
    result = weekly.estimate(obs, "live")
    result["entry_evidence"] = dict(kind="final", idol=old["idol"], origin=old["campaign_origin"],
        midterm=old["midterm_result"], observed=stats, prior=entered["stats"], combat_pct=pct,
        captured=first["ts"], confirmed=reconfirm["ts"], source=prefix+"opening.jpg")
    if persist:
        weekly.write_saved(data, record, prior+[result])
        assert weekly.read_saved(data, record) == prior+[result]
    return result


def score_cutoffs(result):
    """Hold rank fixed. Apply placement rewards, no unconfirmed support credits."""
    obs = result["entry_evidence"]
    mid = obs["midterm"]
    grader = ROOT / "target/debug/examples/grade_observation"
    @cache
    def grade(place, points):
        payload = {"pre_final_stats": [obs["observed"][k] for k in weekly.AXES],
                   "midterm": {"rank": mid["midterm_rank"], "score": mid["midterm_score"]},
                   "final_exam": {"rank": place, "score": points}, "evaluation": 0}
        response = subprocess.check_output([grader], input=json.dumps(payload), text=True)
        return json.loads(response)["estimated_post_final"]["total"]
    out = {}
    for rank in (1, 2, 3):
        out[rank] = {}
        for target in (16000, 18000, 20000, 23000):
            lo, hi = 0, 2_000_000
            if grade(rank, hi) < target:
                out[rank][target] = None
                continue
            while lo < hi:
                mid_score = (lo+hi)//2
                if grade(rank, mid_score) >= target:
                    hi = mid_score
                else:
                    lo = mid_score+1
            assert lo == 0 or grade(rank, lo-1) < target <= grade(rank, lo)
            out[rank][target] = lo
    return out


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run")
    p.add_argument("prefix",help="stem preceding opening.jpg, judge.json and hud.json in produce/reviews")
    p.add_argument("--write-sidecar",action="store_true")
    p.add_argument("--cutoffs", action="store_true", help="query the Rust grade_observation calculator by rank")
    args=p.parse_args()
    matches=[f for f in (CONFIG.data/"produce/runs").glob("*.json") if f.stem.startswith(args.run)]
    if len(matches)!=1 or Path(args.prefix).name != args.prefix:
        p.error("expected a single matching segment and a plain file prefix")
    result = correction(CONFIG.data, matches[0].stem, args.prefix, persist=args.write_sidecar)
    print(json.dumps(result,ensure_ascii=False))
    if args.cutoffs:
        print(json.dumps(score_cutoffs(result)))
