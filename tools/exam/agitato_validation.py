"""Run or audit held-out Agitato campaigns. See docs/setup.md for the protocol."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from agitato_rerolls import interval

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("GK_DATA", ROOT / "data")).resolve()
SIZES = {"smoke": 5, "baseline": 512, "pilot": 32, "confirmation": 512, "exploratory": 128}
ARMS = ("Current", "Cheapest", "Projected", "Evaluation")
MEDAL = "はつぼしメダル（橙）"
CUTS = {"SS+": 18000, "SSS": 20000, "SSS+": 23000}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def seeds(phase):
    # Fixed before observing any results. Arms share seeds only within a phase.
    return [int.from_bytes(hashlib.sha256(f"agitato-slot20-v1/{phase}/{i}".encode()).digest()[:8], "big")
            for i in range(SIZES[phase])]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(binary):
    files = [DATA / "models/q_v2.npz"]
    files += [DATA / f"master/{x}.json" for x in ("produce_hajime_legend", "cards", "supports", "memories", "customs")]
    files += sorted((ROOT / "server/gk/exam/rules").glob("*.json"))
    return {"executable": digest(binary), **{f"{p.parent.name}/{p.name}": digest(p) for p in files}}


def invoke(binary, arm, request, *, timeout=30):
    env = dict(os.environ, GK_DATA=str(DATA), RAYON_NUM_THREADS="1", GK_RUST_WORKERS="1")
    return json.loads(subprocess.check_output([binary, arm, str(request)], cwd=ROOT, env=env, timeout=timeout))


def publish(path, obj):
    # A killed worker can leave a temp file, never a torn or overwritten trial.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        json.dump(obj, out, ensure_ascii=False, allow_nan=False, sort_keys=True)
        out.write("\n")
    try:
        os.link(out.name, path)
    finally:
        os.unlink(out.name)


def compact(report, arm, seed):
    r = report["run"]
    expected = "Current" if arm == "Evaluation" else arm
    require(r["seed"] == seed and report["trial"]["policy"] == expected, "wrong seed or policy")
    fail = r["failed_week"]
    require(fail in (None, 10, 18), "unexpected termination")
    require([w["week"] for w in r["trace"]] == list(range(1, (fail or 18) + 1)), "incomplete weeks")
    reached = fail != 10
    exams = r["exams"]
    require([e["kind"] for e in exams] == (["midterm", "final"] if reached else ["midterm"]), "missing exam")
    for exam in exams:
        kind = exam["kind"]
        require(exam["rank"] == r[kind + "_rank"] and exam["score"] == r[kind + "_score"], "exam mismatch")
        require((exam["rank"] <= 3) == (fail != (10 if kind == "midterm" else 18)), "wrong pass flag")
    require(r["eval_breakdown"]["total"] == r["eval_score"], "evaluation mismatch")
    rare = report["final_rare"]
    if reached:
        require(report["reward"] == MEDAL and report["threshold"] == 21, "unexpected item")
        require(isinstance(rare, int) and 0 <= rare <= len(exams[-1]["deck"]), "invalid deck")
        require(f"midterm_item={MEDAL}" in r["trace"][9]["detail"], "medal not granted")
    else:
        require(rare is report["reward"] is report["threshold"] is None, "post-failure reward")
    spent = 0
    for d in r.get("offer_rerolls", []):
        require(d["budget_before"] == 5 - spent > 0, "invalid redraw budget")
        spent += d["replacement"] is not None
    return dict(seed=seed, failed_week=fail, evaluation=r["eval_score"], final=r["final_score"],
                rare=rare, redraws=spent, seconds=round(report["seconds"], 4))


def check_design(design):
    arm, phase = design["arm"], design["phase"]
    require(arm in ARMS and (phase != "baseline" or arm == "Current"), "invalid arm")
    require(phase != "exploratory" or arm in ("Current", "Evaluation"), "reserved exploratory seeds")
    require(design["seeds"] == seeds(phase), "modified schedule")
    config = design["config"]
    expected = dict(idol="葛城リーリヤ【Agitato】", producer_level=60, midterm_item=MEDAL, start_choice="Whey",
                    offer_rerolls=5, reward_policy="observed", deals=2, lesson_rollouts=8, exam_rollouts=128,
                    rank_by_evaluation=arm == "Evaluation", inner_workers=1, legacy_mechanics=False,
                    record_trace=True, use_battle_utility=True)
    require(all(config[k] == v for k, v in expected.items()), "unexpected simulation settings")
    require(len(config["opening_deck"]) == 7 and "眠気" not in config["opening_deck"], "invalid opening deck")


def read_trials(folder, complete=True):
    design = json.loads((folder / "design.json").read_text())
    schedule = seeds(design["phase"])
    check_design(design)
    reports = {}
    for file in sorted(folder.glob("trial-*.json")):
        seed = int(file.stem[6:])
        require(seed in schedule and seed not in reports, "foreign or duplicate seed")
        reports[seed] = json.loads(file.read_text())
    rows = [compact(reports[s], design["arm"], s) for s in schedule if s in reports]
    require(not complete or len(rows) == len(schedule), f"incomplete batch, {len(rows)}/{len(schedule)}")
    return design, rows, reports


def execute(args):
    start = time.monotonic()
    folder, binary = args.folder, args.binary.resolve()
    require(args.phase != "baseline" or args.arm == "Current", "reserved control seeds")
    design = dict(phase=args.phase, arm=args.arm, seeds=seeds(args.phase), hashes=inputs(binary),
                  config=invoke(binary, args.arm, "config"), workers=args.workers)
    check_design(design)
    if args.resume:
        previous, rows, _ = read_trials(folder, complete=False)
        require(previous == design, "changed inputs, cannot resume")
        done = {r["seed"] for r in rows}
    else:
        folder.mkdir(parents=True)
        publish(folder / "design.json", design)
        done = set()

    def trial(seed):
        report = invoke(binary, args.arm, seed)
        compact(report, args.arm, seed)
        publish(folder / f"trial-{seed}.json", report)

    pending = [s for s in design["seeds"] if s not in done]
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        tasks = [pool.submit(trial, s) for s in pending]
        try:
            for i, future in enumerate(concurrent.futures.as_completed(tasks), 1):
                future.result()
                if i == 1 or i % 16 == 0 or i == len(tasks):
                    print(f"{len(done)+i}/{len(design['seeds'])} in {time.monotonic()-start:.2f}s this session",
                          file=sys.stderr, flush=True)
        finally:
            for task in tasks:
                task.cancel()
    require(inputs(binary) == design["hashes"], "binary or data changed during run")
    _, rows, _ = read_trials(folder)
    print(json.dumps(dict(session_seconds=round(time.monotonic()-start, 2), resumed=len(done),
                          **summary(rows)), indent=2))


def metrics(row):
    passed = row["failed_week"] is None
    return {"pass": passed, **{g: passed and row["evaluation"] >= c for g, c in CUTS.items()},
            "medal": (row["rare"] or 0) >= 21}


def rate(k, n):
    return dict(k=k, n=n, pct=round(100*k/n, 2), wilson95=interval(k, n)) if n else None


def summary(rows):
    n = len(rows)
    rates = {key: rate(sum(metrics(r)[key] for r in rows), n) for key in metrics(rows[0])}
    finals = sum(r["failed_week"] != 10 for r in rows)
    values = sorted(r["evaluation"] for r in rows)
    return dict(starts=n, all_starts=rates, medal_given_final=rate(rates["medal"]["k"], finals),
                failed_midterm=n-finals, failed_final=finals-rates["pass"]["k"],
                one_short=sum(r["rare"] == 20 for r in rows),
                mean_evaluation=round(statistics.mean(values), 2),
                p10_median_p90_max=[values[math.ceil(n*.1)-1], statistics.median(values),
                                    values[math.ceil(n*.9)-1], values[-1]],
                qualified_but_failed=sum(metrics(r)["medal"] and r["failed_week"] == 18 for r in rows),
                mean_redraws=round(statistics.mean(r["redraws"] for r in rows), 2),
                mean_seconds=round(statistics.mean(r["seconds"] for r in rows), 3),
                SSS_plus_seeds=[r["seed"] for r in rows if metrics(r)["SSS+"]])


def compare(left, right):
    a, b = left[0], right[0]
    require(a["seeds"] == b["seeds"] and a["hashes"] == b["hashes"], "unmatched seeds or build")
    require(a["arm"] == "Current" and b["arm"] != a["arm"], "expected control then candidate")
    require({**a["config"], "rank_by_evaluation": b["arm"] == "Evaluation"} == b["config"],
            "configurations differ outside the selected policy")
    for seed in a["seeds"]:
        base, alt = (side[2][seed]["run"] for side in (left, right))
        la, ra = (side[2][seed]["trial"] for side in (left, right))
        require(all(la[k] == ra[k] for k in ("week", "points", "cards", "rare")), "different first shelf")
        end = 10 if b["arm"] == "Evaluation" else (la["week"] - 1 if la["week"] else None)
        require(base["trace"][:end] == alt["trace"][:end], "different pre-intervention history")
        for x, y in zip(base["exams"], alt["exams"]):
            require(x["kind"] == y["kind"] and all(
                abs(u/x["rival_mult"] - v/y["rival_mult"]) <= 1
                for u, v in zip(x["rivals"], y["rivals"], strict=True)), "unmatched rivals")
    return paired(left[1], right[1], screen=a["phase"] == "pilot")


def paired(control, candidate, *, screen=False):
    require([r["seed"] for r in control] == [r["seed"] for r in candidate], "unmatched rows")
    result = {}
    for key in [*metrics(control[0]), "evaluation", "seconds"]:
        def value(row):
            return row[key] if key in row else 100 * metrics(row)[key]
        differences = [value(y) - value(x) for x, y in zip(control, candidate, strict=True)]
        result[key] = dict(delta=round(statistics.mean(differences), 3),
                           se=round(statistics.stdev(differences) / len(differences)**.5, 3),
                           wins=sum(x > 0 for x in differences), losses=sum(x < 0 for x in differences))
    if not screen:
        return result
    result["advance_to_confirmation"] = (
        result["evaluation"]["delta"] > 0
        and min(result[m]["delta"] for m in ("pass", "SS+", "medal")) >= 0
        and max(result[m]["delta"] for m in ("pass", "SS+")) > 0
    )
    return result


def export(path, batches):
    # One file for a complete phase. Preserve seed order and omit duplicate configuration.
    control = batches[0][0]
    with path.open("x") as f:
        def line(obj):
            print(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), file=f)
        line(dict(control=control, arms=[b[0]["arm"] for b in batches]))
        for group in zip(*(b[1] for b in batches), strict=True):
            line(group)


def replay(path):
    with path.open() as f:
        header = json.loads(next(f))
        control, arms = header["control"], header["arms"]
        check_design(control)
        require(arms[0] == "Current" and len(arms) == len(set(arms)) and set(arms) <= set(ARMS), "invalid arms")
        rows = [json.loads(line) for line in f]
    require(len(rows) == len(control["seeds"]), "incomplete evidence")
    require(all(len(group) == len(arms) and all(r["seed"] == s for r in group)
                for group, s in zip(rows, control["seeds"])), "invalid rows")
    groups = dict(zip(arms, zip(*rows, strict=True), strict=True))
    output = {arm: summary(runs) for arm, runs in groups.items()}
    for arm in arms[1:]:
        output[arm + " minus Current"] = paired(groups["Current"], groups[arm], screen=control["phase"] == "pilot")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    run = sub.add_parser("run")
    run.add_argument("binary", type=Path)
    run.add_argument("phase", choices=SIZES)
    run.add_argument("arm", choices=ARMS)
    run.add_argument("folder", type=Path)
    run.add_argument("--workers", type=int, choices=range(1, 7), default=5)
    run.add_argument("--resume", action="store_true")
    report = sub.add_parser("report")
    report.add_argument("folder", type=Path)
    report.add_argument("--compare", action="append", type=Path, default=[])
    report.add_argument("--export", type=Path)
    archive = sub.add_parser("replay")
    archive.add_argument("file", type=Path)
    args = parser.parse_args()
    if args.action == "replay":
        print(json.dumps(replay(args.file), indent=2))
        return
    if args.action == "run":
        execute(args)
        return
    batches = [read_trials(f) for f in [args.folder, *args.compare]]
    output = {b[0]["arm"]: summary(b[1]) for b in batches}
    require(len(output) == len(batches), "duplicate arms")
    for right in batches[1:]:
        output[right[0]["arm"] + " minus Current"] = compare(batches[0], right)
    if args.export:
        require(batches[0][0]["arm"] == "Current", "archive requires the control")
        export(args.export, batches)
        require(replay(args.export) == output, "archive failed round trip")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
