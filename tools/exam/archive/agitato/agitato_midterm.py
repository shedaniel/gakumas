"""Measure one-factor changes to the recorded Agitato W10 exam over paired Rust deals."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[4]
DATA = Path(os.environ.get("GK_DATA", ROOT / "data"))
sys.path.insert(0, str(ROOT / "server"))

from gk.exam import _rust, produce_master  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="JSONL produced by the agitato_pair example")
    parser.add_argument("--deals", type=int, default=192)
    parser.add_argument("--seed", type=int, default=12090000)
    parser.add_argument("--offers-only", action="store_true", help="compare actual offer alternatives at W10")
    args = parser.parse_args()
    if args.deals < 2:
        parser.error("use at least two deals")
    run = json.loads(args.run.read_text().splitlines()[0])
    simulated = next(ex for ex in run["exams"] if ex["kind"] == "midterm")
    trace = next((DATA / "road/traces").glob("*Agitato*1797066028.jsonl"))
    live = json.loads(trace.with_suffix(".config.json").read_text())
    opening = json.loads(trace.read_text().splitlines()[0])["sim_before"]
    if len(live["turns"]) != 10 or opening["focus"] != 7 or opening["pct"]["score_boost"][0][0] != 12:
        raise ValueError("unexpected W10 trace")
    # The old filename says final. The ten-turn config and actual multipliers are midterm.
    exam = produce_master.exam_spec("midterm", idol=live["idol"])
    for stats, observed in [([588, 458, 895], list(live["mults"].values())),
                            (simulated["stats"], simulated["mults"])]:
        mults = exam.score_mults(*stats)
        print(stats, mults)
        assert all(math.isclose(mults[k], v) for k, v in zip(("vo", "da", "vi"), observed, strict=True))
    live.update(stamina=opening["stamina"], max_stamina=45, exam_kind="midterm")
    live["deck"] = ["一発勝負" if n == "発勝負" else n for n in live["deck"]]
    if any(group[0]["do"] != "unknown" for group in live["rules"]["items"][-2:]):
        raise ValueError("expected two uncompiled Challenge items")
    live["rules"]["items"][-2:] = [[{"do": "stage_start", "then": [
        {"do": "gain", "res": "focus", "amount": 7}, {"do": "buff", "kind": "score_boost", "value": 12},
    ]}]]
    variants = {
        "stats": {"mults": exam.score_mults(*simulated["stats"])},
        "HP": {"stamina": simulated["stamina"], "max_stamina": simulated["max_stamina"]},
        "turns": {"turns": simulated["turn_types"]},
        "drinks": {"drinks": simulated["drinks"]},
        "deck": {"deck": simulated["deck"]},
    }
    combined = {k: v for change in variants.values() for k, v in change.items()}
    variants = {"recorded": {}, **variants, "all": combined,
                "all except deck": {k: v for k, v in combined.items() if k != "deck"}}
    # Compare equal-size subsets on the paired pre-midterm deck. These are
    # effects of card composition, not claims of an available free conversion.
    missing = [n for n in ("思考の基本", "タイミングの基本") if n in simulated["deck"]]
    if len(missing) == 2:
        for names in [
            ["静かな意志"], ["静かな意志+"], ["大声援"], ["魅惑のパフォーマンス+"],
            ["静かな意志+", "静かな意志"], ["静かな意志+", "魅惑のパフォーマンス+"],
        ]:
            deck = simulated["deck"].copy()
            for old, new in zip(missing, names):
                deck[deck.index(old)] = new
            variants["sim + " + "/".join(names)] = {**combined, "deck": deck}
        for name in ["静かな意志", "大声援", "天真爛漫", "ハイテンション", "魅惑のパフォーマンス+"]:
            variants["add " + name] = {**combined, "deck": simulated["deck"] + [name]}
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    mod, lib = _rust.load(), _rust.library()
    if args.offers_only:
        # One retained 楽観的 cannot be attributed to one of the two W1
        # copies. The weak second offer is a conditional replacement test.
        early = json.loads(next((DATA / "produce/runs").glob("20261212-082537-*Agitato*.json")).read_text())
        variants = {"recorded": {}}
        for step, retained in [(42, "楽観的"), (72, "魅惑のパフォーマンス+"), (95, "大声援")]:
            offer = early["history"][step - 1]["recommendation"]
            names = [row["candidate"] for row in offer["ranked"]]
            assert retained.rstrip("+") in names and len(names) == 3
            initial = live["deck"].copy()
            initial.remove(retained)
            for choice in [None, *names]:
                variants[f"step {step} {choice or 'skip (counterfactual)'}"] = {
                    "deck": initial + ([choice] if choice else []),
                }
    for label, override in variants.items():
        scores = mod.produce_eval_deck(
            lib, json.dumps({**live, **override}), deals=args.deals, seed0=args.seed, workers=1, model=model,
        )["scores"]
        if label == "recorded":
            base = scores
        if label == "all":
            sim_base = scores
        ref = sim_base if label.startswith(("sim + ", "add ")) else base
        diffs = [x - y for x, y in zip(scores, ref, strict=True)]
        change = statistics.mean(diffs)
        ci = 1.96 * statistics.stdev(diffs) / math.sqrt(len(diffs))
        quantiles = statistics.quantiles(scores, n=10, method="inclusive")
        print(label, "mean", round(statistics.mean(scores)), "p10/50/90",
              [round(quantiles[i]) for i in (0, 4, 8)], "delta", round(change),
              "CI", (round(change - ci), round(change + ci)),
              ">=74393", sum(v >= 74393 for v in scores), "/", len(scores), flush=True)


if __name__ == "__main__":
    main()
