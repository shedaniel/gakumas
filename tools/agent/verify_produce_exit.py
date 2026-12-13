"""Verify a recorded completion → Home transition, independently of the historical gate."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import day_reset, produce
from gk.agent.scene import View, norm


def require(test, reason):
    if not test:
        raise ValueError(reason)


def matching_point(actual, expected):
    return (len(actual) == len(expected) == 2
            and all(math.isclose(a, b, abs_tol=0.0001) for a, b in zip(actual, expected)))


def evidence(run):
    require(run["status"] == "done" and run["dry_run"] is False
            and run.get("memory_generated") is True and run.get("final_score")
            and run.get("post_produce") is True, "missing completed live result")
    require(len(run["history"]) >= 2, "missing post-exit observation")
    result, home = run["history"][-2:]
    signal = home.get("home_after_exit") or {}
    require(result["screen"] == "result" and result["dry_run"] is False
            and home["screen"] == "lobby" and home["dry_run"] is False
            and home["step"] == result["step"] + 1 and home["planned_tap"] is None
            and home["recommendation"]["action"] == "observe_home"
            and signal.get("observed") is True, "no linked fresh Home")
    target = result["planned_tap"] or {}
    require(norm(target.get("label", "")) in ("次", "次へ"), "missing exit control")
    audit = run["guard_audit"][-1]
    require(audit["decision"] == "allow" and audit["label"] == target["label"]
            and audit["reason"] == target["reason"], "exit not authorized")
    require(run["started_at"] <= signal["summary_ts"] <= result["ts"] <= audit["ts"]
            < signal["home_ts"] <= home["ts"] <= run["updated_at"], "inconsistent receipt times")
    return signal, target, audit["ts"]


def verify_views(summary, home, target, signal):
    require(summary.ts == signal["summary_ts"] and day_reset.completed(summary),
            "missing completed summary scene")
    controls = [el for el in summary.elements if el.kind in ("button", "text")
                and el.text == target["label"] and el.state not in ("disabled", "dim")
                and matching_point(el.centre, target["point"])]
    require(len(controls) == 1, "missing or ambiguous exit control")
    require(home.ts == signal["home_ts"] and home.is_home and not day_reset.completed(home)
            and produce.classify_produce_screen(home) == "lobby", "no fresh Home scene")
    require(signal["controls"] == [home.find("プロデュース").text,
                                   (home.find("ミッション") or home.find("プレゼント")).text],
            "Home controls disagree")


def verify(data, run_id):
    require(run_id and Path(run_id).name == run_id and run_id not in (".", ".."), "invalid run ID")
    base = Path(data) / "produce"
    raw = (base / "runs" / f"{run_id}.json").read_bytes()
    run = json.loads(raw)
    require(run["run_id"] == run_id, "wrong run")
    signal, target, approved = evidence(run)
    summary = home = tap = end = step = None
    with (base / "evidence" / run_id / "events.jsonl").open() as events:
        for index, line in enumerate(events, 1):
            row = json.loads(line)
            kind = row["event"]
            require(end is None and row["seq"] == index, "missing, repeated or trailing event")
            if index == 1 or kind == "start":
                require(index == 1 and kind == "start" and row["run_id"] == run_id
                        and row.get("version") == 1, "invalid recording start")
            elif kind == "end":
                end = row
            elif kind == "scene":
                scene = row["scene"]
                if scene["ts"] == signal["summary_ts"]:
                    require(summary is None and home is None, "duplicate summary")
                    summary = View.parse(scene)
                    step = row["step"]
                elif scene["ts"] == signal["home_ts"]:
                    require(tap is not None and home is None and row["step"] == step + 1,
                            "missing or repeated Home transition")
                    home = View.parse(scene)
            elif kind == "input" and summary is not None:
                require(tap is None and home is None and row["kind"] == "tap"
                        and row["step"] == step, "extra or unexpected input")
                tap = row["sent_at"]
    require(end and end["run_id"] == run_id and end["status"] == "done"
            and end["run_sha256"] == hashlib.sha256(raw).hexdigest(), "missing or mismatched recording end")
    require(end["dropped"] == 0, "recording dropped evidence")
    require(summary and home and tap is not None and approved <= tap < home.ts, "no ordered exit and Home")
    verify_views(summary, home, target, signal)
    return {"run_id": run_id, "summary_ts": summary.ts, "exit_ts": tap, "home_ts": home.ts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="exact completed Produce filename without .json")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    try:
        proof = verify(args.data, args.run_id)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as exc:
        print(f"Home unverified · {exc}", file=sys.stderr)
        return 1
    print("Verified recorded exit to Home only. Unattended campaign completion remains separate.")
    print(json.dumps(proof, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
