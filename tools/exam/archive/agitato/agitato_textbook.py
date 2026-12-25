"""Bound the textbook tradeoff on the archived Agitato W4 lesson with paired deals."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent.slot20 import challenge_lesson_limit  # noqa: E402
from gk.exam import _rust  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=512)
    parser.add_argument("--seed", type=int, default=12170000)
    args = parser.parse_args()
    if args.deals < 2:
        parser.error("use at least two paired deals")
    data = Path(os.environ.get("GK_DATA", ROOT / "data"))
    trace = next((data / "road/traces").glob("*Agitato*1797064890.jsonl"))
    stage = json.loads(trace.with_suffix(".config.json").read_text())
    stage.update(stamina=json.loads(trace.read_text().splitlines()[0])["sim_before"]["stamina"], max_stamina=45)
    lesson = json.loads((data / "master/produce_hajime_legend.json").read_text())["lessons"]["tiers"]["1"]["sp"]
    assert stage["is_lesson"] and stage["clear_score"] == lesson["clear_score"]
    book = "ビジュアルの教科書"
    mirror = "メイクアップミラー"
    held = ["はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    items = json.loads((data / "master/items.json").read_text())
    lines = next(i["lines"] for i in items if i["name"] == book)
    boost = float(next(s.split("増加")[-1].rstrip("%") for s in lines if "レッスン開始時のみ" in s))
    static = stage["rules"]["items"][:-2]
    assert all(group[0]["do"] == "unknown" for group in stage["rules"]["items"][-2:])
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(data / "models/q_v2.npz")
    for label, slot, effect in [("mirror", mirror, 0), ("book cap only", book, 0), ("book", book, boost)]:
        cap = lesson["perfect_score"] + challenge_lesson_limit([slot, *held])
        stage["perfect_score"] = cap
        stage["rules"]["items"] = static + ([[{"do": "buff", "kind": "score_boost", "value": effect}]]
                                            if effect else [])
        result = mod.produce_eval_deck(lib, json.dumps(stage), deals=args.deals, seed0=args.seed, workers=1, model=model)
        scores = [min(cap, value) for value in result["scores"]]
        if label == "mirror":
            base = scores
        differences = [a - b for a, b in zip(scores, base, strict=True)]
        delta = statistics.mean(differences)
        half = 1.96 * statistics.stdev(differences) / math.sqrt(args.deals)
        print(label, "cap", cap, "mean capped score", round(statistics.mean(scores), 2),
              "perfect", scores.count(cap), "/", len(scores), "paired change", round(delta, 2),
              "95% CI", (round(delta - half, 2), round(delta + half, 2)))


if __name__ == "__main__":
    main()
