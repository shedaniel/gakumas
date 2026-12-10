#!/usr/bin/env python3
"""Benchmark Rust multi-turn beam search (`beam`) vs CRN racing (`race`) on real saved known deals.

    GK_DATA=/home/shedaniel/.t3/projects/gakumas/data \
        PYTHONPATH=server uv run --no-sync python tools/exam/beam_bench.py \
        --budgets 0.5,1.0,2.0 --workers 2

For each saved stage (`藤田ことね-24`, `葛城リーリヤ-24`, `氷渡香名江-24`, `氷渡香名江-12`,
`有村麻央-12`, `有村麻央-10`), rebuilds opening draw `order` and backward-FY `reshuffle_u`
from `$GK_DATA/road/traces`, constructs a faithful ground-truth battle with concrete `true_u`
sampled from `reshuffle_u` (so discard-entry order manipulation takes real effect!), and runs
full-battle replays under:
  - `known+ru`: opening draw order (`s.known`) + inferred `reshuffle_u` intervals (exact `road.py` view)
  - `known-only`: opening draw order (`s.known`) only (`s.reshuffle_u = ()`)
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reshuffle_study as rs  # noqa: E402
from gk.exam import deals, search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.stage import build  # noqa: E402
from gk.exam.traces import fold, snapshot_path  # noqa: E402

DEFAULT_STAGES = [
    ("藤田ことね", "24"),
    ("葛城リーリヤ", "24"),
    ("氷渡香名江", "24"),
    ("氷渡香名江", "12"),
    ("有村麻央", "12"),
    ("有村麻央", "10"),
]


def _resolve_config(data: Path, idol: str, stage: str, deal: dict) -> dict | None:
    """Locate the battle config JSON for `deal` from its traces' `.config.json` snapshots."""
    traces_dir = data / "road" / "traces"
    for tr in reversed(deal.get("tries") or ()):
        name = str(tr.get("trace") or "").split("#", 1)[0]
        if not name:
            continue
        sp = snapshot_path(traces_dir / name)
        if sp.is_file():
            cfg = json.loads(sp.read_text())
            if cfg.get("deck") and cfg.get("turns"):
                return ensure_compiled(cfg)
    return None


def load_saved_known_deals(data: Path, stages: list[tuple[str, str]]) -> list[dict]:
    """Load the primary known deal (most tries / best `reshuffle_u`) for each requested stage."""
    out: list[dict] = []
    for idol, stage in stages:
        recs = rs.load_deals([], data, idol, stage)
        cands = []
        for rec in recs:
            for key, d in rec["deals"].items():
                cfg = _resolve_config(data, idol, stage, d)
                if cfg is None or not d.get("order"):
                    continue
                ru = deals.infer_reshuffle_u(d["tries"])
                cands.append((len(ru), len(d["tries"]), len(d["order"]), key, d, cfg, ru))
        if not cands:
            continue
        cands.sort(key=lambda x: (x[0] > 0, x[1], x[0], x[2]), reverse=True)
        _, _, _, key, d, cfg, ru = cands[0]
        out.append({
            "label": f"{idol}-{stage}",
            "idol": idol,
            "stage": stage,
            "deal_key": key,
            "deck": list(cfg["deck"]),
            "order": list(d["order"]),
            "reshuffle_u": ru,
            "tries": len(d["tries"]),
            "cfg": cfg,
        })
    return out


def _sample_true_u(ru: list[list[float]], seed: int, length: int = 80) -> tuple[tuple[float, float], ...]:
    """Sample a concrete ground-truth backward-FY stream consistent with inferred `ru` intervals."""
    rng = random.Random(seed)
    out: list[tuple[float, float]] = []
    for k in range(max(len(ru), length)):
        if k < len(ru):
            lo, hi = float(ru[k][0]), float(ru[k][1])
            if 0.0 <= lo < hi <= 1.0:
                u = 0.5 * (lo + hi) if seed == 0 else lo + (hi - lo) * rng.random()
                delta = min(1e-12, (hi - lo) * 0.25)
                u = max(lo + delta, min(hi - delta, u))
                out.append((max(lo, u - delta), min(hi, u + delta)))
                continue
        u = max(1e-9, min(1.0 - 1e-9, rng.random()))
        out.append((u - 1e-12, u + 1e-12))
    return tuple(out)


