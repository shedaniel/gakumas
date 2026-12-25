"""Offline binding smoke and one-retry valuation on the recorded Agitato final."""
from __future__ import annotations

import argparse
import json
from time import monotonic

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_pair import observed_setup
from agitato_search import MODEL, capture
from gk.exam import _rust, produce_master


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=24)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=12300000)
    parser.add_argument("--controls", action="store_true", help="also test a failure and a strong result")
    args = parser.parse_args()
    if args.deals < 2 or args.workers < 1:
        parser.error("need at least two deals and one worker")
    stage = capture()
    stage.update(exam_kind="final", max_stamina=45)
    assert len(stage["drinks"]) == 3 and stage["stamina"] == 45
    assert not stage.get("challenge_items")  # captured rules already include the two Challenge effects
    score = 175135
    rivals = next(x["rivals"] for x in stage["rivals_seen"] if x["ours"] == score)
    base = dict(pre_final_stats=[1361, 928, 2422], rivals=rivals, semantics="last",
                post_exam_stats_gain=[0, 0, observed_setup()["rental"]["exam_end_vi"]],
                midterm_score=74393, midterm_rank=1, rival_mult=2.25)
    model, master = _rust.resolve_policy_model(MODEL), produce_master._rust_master()
    mod, lib = _rust.load(), _rust.library()
    assert model is not None and master is not None
    cases = {"observed": dict(base, rank=3, score=score)}
    if args.controls:
        cases.update(failed_bound=dict(base, rank=4), strong=dict(base, rank=1, score=526936))
    for label, current in cases.items():
        start = monotonic()
        result = mod.produce_final_retry(
            lib, json.dumps(stage), json.dumps(current), deals=args.deals, seed0=args.seed,
            workers=args.workers, model=model, master=master,
        )
        seconds = monotonic() - start
        assert len(result["scenarios"]) == 4
        assert result["retry"] == all(s["lower_gain"] > 0 for s in result["scenarios"])
        assert all(s["expected_evaluation"] == s["last_expected"] <= s["best_expected"]
                   for s in result["scenarios"])
        if label == "observed":
            assert result["current_evaluation"] == 15893
        if label == "strong":
            assert not result["retry"]
        print(json.dumps(dict(case=label, seconds=round(seconds, 3), **result), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
