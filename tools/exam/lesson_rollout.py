"""Offline lesson rollout comparison. See docs/setup.md for the Wave 76J commands."""
import argparse
import json
import math
import os
import re
import resource
import statistics as stats
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

LOADOUTS = ("kotone_sekaiichi", "hakusen", "kotone_garakuta", "metamorphose")
ARMS = ("base", "candidate")


def child_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def campaign(root, arm, names, seed, runs, exams):
    master = Path(os.environ["GK_DATA"]) / "master"
    out = root / arm
    for name in names:
        path = root / f"loadout_{name}.json"
        idol = json.loads(path.read_text())["idol"]
        cpu = child_cpu()
        start = time.monotonic()
        with (out / f"{name}.log").open("w") as log:
            subprocess.run([
                out / "produce_sim", "--data-dir", master, "--rules-dir", "server/gk/exam/rules",
                "--idol", idol, "--loadout", path, "--runs", str(runs), "--seed", str(seed),
                "--workers", "4", "--deals", "8", "--lesson-rollouts", "16", "--exam-rollouts", str(exams),
                "--dump", out / f"{name}.jsonl",
            ], check=True, stdout=log)
        elapsed = time.monotonic() - start
        cpu = child_cpu() - cpu
        print(arm, name, elapsed, cpu, flush=True)
        (out / f"{name}.json").write_text(json.dumps(dict(seed=seed, runs=runs, exams=exams, seconds=elapsed, cpu=cpu)))


def replay(path, runs):
    from gk.exam import _rust, search, sim, traces

    rows = traces.read_rows(path)
    cfg = traces.compiled(json.loads(path.with_suffix(".config.json").read_text()))
    seen = []
    for i, row in enumerate(rows):
        if row["turn"] not in (6, 7) or "drink_slot" not in row:
            continue
        seen.append(row["turn"])
        s = traces.run(rows, cfg, follow=True, upto=i)[-1]["state"]
        assert [d and d.name for d in s.drinks] == row["drink_slots"]
        assert all(getattr(s, k) == row["sim_before"][k] for k in ("score", "impression", "stamina", "plays_left"))
        exam = _rust.state_to_exam(s, seed=0)
        gaps = []
        for seed in range(runs):
            result = search._rust_stats(exam.evaluate(
                budget=0, seed=seed, max_rollouts=32, workers=1, objective="lesson",
            ))
            hold = max(v for a, v in result.value.items() if not sim.is_drink_action(a))
            spend = max(v for a, v in result.value.items() if sim.is_drink_action(a))
            gaps.append((sim.is_drink_action(search.best(result)), hold - spend))
        print(f'T{s.turn} drink {sum(x for x, _ in gaps)}/{runs}, mean hold gap {stats.mean(g for _, g in gaps):+.3f}')
    assert seen == [6, 7], f"expected W14 drink rows on T6 and T7, got {seen}"


def retained(run):
    """Reprice the pre-Final bag on identical forecast deals using the saved exam inputs."""
    from gk.exam import produce_master, produce_pick

    final = next((e for e in run["exams"] if e["kind"] == "final"), None)
    if not final or not final["drinks"]:
        return 0.0
    spec = produce_master.exam_spec("final", idol=run["idol"])
    items = produce_master.recommend_challenge_p_items(run["idol"])
    # Use a common, fully triggered Challenge setup for the forecast. The
    # simulator dump lacks the individual counters and per-instance edits.
    counts = dict(slot1=5, school_end=3, every3=5)
    cfg = {k: final[k] for k in ("deck", "drinks", "stamina", "max_stamina")}
    cfg.update(idol=run["idol"], week=spec.week, exam_kind="final", turns=final["turn_types"],
               mults=dict(zip(produce_pick.TYPES, final["mults"], strict=True)),
               events={str(g["turn"]): g["text"] for g in spec.gimmicks},
               items=items, challenge_items=items, challenge_triggers=counts,
               challenge={"items": items, "counts": counts})
    return sum(produce_pick.drink_reserve(cfg)["exam_values"])


class Metrics(NamedTuple):
    evaluation: int
    passed: bool
    perfect: int
    lessons: int
    retained: float


def metrics(run):
    lessons = [re.search(r"score=(\d+)/(\d+)", r["detail"]) for r in run["trace"]
               if r["action"].endswith("レッスン")]
    perfect = sum(int(match[1]) >= int(match[2]) for match in lessons)
    passed = run["failed_week"] is None and 1 <= run["final_rank"] <= 3
    return Metrics(run["eval_score"], passed, perfect, len(lessons), retained(run))


def report(name, groups):
    """Each group holds two ordered lists of runs and the corresponding timings."""
    print(name)
    elapsed = []
    for arm in ARMS:
        rows = [row for g in groups for row in g[arm]["rows"]]
        wall = sum(g[arm]["seconds"] for g in groups)
        cpu = sum(g[arm]["cpu"] for g in groups)
        elapsed.append((wall, cpu))
        print(arm, f"Eval {stats.mean(r.evaluation for r in rows):.2f}",
              f"SS+ {sum(r.evaluation >= 18000 for r in rows)}/{len(rows)}",
              f"Final {sum(r.passed for r in rows)}/{len(rows)}",
              f"PERFECT {sum(r.perfect for r in rows)}/{sum(r.lessons for r in rows)}",
              f"retained {stats.mean(r.retained for r in rows):.2f} time {wall:.2f}s CPU {cpu:.2f}s")
    for field in ("evaluation", "retained"):
        # Cluster by campaign seed, including when four loadouts share each seed.
        changes = []
        for g in groups:
            pairs = zip(g["base"]["rows"], g["candidate"]["rows"], strict=True)
            changes.append([getattr(b, field) - getattr(a, field) for a, b in pairs])
        delta = [stats.mean(seed) for seed in zip(*changes, strict=True)]
        print(f"delta {field} {stats.mean(delta):+.2f} ± {stats.stdev(delta) / math.sqrt(len(delta)):.2f}")
    print("wall, CPU", [f"{b / a - 1:+.2%}" for a, b in zip(*elapsed)])


def summary(root):
    settings = None
    groups = []
    for name in LOADOUTS:
        idol = json.loads((root / f"loadout_{name}.json").read_text())["idol"]
        group = {}
        for arm in ARMS:
            out = root / arm
            meta = json.loads((out / f"{name}.json").read_text())
            group[arm] = dict(seconds=meta.pop("seconds"), cpu=meta.pop("cpu"))
            if settings is not None:
                assert meta == settings
            settings = meta
            records = [json.loads(line) for line in (out / f"{name}.jsonl").read_text().splitlines()]
            assert all(r["idol"] == idol for r in records)
            assert [r["seed"] for r in records] == list(range(meta["seed"], meta["seed"] + meta["runs"]))
            group[arm]["rows"] = [metrics(r) for r in records]
        report(name, [group])
        groups.append(group)
    report("joint", groups)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("arm", choices=[*ARMS, "summary", "replay"])
    parser.add_argument("--seed", type=int, default=76100000)
    parser.add_argument("--runs", type=int, default=64)
    parser.add_argument("--exams", type=int, default=256)
    parser.add_argument("--only", choices=LOADOUTS)
    args = parser.parse_args()
    if args.arm == "replay":
        replay(args.root, args.runs)
    elif args.arm == "summary":
        summary(args.root)
    else:
        campaign(args.root, args.arm, [args.only] if args.only else LOADOUTS, args.seed, args.runs, args.exams)
