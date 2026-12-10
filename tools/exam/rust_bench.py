#!/usr/bin/env python3
"""Parity verification and gakumas-bench idolroad benchmark for the Rust exam search core (`gk_py`).

    GK_DATA=/home/shedaniel/.t3/projects/gakumas/data \
        /home/shedaniel/.t3/projects/gakumas/server/.venv/bin/python tools/exam/rust_bench.py \
        --parity --idolroad --budget 0.5 --modes rust-race,rust-distill
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import math
import os
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.exam import gbench, learned, search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.rulelang import card_to_rule, rules_dir, rules_of  # noqa: E402
from gk.exam.stage import build  # noqa: E402


def load_gk_py(so_path: Path | None = None):
    path = so_path or (ROOT / "target" / "release" / "libgk_py.so")
    if not path.is_file():
        raise SystemExit(f"missing {path}: run `cargo build --release -p gk-py` first")
    spec = importlib.util.spec_from_file_location("gk_py", str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def state_to_snapshot_json(s: sim.State) -> str:
    """Serialize a Python `sim.State` into JSON accepted by `gk_py.PyExam.from_snapshot`."""
    delayed = [[t, bool(at_end), rules_of(effs)] for t, at_end, effs in s.delayed]
    triggers = []
    for trig, left, expiry, count, owner in s.triggers:
        # `rules_of([trig])` returns [{"do": "trigger", "on": ..., "then": ...}]
        raw = rules_of([trig])[0]
        raw.pop("do", None)
        triggers.append({
            "trigger": raw,
            "left": left,
            "expiry": expiry,
            "count": count,
            "owner": owner,
        })
    snap = {
        "card_names": [c.name for c in s.cards],
        "mods": [list(m) for m in s.mods],
        "deck": list(s.deck),
        "hand": list(s.hand),
        "discard": list(s.discard),
        "removed": list(s.removed),
        "held": list(s.held),
        "turn": s.turn,
        "max_turns": s.max_turns,
        "mults": list(s.mults),
        "turn_types": list(s.turn_types),
        "score": int(s.score),
        "stamina": int(s.stamina),
        "max_stamina": int(s.max_stamina),
        "genki": int(s.genki),
        "impression": int(s.impression),
        "focus": int(s.focus),
        "motivation": int(s.motivation),
        "good": int(s.good),
        "perfect": int(s.perfect),
        "fullpower": int(s.fullpower),
        "fullpower_total": int(s.fullpower_total),
        "enthusiasm": int(s.enthusiasm),
        "consumed_genki": int(s.consumed_genki),
        "consumed_impression": int(s.consumed_impression),
        "consumed_stamina": int(s.consumed_stamina),
        "stance": s.stance or "",
        "stance_level": int(s.stance_level),
        "stance_counts": {k: int(v) for k, v in s.stance_counts.items()},
        "stance_changes": int(s.stance_changes),
        "tbuff": {k: int(v) for k, v in s.tbuff.items()},
        "cost_cut": int(s.cost_cut),
        "debuff_immune": int(s.debuff_immune),
        "debuff_order": list(s.debuff_order),
        "pct": {k: [[float(v), t] for v, t in xs] for k, xs in s.pct.items()},
        "plays_left": int(s.plays_left),
        "cards_used": int(s.cards_used),
        "turn_uses": int(s.turn_uses),
        "turn_active_uses": int(s.turn_active_uses),
        "turn_mental_uses": int(s.turn_mental_uses),
        "delayed": delayed,
        "triggers": triggers,
        "repeat": [[r.n, bool(r.active_only), r.uses, r.turns] for r in s.repeat],
        "next_cost": list(s.next_cost) if s.next_cost else None,
        "turn_over": bool(s.turn_over),
        "done": bool(s.done),
        "trouble": int(s.trouble),
        "last_type": s.last_type or "",
        "extra_draw": int(s.extra_draw),
        "meta": s.meta or "",
        "meta_half": int(s.meta_half),
        "known": int(s.known),
    }
    return json.dumps(snap, ensure_ascii=False)


def run_parity(gk_py, lib, q12_path: Path | None) -> None:
    print("== Differential Parity & Throughput Check ==")
    d = gbench.load("idolroad")
    assert d is not None, "idolroad dataset not found under GK_DATA/gbench"
    py_model = learned.Model.load(q12_path) if q12_path and q12_path.is_file() else None
    rs_model = gk_py.PyDistillModel.load(str(q12_path)) if q12_path and q12_path.is_file() else None

    # Sample 12 ok problems across plans (センス, ロジック, アノマリー)
    by_plan: dict[str, list[dict]] = collections.defaultdict(list)
    for p in d["problems"]:
        c = gbench.convert(p, 0, d)
        if c["status"] == "ok" and c["config"] is not None:
            if len(by_plan[c["plan"]]) < 4:
                by_plan[c["plan"]].append(ensure_compiled(c["config"]))

    val_diffs = []
    mlp_diffs = []
    checked_states = 0
    for plan, cfgs in sorted(by_plan.items()):
        for cfg in cfgs:
            custom_json = json.dumps((cfg.get("rules") or {}).get("custom") or {}, ensure_ascii=False)
            s, rng = build(cfg, seed=0)
            w = search.weights_for(s)
            for _ in range(8):
                if s.done:
                    break
                re = gk_py.PyExam.from_snapshot(lib, state_to_snapshot_json(s), custom_json, 0)
                pv = search.value(s, w)
                rv = re.heuristic_value()
                val_diffs.append(abs(pv - rv))
                if py_model is not None and rs_model is not None:
                    pm = float(py_model.raw([s])[0])
                    rm = float(re.distill_raw(rs_model))
                    mlp_diffs.append(abs(pm - rm))
                checked_states += 1
                acts = sim.legal_actions(s)
                sim.step(s, rng.choice(acts), rng)

    print(f"  checked {checked_states} mid-battle states across {sorted(by_plan.keys())}")
    print(f"  search.value parity:    max_abs_diff = {max(val_diffs):.3e}, mean = {statistics.fmean(val_diffs):.3e}")
    if mlp_diffs:
        mname = q12_path.name if q12_path else "model"
        print(f"  {mname} raw MLP parity: max_abs_diff = {max(mlp_diffs):.3e}, mean = {statistics.fmean(mlp_diffs):.3e}")

    # Throughput comparison on a representative stage (first センス ok problem)
    sample_cfg = by_plan["センス"][0]
    cfg_json = json.dumps(sample_cfg, ensure_ascii=False)
    py_s, _ = build(sample_cfg, seed=0)
    rs_e = gk_py.PyExam.from_stage_json(lib, cfg_json, seed=0)

    # 1) Python race (1.0s budget, 1 worker, z=1e9 for clean raw throughput)
    t0 = time.perf_counter()
    py_stats = search.evaluate(py_s, budget=1.0, rng=random.Random(42), workers=1, solver="race:z=1e9")
    dt_py = time.perf_counter() - t0
    py_rolls = sum(v[1] for v in py_stats.values())

    # 2) Rust heuristic race (1.0s budget, 1 worker, z=1e9 for clean raw throughput + normal z=2.5)
    t0 = time.perf_counter()
    rs_res_raw = rs_e.evaluate(budget=0.5, workers=1, seed=42, z=1e9, collect_traces=False)
    dt_rs_raw = time.perf_counter() - t0
    rs_rps = rs_res_raw["total_rollouts"] / dt_rs_raw

    # 3) Rust distilled race (0.5s budget, 1 worker, z=1e9 for clean raw throughput)
    rs_distill_rps = 0.0
    if rs_model is not None:
        t0 = time.perf_counter()
        rs_d_raw = rs_e.evaluate(budget=0.5, workers=1, seed=42, z=1e9, model=rs_model, collect_traces=False)
        dt_rs_d = time.perf_counter() - t0
        rs_distill_rps = rs_d_raw["total_rollouts"] / dt_rs_d

    # 4) Python distilled race (1.0s budget, 1 worker)
    py_distill_rps = 0.0
    if q12_path and q12_path.is_file():
        t0 = time.perf_counter()
        py_ds = search.evaluate(
            py_s, budget=1.0, rng=random.Random(42), workers=1,
            solver=f"race:model={q12_path},z=1e9",
        )
        dt_py_d = time.perf_counter() - t0
        py_distill_rps = sum(v[1] for v in py_ds.values()) / dt_py_d

    print(f"  1-core throughput (z=1e9, single position):")
    print(f"    Python heuristic race:   {py_rolls / dt_py:8.1f} rollouts/s ({py_rolls} in {dt_py:.2f}s)")
    print(f"    Rust   heuristic race:   {rs_rps:8.1f} rollouts/s ({rs_rps / max(py_rolls / dt_py, 1e-6):.1f}x faster)")
    if rs_model is not None:
        mname = q12_path.name if q12_path else "model"
        print(f"    Python {mname} distill race: {py_distill_rps:8.1f} rollouts/s")
        print(f"    Rust   {mname} distill race: {rs_distill_rps:8.1f} rollouts/s ({rs_distill_rps / max(py_distill_rps, 1e-6):.1f}x faster)")

    # 5) Coupled-deal deck evaluation speed (24 decks x 16 deals on 1 core)
    decks = [list(sample_cfg["deck"]) for _ in range(24)]
    t0 = time.perf_counter()
    _ = gk_py.rollout_deck(lib, cfg_json, decks, n_deals=16, seed0=5000, coupled=True, workers=1)
    dt_deck_h = time.perf_counter() - t0
    print(f"    Rust coupled rollout_deck (heuristic, 16 deals): {24 / dt_deck_h:7.1f} decks/s/core")
    if rs_model is not None:
        mname = q12_path.name if q12_path else "model"
        t0 = time.perf_counter()
        _ = gk_py.rollout_deck(
            lib, cfg_json, decks, n_deals=16, seed0=5000, coupled=True, workers=1, model=rs_model,
        )
        dt_deck_d = time.perf_counter() - t0
        print(f"    Rust coupled rollout_deck ({mname}, 16 deals): {24 / dt_deck_d:7.1f} decks/s/core")


def _run_py_race_proc(args: tuple) -> dict:
    item, budget, workers = args
    s, rng = build(item["cfg"], seed=0)
    hidden = random.Random("hide:0")
    decisions = 0
    total_rollouts = 0
    think_s = 0.0
    think_max = 0.0
    k = 0
    while not s.done:
        acts = sim.legal_actions(s)
        forced = ()
        if len(acts) == 1:
            a = acts[0]
        else:
            view = s.copy()
            hidden.shuffle(view.deck)
            ts = time.perf_counter()
            st = search.evaluate(view, budget, random.Random(f"race:0:{k}"), workers=workers)
            dt = time.perf_counter() - ts
            think_s += dt
            think_max = max(think_max, dt)
            decisions += 1
            total_rollouts += sum(v[1] for v in st.values())
            a = search.best(st)
            forced = st.choices.get(a, ())
            k += 1
        s.forced = forced
        sim.step(s, a, rng)
        s.forced = ()
    return {
        **item,
        "score": s.score,
        "decisions": decisions,
        "total_rollouts": total_rollouts,
        "think_s": think_s,
        "think_max_s": think_max,
    }


def run_idolroad(
    gk_py,
    lib,
    q12_path: Path | None,
    modes: list[str],
    budget: float,
    limit: int,
    jobs: int,
    workers: int,
    status_filter: set[str],
    known_deal: bool = False,
    max_rollouts: int | None = None,
    dataset: str = "idolroad",
) -> None:
    d = gbench.load(dataset)
    assert d is not None, f"{dataset} dataset not found under GK_DATA/gbench"
    hiro = {
        pid: {int(k): v[0] for k, v in eps.items()}
        for pid, eps in ((d.get("hiro") or {}).get("episodes") or {}).items()
    }
    rs_model = gk_py.PyDistillModel.load(str(q12_path)) if q12_path and q12_path.is_file() else None

    problems = []
    for p in d["problems"]:
        c = gbench.convert(p, 0, d)
        if c["status"] not in status_filter or c["config"] is None:
            continue
        bk = gbench.best_known(d, p["id"]).get(0)
        if not bk:
            continue
        cfg = ensure_compiled(c["config"])
        problems.append({
            "id": p["id"],
            "name": p.get("name") or "",
            "plan": c["plan"],
            "status": c["status"],
            "bk": bk,
            "hiro": hiro.get(p["id"], {}).get(0),
            "cfg": cfg,
            "cfg_json": json.dumps(cfg, ensure_ascii=False),
        })

    if limit > 0:
        problems = problems[:limit]

    print(
        f"\n== gakumas-bench {dataset} ({len(problems)} problems, slot 0, "
        f"budget={budget}s, max_rollouts={max_rollouts}, jobs={jobs}, workers={workers}) =="
    )

    for mode in modes:
        t0 = time.perf_counter()
        results = []

        def run_one(item: dict) -> dict:
            if mode == "rust-race":
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                r = e.play_game(
                    budget=budget, max_rollouts=max_rollouts, workers=workers, seed=0, known_deal=known_deal,
                )
                return {**item, **r}
            elif mode == "rust-distill":
                assert rs_model is not None, "distilled model not found"
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                r = e.play_game(
                    budget=budget, max_rollouts=max_rollouts, workers=workers, seed=0,
                    model=rs_model, known_deal=known_deal,
                )
                return {**item, **r}
            elif mode.startswith("rust-hybrid:"):
                assert rs_model is not None, "distilled model not found"
                distill_plans = {x.strip() for x in mode.split(":", 1)[1].split("+") if x.strip()}
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                use_m = rs_model if item["plan"] in distill_plans else None
                r = e.play_game(
                    budget=budget, max_rollouts=max_rollouts, workers=workers, seed=0,
                    model=use_m, known_deal=known_deal,
                )
                return {**item, **r}
            elif mode == "rust-greedy":
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                ts = time.perf_counter()
                sc, _ = e.playout(seed=0)
                dt = time.perf_counter() - ts
                return {**item, "score": int(round(sc)), "decisions": 0, "total_rollouts": 1, "think_s": dt, "think_max_s": dt}
            elif mode == "rust-distill-greedy":
                assert rs_model is not None, "distilled model not found"
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                ts = time.perf_counter()
                sc, _ = e.playout(seed=0, model=rs_model)
                dt = time.perf_counter() - ts
                return {**item, "score": int(round(sc)), "decisions": 0, "total_rollouts": 1, "think_s": dt, "think_max_s": dt}
            elif mode == "rust-race-d2":
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                r = e.play_game(budget=budget, workers=workers, seed=0, depth=2, known_deal=known_deal)
                return {**item, **r}
            elif mode == "rust-beam" or mode.startswith("rust-beam:"):
                bkw: dict = {}
                _, _, args = mode.partition(":")
                if args:
                    for kv in args.split(","):
                        k, v = kv.split("=", 1)
                        if k == "mode":
                            bkw["beam_mode"] = v
                        elif k in ("width", "depth", "worlds", "rollout_depth"):
                            bkw[f"beam_{k}"] = int(v)
                e = gk_py.PyExam.from_stage_json(lib, item["cfg_json"], seed=0)
                r = e.play_game(budget=budget, workers=workers, seed=0, solver="beam", known_deal=known_deal, **bkw)
                return {**item, **r}
            elif mode == "py-race":
                s, rng = build(item["cfg"], seed=0)
                hidden = random.Random("hide:0")
                decisions = 0
                total_rollouts = 0
                think_s = 0.0
                think_max = 0.0
                k = 0
                while not s.done:
                    acts = sim.legal_actions(s)
                    forced = ()
                    if len(acts) == 1:
                        a = acts[0]
                    else:
                        view = s.copy()
                        hidden.shuffle(view.deck)
                        ts = time.perf_counter()
                        st = search.evaluate(view, budget, random.Random(f"race:0:{k}"), workers=workers)
                        dt = time.perf_counter() - ts
                        think_s += dt
                        think_max = max(think_max, dt)
                        decisions += 1
                        total_rollouts += sum(v[1] for v in st.values())
                        a = search.best(st)
                        forced = st.choices.get(a, ())
                        k += 1
                    s.forced = forced
                    sim.step(s, a, rng)
                    s.forced = ()
                return {
                    **item,
                    "score": s.score,
                    "decisions": decisions,
                    "total_rollouts": total_rollouts,
                    "think_s": think_s,
                    "think_max_s": think_max,
                }
            else:
                raise ValueError(f"unknown mode {mode}")

        if mode == "py-race":
            with ProcessPoolExecutor(max_workers=jobs) as ex:
                futs = [ex.submit(_run_py_race_proc, (it, budget, workers)) for it in problems]
                for f in as_completed(futs):
                    results.append(f.result())
        else:
            # Rust releases GIL via py.allow_threads(), so ThreadPoolExecutor scales linearly!
            with ThreadPoolExecutor(max_workers=jobs) as ex:
                futs = [ex.submit(run_one, it) for it in problems]
                for f in as_completed(futs):
                    results.append(f.result())

        wall = time.perf_counter() - t0
        all_pairs = [(r["score"], r["bk"]) for r in results]
        hiro_pairs = [(r["hiro"], r["bk"]) for r in results if r["hiro"]]
        mine_hiro_pairs = [(r["score"], r["bk"]) for r in results if r["hiro"]]
        tot_dec = sum(r["decisions"] for r in results)
        tot_rolls = sum(r["total_rollouts"] for r in results)
        tot_think = sum(r["think_s"] for r in results)
        rps = tot_rolls / max(tot_think, 1e-6)

        print(
            f"\n[{mode} @ {budget}s] wall={wall:.1f}s | {len(results)} games, {tot_dec} decisions, "
            f"{tot_rolls:,} rollouts ({rps:,.0f} rollouts/s/game-thread) | "
            f"mean_think={tot_think / max(tot_dec, 1):.3f}s"
        )
        print(
            f"  OVERALL vs-oracle ratio: {gbench.geo_ratio(all_pairs):.4f} "
            f"| on hiro's {len(hiro_pairs)} games: ours {gbench.geo_ratio(mine_hiro_pairs):.4f} "
            f"vs hiro {gbench.geo_ratio(hiro_pairs):.4f}"
        )
        by_plan = collections.defaultdict(list)
        for r in results:
            by_plan[r["plan"]].append(r)
        parts = []
        for pl, rs in sorted(by_plan.items()):
            gr = gbench.geo_ratio([(x["score"], x["bk"]) for x in rs])
            hr = gbench.geo_ratio([(x["hiro"], x["bk"]) for x in rs if x["hiro"]])
            parts.append(f"{pl} ({len(rs)}): {gr:.4f}" + (f" [hiro {hr:.4f}]" if hr else ""))
        print("  by plan: " + " | ".join(parts))


def run_stages(
    gk_py,
    lib,
    model_path: Path | None,
    stage_names: list[str],
    seeds: int,
    budget: float,
    max_rollouts: int | None,
    jobs: int,
    workers: int,
) -> None:
    from gk.config import CONFIG

    rs_model = gk_py.PyDistillModel.load(str(model_path)) if model_path and model_path.is_file() else None
    assert rs_model is not None, f"distilled model not found: {model_path}"
    stages_dir = CONFIG.data / "road" / "stages"

    print(
        f"\n== Held-out live road stages ({', '.join(stage_names)}, {seeds} seeds, "
        f"budget={budget}s, max_rollouts={max_rollouts}) =="
    )
    for name in stage_names:
        p = stages_dir / f"{name}.json"
        if not p.is_file():
            print(f"  {name}: MISSING ({p})")
            continue
        cfg = ensure_compiled(json.loads(p.read_text()))
        cfg_json = json.dumps(cfg, ensure_ascii=False)

        def eval_seed(seed: int) -> tuple[float, float, int, int]:
            e1 = gk_py.PyExam.from_stage_json(lib, cfg_json, seed=seed)
            gh, _ = e1.playout(seed=seed)
            e2 = gk_py.PyExam.from_stage_json(lib, cfg_json, seed=seed)
            gd, _ = e2.playout(seed=seed, model=rs_model)
            e3 = gk_py.PyExam.from_stage_json(lib, cfg_json, seed=seed)
            rh = e3.play_game(budget=budget, max_rollouts=max_rollouts, workers=workers, seed=seed)["score"]
            e4 = gk_py.PyExam.from_stage_json(lib, cfg_json, seed=seed)
            rd = e4.play_game(budget=budget, max_rollouts=max_rollouts, workers=workers, seed=seed, model=rs_model)["score"]
            return gh, gd, rh, rd

        with ThreadPoolExecutor(max_workers=jobs) as ex:
            rows = list(ex.map(eval_seed, range(100, 100 + seeds)))
        m_gh = statistics.fmean(r[0] for r in rows)
        m_gd = statistics.fmean(r[1] for r in rows)
        m_rh = statistics.fmean(r[2] for r in rows)
        m_rd = statistics.fmean(r[3] for r in rows)
        print(
            f"  {name:14s} | greedy: heur {m_gh:8.0f} vs distill {m_gd:8.0f} (x{m_gd / max(m_gh, 1):.3f}) | "
            f"race: heur {m_rh:8.0f} vs distill {m_rd:8.0f} (x{m_rd / max(m_rh, 1):.3f})"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--so", type=Path, default=None)
    ap.add_argument("--model", type=Path, default=Path.home() / ".cache/gk-research/q12.npz")
    ap.add_argument("--parity", action="store_true")
    ap.add_argument("--idolroad", action="store_true")
    ap.add_argument("--dataset", default="idolroad")
    ap.add_argument("--stages", default="", help="Comma-separated saved road stage stems to spot-check")
    ap.add_argument("--stage-seeds", type=int, default=16)
    ap.add_argument("--modes", default="rust-race,rust-distill")
    ap.add_argument("--budget", type=float, default=0.5)
    ap.add_argument("--max-rollouts", type=int, default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--status", default="ok")
    ap.add_argument("--known", action="store_true", help="Expose exact draw pile order (fixed-seed known deal)")
    a = ap.parse_args()

    gk_py = load_gk_py(a.so)
    lib = gk_py.PyLibrary.from_dir(str(rules_dir()))
    print(f"loaded gk_py v{gk_py.version()} ({len(lib)} cards, {lib.item_count()} items)")

    if a.parity:
        run_parity(gk_py, lib, a.model)
    if a.idolroad:
        sep = ";" if ";" in a.modes else ","
        run_idolroad(
            gk_py,
            lib,
            a.model,
            [m.strip() for m in a.modes.split(sep) if m.strip()],
            a.budget,
            a.limit,
            a.jobs,
            a.workers,
            set(a.status.split(",")),
            known_deal=a.known,
            max_rollouts=a.max_rollouts,
            dataset=a.dataset,
        )
    if a.stages:
        run_stages(
            gk_py,
            lib,
            a.model,
            [s.strip() for s in a.stages.split(",") if s.strip()],
            a.stage_seeds,
            a.budget,
            a.max_rollouts,
            a.jobs,
            a.workers,
        )


if __name__ == "__main__":
    main()
