"""Paired offline comparison of 6B draw-safe `intra_turn_expand` on Agitato finals."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
from statistics import mean, stdev

from agitato_search import MODEL, capture, initial

from gk.exam import _rust, produce_pick, sim


def summarize(scores_off: list[int], scores_on: list[int], sss_cutoff: int = 387597) -> dict:
    n = len(scores_off)
    diffs = [b - a for a, b in zip(scores_off, scores_on, strict=True)]
    m_off = mean(scores_off)
    m_on = mean(scores_on)
    m_delta = mean(diffs)
    sd_delta = stdev(diffs) if n > 1 else 0.0
    se_delta = sd_delta / math.sqrt(n) if n > 0 else 0.0
    wins_on = sum(b > a for a, b in zip(scores_off, scores_on, strict=True))
    wins_off = sum(a > b for a, b in zip(scores_off, scores_on, strict=True))
    ties = n - wins_on - wins_off
    sss_off = sum(x >= sss_cutoff for x in scores_off)
    sss_on = sum(x >= sss_cutoff for x in scores_on)
    return dict(
        n=n,
        mean_off=m_off,
        mean_on=m_on,
        mean_delta=m_delta,
        paired_se=se_delta,
        wins_on=wins_on,
        wins_off=wins_off,
        ties=ties,
        sss_off=sss_off,
        sss_on=sss_on,
        min_off=min(scores_off),
        max_off=max(scores_off),
        min_on=min(scores_on),
        max_on=max(scores_on),
    )


def action_label(state: sim.State, aid: int) -> str:
    if aid == -1:
        return "SKIP"
    if aid <= -2:
        slot = -2 - aid
        if 0 <= slot < len(state.drinks):
            return f"Drink({slot}):{state.drinks[slot].name}"
        return f"Drink({slot})"
    if 0 <= aid < len(state.cards):
        return f"Card({aid}):{state.cards[aid].name}"
    return f"Action({aid})"


def run_regime(
    stage: dict,
    model,
    seeds: list[int],
    workers: int,
    budget: float,
    max_rollouts: int | None,
    check_t1: bool = False,
) -> dict:
    util = produce_pick.battle_utility_for_week(18, is_lesson=False, stamina=45, max_stamina=45)
    scores_off, scores_on = [], []
    thinks_off, thinks_on = [], []
    max_thinks_off, max_thinks_on = [], []
    rollouts_off, rollouts_on = [], []
    t1_coffee_off = 0
    t1_coffee_on = 0
    t1_diffs = []

    for seed in seeds:
        base_s = initial(stage, seed)
        sim.set_battle_utility(base_s, util)

        if check_t1:
            t1_off = base_s._exam.evaluate(
                budget=budget,
                max_rollouts=max_rollouts,
                objective="mean",
                workers=workers,
                seed=seed,
                model=model,
                intra_turn_expand=False,
            )
            t1_on = base_s._exam.evaluate(
                budget=budget,
                max_rollouts=max_rollouts,
                objective="mean",
                workers=workers,
                seed=seed,
                model=model,
                intra_turn_expand=True,
            )
            lbl_off = action_label(base_s, t1_off["best"])
            lbl_on = action_label(base_s, t1_on["best"])
            if "アイスコーヒ" in lbl_off:
                t1_coffee_off += 1
            if "アイスコーヒ" in lbl_on:
                t1_coffee_on += 1
            if t1_off["best"] != t1_on["best"]:
                t1_diffs.append(dict(seed=seed, off=lbl_off, on=lbl_on))

        ex_off = base_s._exam.clone_exam(seed)
        r_off = ex_off.play_game(
            budget=budget,
            max_rollouts=max_rollouts,
            objective="mean",
            workers=workers,
            seed=seed,
            model=model,
            intra_turn_expand=False,
        )
        ex_on = base_s._exam.clone_exam(seed)
        r_on = ex_on.play_game(
            budget=budget,
            max_rollouts=max_rollouts,
            objective="mean",
            workers=workers,
            seed=seed,
            model=model,
            intra_turn_expand=True,
        )

        scores_off.append(int(r_off["score"]))
        scores_on.append(int(r_on["score"]))
        thinks_off.append(float(r_off["think_s"]))
        thinks_on.append(float(r_on["think_s"]))
        max_thinks_off.append(float(r_off["think_max_s"]))
        max_thinks_on.append(float(r_on["think_max_s"]))
        rollouts_off.append(int(r_off["total_rollouts"]))
        rollouts_on.append(int(r_on["total_rollouts"]))

    res = summarize(scores_off, scores_on)
    res.update(
        budget=budget,
        max_rollouts=max_rollouts,
        mean_game_think_off_s=mean(thinks_off),
        mean_game_think_on_s=mean(thinks_on),
        worst_decision_think_off_s=max(max_thinks_off),
        worst_decision_think_on_s=max(max_thinks_on),
        mean_rollouts_off=mean(rollouts_off),
        mean_rollouts_on=mean(rollouts_on),
        scores_off=scores_off,
        scores_on=scores_on,
    )
    if check_t1:
        res["t1_coffee_off"] = t1_coffee_off
        res["t1_coffee_on"] = t1_coffee_on
        res["t1_diff_count"] = len(t1_diffs)
        res["t1_diffs_sample"] = t1_diffs[:10]
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=32)
    parser.add_argument("--seed0", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--budget", type=float, default=1.0)
    parser.add_argument("--max-rollouts", type=int, default=128)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    if "GK_PY_SO" not in os.environ:
        default_so = Path(__file__).resolve().parents[2] / "target/release/libgk_py.so"
        if default_so.is_file():
            os.environ["GK_PY_SO"] = str(default_so)

    model = _rust.resolve_policy_model(MODEL)
    assert model is not None, f"missing rollout policy model at {MODEL}"
    stage = capture()
    seeds = list(range(args.seed0, args.seed0 + args.seeds))

    fixed = run_regime(
        stage, model, seeds, args.workers, budget=0.0, max_rollouts=args.max_rollouts, check_t1=True
    )
    timed = run_regime(
        stage, model, seeds, args.workers, budget=args.budget, max_rollouts=None, check_t1=True
    )

    report = dict(
        gk_py_so=os.environ.get("GK_PY_SO"),
        seeds=seeds,
        workers=args.workers,
        fixed=fixed,
        timed=timed,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    for label, row in [("fixed_rollouts", fixed), ("timed_budget", timed)]:
        print(
            f"[{label}] off={row['mean_off']:,.1f} on={row['mean_on']:,.1f} "
            f"delta={row['mean_delta']:+,.1f} ± {1.96 * row['paired_se']:,.1f} (SE={row['paired_se']:,.1f}) | "
            f"W/L/T={row['wins_on']}/{row['wins_off']}/{row['ties']} | "
            f"SSS={row['sss_off']}/{row['n']} -> {row['sss_on']}/{row['n']} | "
            f"T1_coffee={row.get('t1_coffee_off', 0)} -> {row.get('t1_coffee_on', 0)} | "
            f"think/game={row['mean_game_think_off_s']:.2f}s -> {row['mean_game_think_on_s']:.2f}s | "
            f"rollouts/game={row['mean_rollouts_off']:.0f} -> {row['mean_rollouts_on']:.0f}",
            flush=True,
        )


if __name__ == "__main__":
    main()
