"""Matched Dance policy validation. Keep development pilots separate from confirmation."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import statistics
import time

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_formation_confirmation import ARCHIVE, check_inventory, compare_trials
from agitato_validation import (
    SIZES, compact, inputs, invoke, paired, publish, require, seeds as prior_seeds, summary,
)

PHASES = {"timing": 4, "pilot": 32, "combined-pilot": 32, "deck-confirmation": 128, "confirmation": 512}


def seeds(phase):
    return [int.from_bytes(hashlib.sha256(f"agitato-dance-v2/{phase}/{i}".encode()).digest()[:8], "big")
            for i in range(PHASES[phase])]


def freeze():
    schedule = {phase: seeds(phase) for phase in PHASES}
    fresh = sum(schedule.values(), [])
    prior = {s for phase in SIZES for s in prior_seeds(phase)}
    require(len(set(fresh)) == len(fresh) and prior.isdisjoint(fresh), "overlapping schedules")
    return schedule


# Every 64th historical start, rerun with the corrected menus at 27b1a69.
# Hash the entire deterministic report, excluding only elapsed time.
CONTROL_SHA = "e634606c4b1bf20f8bf5c92cb51d88947525abe1b74d074f465311b2c7fb7f16"
ARMS = {"confirmation": "Weekly", "pilot": "Deck", "deck-confirmation": "Deck", "combined-pilot": "Combined"}


def baseline():
    with ARCHIVE.open() as f:
        return json.loads(next(f))["candidate"]


def settings(arm):
    config = baseline()["config"]
    config["week_params"].update(consult_threshold=180, stamina_floor_ratio=0.32)
    if arm in ("Weekly", "Combined"):
        config["plan_activities"] = True
    if arm in ("Deck", "Combined"):
        config["plan_deck"] = True
    return config


def policies(phase):
    return ["Control", ARMS[phase]] if phase != "timing" else ["Control", "Weekly", "Deck", "Combined"]


def check(design):
    phase = design["phase"]
    require(design["seeds"] == freeze()[phase], "changed seeds")
    expected = policies(phase)
    require(design["arms"] == expected, "wrong policy comparison")
    require(design["configs"] == [settings(a) for a in expected], "unexpected configuration")
    hashes = design["hashes"]
    require(hashes == dict(baseline()["hashes"], executable=hashes["executable"]), "input drift")
    require(design["workers"] in (2, 4, 6) and design["reference"] == CONTROL_SHA, "wrong control or workers")


def verify(binary, workers):
    def run(seed):
        raw = invoke(binary, "Control", seed)
        compact(raw, "Current", seed)
        del raw["seconds"]
        return raw
    rows = list(workers.map(run, baseline()["seeds"][::64]))
    sha = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    require(sha == CONTROL_SHA, f"control mismatch vs 27b1a69: {sha}")
    print("All eight pre-planner control histories reproduced", flush=True)


def validated(report, arm, seed):
    row = compact(report, "Current", seed)
    run = report["run"]
    decisions = [week["activity"] for week in run["trace"] if "activity" in week]
    for week in run["trace"]:
        if "activity" in week:
            require(week["week"] in (11, 13), "planner outside late activity weeks")
            decision = week["activity"]
            screen, race = decision["screen"], decision["validation"]
            require(len(screen) >= 2 and all(len(r["grades"]) == 2 for r in screen), "wrong screening budget")
            require(len(race) in (0, 2) and all(len(r["grades"]) == 4 for r in race), "wrong validation budget")
            require(decision["chosen"] == decision["heuristic"] or
                    decision["chosen"] in {r["venue"] for r in race}, "unchecked override")
    decks = run.get("deck_decisions", 0)
    changes = run.get("deck_overrides", 0)
    require(not run.get("deck_failures", 0), "failed deck comparisons")
    require(not decisions or arm in ("Weekly", "Combined"), "unexpected weekly planning")
    require(not decks or arm in ("Deck", "Combined"), "unexpected deck planning")
    require(0 <= changes <= decks, "invalid deck counts")
    return dict(row, weekly=len(decisions), weekly_changes=sum(
        d["chosen"] != d["heuristic"] for d in decisions), deck=decks, deck_changes=changes)


def run(binary, phase, folder, count=4):
    check_inventory()
    arms = policies(phase)
    design = dict(phase=phase, arms=arms, seeds=freeze()[phase], hashes=inputs(binary),
                  configs=[invoke(binary, arm, "config") for arm in arms], workers=count, reference=CONTROL_SHA)
    check(design)
    if folder.exists():
        require(json.loads((folder / "design.json").read_text()) == design, "cannot resume changed study")
    else:
        folder.mkdir(parents=True)
        publish(folder / "design.json", design)

    def trial(seed, arm):
        path = folder / f"{seed}-{arm}.json"
        if path.exists():
            validated(json.loads(path.read_text()), arm, seed)
            return
        report = invoke(binary, arm, seed, timeout=300)
        validated(report, arm, seed)
        publish(path, report)

    with ThreadPoolExecutor(count) as workers:
        verify(binary, workers)
        start = time.monotonic()
        tasks = [workers.submit(trial, seed, arm) for seed in design["seeds"] for arm in arms]
        try:
            for i, task in enumerate(as_completed(tasks), 1):
                task.result()
                if i % 32 == 0 or i == len(tasks):
                    print(f"{i}/{len(tasks)} in {time.monotonic()-start:.1f}s this session", flush=True)
        finally:
            for task in tasks:
                task.cancel()
    check_inventory()
    require(inputs(binary) == design["hashes"], "inputs changed during execution")
    audit(folder)


def audit(folder):
    design = json.loads((folder / "design.json").read_text())
    check(design)
    expected = {f"{seed}-{a}.json" for seed in design["seeds"] for a in design["arms"]}
    require({p.name for p in folder.glob("*.json")} == expected | {"design.json"}, "incomplete or extra trials")
    groups = []
    for seed in design["seeds"]:
        reports = [json.loads((folder / f"{seed}-{a}.json").read_text()) for a in design["arms"]]
        for arm, other in zip(design["arms"][1:], reports[1:], strict=True):
            control, candidate = reports[0]["run"], other["run"]
            limit = 10 if arm == "Weekly" else 6
            require(control["trace"][:limit] == candidate["trace"][:limit], "unmatched early history")
            if arm == "Weekly":
                require(control["exams"][0] == candidate["exams"][0], "midterm mismatch")
            compare_trials(reports[0], other)
        groups.append([validated(r, arm, seed) for r, arm in zip(reports, design["arms"], strict=True)])
    return design, groups


def conditional_medal(control, candidate):
    # A paired delta method for two ratios whose denominators can differ.
    def ratio(rows):
        n = len(rows)
        equipped = sum(r["rare"] is not None for r in rows)
        if not equipped:
            return None, []
        pct = 100 * sum((r["rare"] or 0) >= 21 for r in rows) / equipped
        influence = [(100 * (r["rare"] >= 21) - pct) * n / equipped
                     if r["rare"] is not None else 0 for r in rows]
        return pct, influence
    a, x = ratio(control)
    b, y = ratio(candidate)
    if x and y:
        se = statistics.stdev(j-i for i, j in zip(x, y, strict=True)) / len(x)**.5
        return dict(delta=round(b-a, 3), se=round(se, 3))


def analyze(design, groups):
    check(design)
    arms = design["arms"]
    require(len(groups) == len(design["seeds"]) and all(
        len(group) == len(arms) and all(row["seed"] == seed for row in group)
        for group, seed in zip(groups, design["seeds"])), "missing, repeated or unmatched seeds")
    series = dict(zip(arms, zip(*groups, strict=True), strict=True))
    output = {}
    for arm, rows in series.items():
        require(all(r["failed_week"] in (10, 18, None) and 0 <= r["redraws"] <= 5 and
                    (r["rare"] is None) == (r["failed_week"] == 10) and r["seconds"] >= 0
                    for r in rows), "invalid campaign")
        output[arm] = summary(rows)
        for key, planned in (("weekly", ("Weekly", "Combined")), ("deck", ("Deck", "Combined"))):
            count = sum(r[key] for r in rows)
            require((count > 0) == (arm in planned), f"{key} activation mismatch")
            require(all(0 <= r[key + "_changes"] <= r[key] for r in rows), "invalid decision counts")
            output[arm][key] = dict(decisions=count, overrides=sum(r[key + "_changes"] for r in rows),
                                    starts=sum(r[key] > 0 for r in rows))
        if arm != "Control":
            changes = paired(series["Control"], rows)
            conditional = conditional_medal(series["Control"], rows)
            if conditional:
                changes["medal_given_final"] = conditional
            for entry in changes.values():
                delta, width = entry["delta"], 1.96 * entry["se"]
                entry["approx95"] = [round(delta-width, 3), round(delta+width, 3)] if width else None
            output[arm + " minus Control"] = changes
    return output


def replay(path):
    with path.open() as f:
        return analyze(json.loads(next(f)), [json.loads(line) for line in f])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    launch = sub.add_parser("run")
    launch.add_argument("binary", type=Path)
    launch.add_argument("phase", choices=PHASES)
    launch.add_argument("folder", type=Path)
    launch.add_argument("--workers", type=int, choices=(2, 4, 6), default=4)
    report = sub.add_parser("report")
    report.add_argument("folder", type=Path)
    report.add_argument("--export", type=Path)
    read = sub.add_parser("replay")
    read.add_argument("file", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        run(args.binary.resolve(), args.phase, args.folder, args.workers)
        return
    if args.action == "report":
        design, groups = audit(args.folder)
        output = analyze(design, groups)
        if args.export:
            with args.export.open("x") as f:
                for obj in [design, *groups]:
                    print(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), file=f)
            require(replay(args.export) == output, "round trip failed")
    else:
        output = replay(args.file)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