def _setup_true_battle(item: dict, true_seed: int) -> tuple[sim.State, random.Random]:
    """Build turn-1 ground-truth state matching the saved deal's exact opening order & sampled true `u`."""
    s, rng = build(item["cfg"], seed=true_seed)
    # Reorder the initial deck (hand + deck) to match the saved deal's opening draw order
    s.deck.extend(s.hand)
    s.hand.clear()
    pool = list(s.deck)
    ordered: list[int] = []
    for name in item["order"]:
        fn = fold(name)
        idx = next((i for i in pool if fold(s.cards[i].name) == fn), None)
        if idx is not None:
            pool.remove(idx)
            ordered.append(idx)
    rng.shuffle(pool)
    s.deck = pool + ordered[::-1]
    s.known = len(ordered)
    s.reshuffle_u = _sample_true_u(item["reshuffle_u"], true_seed)
    s.reshuffle_pos = 0
    # Draw turn-1 hand cleanly (same as begin's turn-1 draw)
    n_draw = min(sim.HAND_MAX, sim.DRAW_PER_TURN + s.extra_draw)
    for _ in range(n_draw):
        if s.deck:
            s.hand.append(s.deck.pop())
    return s, rng


def replay_known_deal(
    item: dict,
    solver: str,
    budget: float,
    workers: int,
    use_ru: bool,
    true_seed: int = 0,
    search_seed: int = 0,
) -> dict:
    """Replay one full battle with exact `road.py`-style `deals.Known` + optional `reshuffle_u`."""
    s_true, game_rng = _setup_true_battle(item, true_seed)
    ru_known = item["reshuffle_u"] if use_ru else []
    known = deals.Known(item["order"], len(item["deck"]), reshuffle_u=ru_known)
    ru_tuple = tuple((float(lo), float(hi)) for lo, hi in ru_known)

    # Track solver view alignment at every turn start (matching road.py Mirror.sync_hand + end_turn)
    def make_solver_view(st: sim.State, hide_rng: random.Random) -> sim.State:
        view = st.copy()
        view.reshuffle_u = ru_tuple
        view.reshuffle_pos = st.reshuffle_pos
        known.align(view)
        if not use_ru:
            view.reshuffle_u = ()
            view.reshuffle_pos = 0
        sim.shuffle_pile(view, hide_rng)
        return view

    hide_rng = random.Random(f"hide:{true_seed}:{search_seed}")
    srng = random.Random(f"search:{true_seed}:{search_seed}")
    decisions = 0
    think_s = 0.0
    think_max = 0.0
    last_turn = s_true.turn

    # Initial alignment on turn 1
    _probe = s_true.copy()
    _probe.reshuffle_u = ru_tuple
    known.align(_probe)

    while not s_true.done:
        if s_true.turn_over:
            pos_before = s_true.reshuffle_pos
            sim.end_turn(s_true, game_rng)
            if use_ru and s_true.reshuffle_pos > pos_before and ru_tuple:
                steps = s_true.reshuffle_pos - pos_before
                pinned, total = deals.reshuffle_pin_stats(ru_tuple, steps + 1, pos_before)
                if total > 0 and pinned == total:
                    pred = [s_true.cards[i].name for i in s_true.hand] + [
                        s_true.cards[i].name for i in reversed(s_true.deck)
                    ]
                    known.extend_reshuffle(pred)
            continue

        if s_true.turn != last_turn:
            last_turn = s_true.turn

        acts = sim.legal_actions(s_true)
        if not acts:
            break
        if len(acts) == 1:
            a = acts[0]
            forced = ()
        else:
            view = make_solver_view(s_true, hide_rng)
            t0 = time.perf_counter()
            stats = search.evaluate(
                view,
                budget=budget,
                rng=random.Random(srng.getrandbits(64)),
                solver=solver,
                workers=workers,
            )
            dt = time.perf_counter() - t0
            think_s += dt
            think_max = max(think_max, dt)
            decisions += 1
            a = search.best(stats)
            forced = stats.choices.get(a, ())

        s_true.forced = forced
        sim.apply(s_true, a, game_rng)
        s_true.forced = ()

    return {
        "label": item["label"],
        "solver": solver,
        "budget": budget,
        "cond": "known+ru" if use_ru else "known-only",
        "true_seed": true_seed,
        "score": int(s_true.score),
        "decisions": decisions,
        "think_s": think_s,
        "think_max_s": think_max,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Benchmark race vs beam on saved known deals.")
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("GK_DATA", "data")))
    ap.add_argument("--solvers", default="race;beam", help="Semicolon-separated solver specs")
    ap.add_argument("--budgets", default="0.5,1.0,2.0")
    ap.add_argument("--conds", default="known+ru,known-only")
    ap.add_argument("--seeds", type=int, default=1, help="Number of ground-truth true_u seeds per deal")
    ap.add_argument("--workers", type=int, default=2, help="Rust search threads per decision")
    ap.add_argument("--jobs", type=int, default=2, help="Concurrent replay jobs")
    a = ap.parse_args()

    items = load_saved_known_deals(a.data, DEFAULT_STAGES)
    if not items:
        raise SystemExit("No saved known deals with config snapshots found")

    print(f"Loaded {len(items)} saved known deals:")
    for it in items:
        plan = search.plan_of(build(it["cfg"], seed=0)[0])
        print(
            f"  {it['label']:<14} plan={plan:<6} turns={len(it['cfg']['turns']):<2} "
            f"deck={len(it['deck']):<2} order={len(it['order']):<2} ru={len(it['reshuffle_u']):<2} tries={it['tries']}"
        )

    sep = ";" if ";" in a.solvers else ","
    solvers = [x.strip() for x in a.solvers.split(sep) if x.strip()]
    budgets = [float(x.strip()) for x in a.budgets.split(",") if x.strip()]
    conds = [x.strip() for x in a.conds.split(",") if x.strip()]

    for cond in conds:
        use_ru = cond == "known+ru"
        for budget in budgets:
            print(f"\n=== {cond} @ budget={budget:.2f}s (workers={a.workers}, seeds={a.seeds}) ===")
            tasks = [
                (it, solver, budget, a.workers, use_ru, sd)
                for it in items
                for solver in solvers
                for sd in range(a.seeds)
            ]
            rows: list[dict] = []
            with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
                futs = [ex.submit(replay_known_deal, *t) for t in tasks]
                for f in as_completed(futs):
                    rows.append(f.result())

            by_stage_solver: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
            for r in rows:
                by_stage_solver[(r["label"], r["solver"])].append(r)

            header = f"{'Stage':<14}" + "".join(f" | {sv:>22}" for sv in solvers)
            print(header)
            print("-" * len(header))
            base_solver = solvers[0]
            ratios: dict[str, list[float]] = {sv: [] for sv in solvers}
            wins: dict[str, int] = {sv: 0 for sv in solvers}
            for it in items:
                lbl = it["label"]
                base_mean = statistics.fmean(r["score"] for r in by_stage_solver[(lbl, base_solver)])
                line = f"{lbl:<14}"
                for sv in solvers:
                    rs_list = by_stage_solver[(lbl, sv)]
                    sc = statistics.fmean(r["score"] for r in rs_list)
                    mt = statistics.fmean(r["think_s"] / max(1, r["decisions"]) for r in rs_list)
                    mx = max(r["think_max_s"] for r in rs_list)
                    rel = (sc / base_mean - 1.0) * 100.0 if base_mean > 0 else 0.0
                    ratios[sv].append(sc / max(base_mean, 1.0))
                    if sv != base_solver and sc > base_mean:
                        wins[sv] += 1
                    tag = f"{sc:8,.0f} ({rel:+5.1f}%)" if sv != base_solver else f"{sc:8,.0f} ({mt:.2f}s)"
                    line += f" | {tag:>22}"
                print(line)
            print("-" * len(header))
            summary = f"{'GeoRatio/AvgT':<14}"
            for sv in solvers:
                gr = math.exp(statistics.fmean(math.log(max(x, 1e-6)) for x in ratios[sv]))
                sv_rows = [r for r in rows if r["solver"] == sv]
                mt = statistics.fmean(r["think_s"] / max(1, r["decisions"]) for r in sv_rows)
                mx = max(r["think_max_s"] for r in sv_rows)
                if sv == base_solver:
                    cell = f"1.000x ({mt:.2f}/{mx:.2f}s)"
                else:
                    cell = f"{gr:.3f}x W{wins[sv]}/{len(items)} ({mt:.2f}s)"
                summary += f" | {cell:>22}"
            print(summary)


if __name__ == "__main__":
    main()
