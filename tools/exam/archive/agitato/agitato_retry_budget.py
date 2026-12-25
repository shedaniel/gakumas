"""Bounded offline test of a single final retry. No retries on the live service."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import monotonic

from agitato_order_probe import build
from agitato_order_results import rows, grade
from agitato_budget_results import outcome, summarize, compare
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT

ARCHIVE = DATA / "produce/reviews/20261212-agitato-redraws"
UNIVERSE = list(range(12200000, 12200032)) + list(range(12210000, 12210064))
SEEDS = sorted(UNIVERSE, key=lambda s: sha256(f"one-retry-v1:{s}".encode()).digest())[:24]


def replay(path):
    build(path, retry_seeds=SEEDS)
    with (path / "paired.jsonl").open("wb") as f:
        subprocess.run([path / "probe", "0", "--reroll-pairs", str(len(SEEDS)), "3"],
                       input=(ARCHIVE / "setup.json").read_bytes(), stdout=f, cwd=ROOT, check=True, timeout=360)


def prepare(path):
    originals = {b["seed"]: b for label in ("pilot", "replication")
                 for _, b in rows(ARCHIVE / f"{label}.jsonl")}
    paired = rows(path / "paired.jsonl")
    assert sorted(row[0]["seed"] for row in paired) == sorted(SEEDS)
    # Split the first-attempt input before evaluating anything. The decision
    # stage opens only this file. No alternative score or arm flag is passed.
    with (path / "observations.jsonl").open("w") as f:
        for (r,) in sorted(paired, key=lambda pair: pair[0]["seed"]):
            exams = [dict(x) for x in r["exams"][:2]]
            for ex in exams:
                ex.pop("entry")
            assert dict(r, exams=exams) == originals[r["seed"]]
            obs = dict(seed=r["seed"])
            if len(exams) == 2:
                mid, final = exams
                obs.update(config=r["exams"][1]["entry"], observation={
                    "score": final["score"], "rank": final["rank"], "rivals": final["rivals"],
                    "pre_final_stats": final["stats"], "midterm_score": mid["score"],
                    "midterm_rank": mid["rank"], "semantics": "last",
                })
            print(json.dumps(obs, ensure_ascii=False), file=f)


def decide(path):
    from gk.agent import final_retry
    from gk.exam import _rust, resolve, sim
    from gk.agent import road
    import sys

    # Only pure controller checks and the shared predictor. Never call a game
    # interface, create a payment claim, or issue a tap during this study.
    module = Path(final_retry.__file__)
    print("controller", sha256(module.read_bytes()).hexdigest(), "library", _rust.load().__file__, flush=True, file=sys.stderr)
    with (path / "decisions.jsonl").open("x") as f:
        for row in rows(path / "observations.jsonl"):
            start = monotonic()
            result = dict(seed=row["seed"], use=False)
            if "config" not in row:
                result.update(reason="midterm failure")
            else:
                cfg = row["config"]
                missing = []
                for name in cfg["drinks"]:
                    drink = sim.load_drinks().get(resolve.rules_canonical("drink", name) or name)
                    if not drink or not drink.parsed or road._pile_drink(drink):
                        missing.append(name)
                if missing:
                    result.update(reason="unsupported drink", drinks=missing)
                else:
                    d = final_retry._evaluate({"config": cfg}, row["observation"])
                    text = final_retry.summarize(d, row["observation"]["rank"])
                    result.update(use=bool(final_retry._positive(d)), reason=text, decision=d)
            result["seconds"] = round(monotonic()-start, 3)
            print(json.dumps(result, ensure_ascii=False), file=f, flush=True)
            print(result["seed"], result["use"], result["seconds"], result["reason"], flush=True, file=sys.stderr)


def report(path):
    decisions = {d["seed"]: d for d in rows(path / "decisions.jsonl")}
    assert set(decisions) == set(SEEDS)
    pairs = {r["seed"]: r for r, in rows(path / "paired.jsonl")}
    assert set(pairs) == set(decisions)
    first, stable, shuffled, attempts = [], [], [], []
    for seed in SEEDS:
        run, decision = pairs[seed], decisions[seed]
        original = outcome(run)
        first.append(original)
        if not decision["use"]:
            stable.append(original)
            shuffled.append(original)
            continue
        _, primary, retry, varied = run["exams"]
        assert grade(run, primary) == original[0]
        for ex in (retry, varied):
            for key in ("deck", "drinks", "stats", "stamina", "max_stamina", "rival_mult", "mults", "entry"):
                if key == "entry":
                    # The assumed new order is not known to the forecaster.
                    assert dict(ex[key], turns=primary[key]["turns"]) == primary[key]
                else:
                    assert ex[key] == primary[key]
        assert retry["turn_types"] == primary["turn_types"]
        assert retry["rivals"] == varied["rivals"]
        assert sorted(varied["turn_types"]) == sorted(primary["turn_types"])
        assert varied["turn_types"][-3:] == primary["turn_types"][-3:]
        stable.append(outcome(run, retry))
        shuffled.append(outcome(run, varied))
        attempts.append({"seed": seed, "before": original, "primary": stable[-1], "sensitivity": shuffled[-1]})
    def loss_counts(replacement):
        return dict(
            higher=sum(b[0] > a[0] for a,b in zip(first, replacement, strict=True)),
            worse=sum(b[0] < a[0] for a,b in zip(first, replacement, strict=True)),
            pass_lost=sum(a[1] is None and b[1] is not None for a,b in zip(first, replacement, strict=True)),
            pass_gained=sum(a[1] is not None and b[1] is None for a,b in zip(first, replacement, strict=True)),
            largest_loss=min(b[0]-a[0] for a,b in zip(first, replacement, strict=True)),
        )
    costs = [r["seconds"] for r in decisions.values() if r.get("decision")]
    spends = [r["decision"] for r in decisions.values() if r["use"]]
    print(json.dumps({
        "starts": len(first), "forecast_count": len(costs), "spent": len(attempts),
        "decision_seconds": sum(costs), "mean_decision_seconds": sum(costs)/max(len(costs), 1),
        "forecast_mean_delta_spent": sum(s["delta"] for s in spends)/max(len(spends), 1),
        "no_retry": summarize(first),
        "primary": summarize(stable), "primary_change": compare(first, stable),
        "primary_loss": loss_counts(stable),
        "sensitivity": summarize(shuffled), "sensitivity_change": compare(first, shuffled),
        "sensitivity_loss": loss_counts(shuffled),
        "attempts": attempts,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--decide", action="store_true")
    args = parser.parse_args()
    if args.replay:
        replay(args.path.resolve())
    if args.decide:
        prepare(args.path)
        decide(args.path)
    if args.decide or not args.replay:
        report(args.path)
