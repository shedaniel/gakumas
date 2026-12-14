#!/usr/bin/env python3
"""Export full-horizon Produce trajectories for Colab GPU value-network training.

Extracts weekly snapshots aligned with `crates/gk-produce/src/sim/terminal.rs::Request`:
  (week, stats, growth_pct, stamina, max_stamina, p_points, deck, drinks, items,
   custom_slots, triggers, midterm_result) -> final_evaluation

Supports three input sources:
  1. `--sim-dump runs.jsonl ...`: JSONL output from `produce_sim --dump <PATH>`
  2. `--trajectory-jsonl traj.jsonl ...`: pre-formatted trajectory snapshots (one JSON object per line)
  3. `--live-runs-dir DIR`: completed live/auto run JSONs under `GK_DATA/produce/runs/`
  4. `--synthetic N`: synthetic full-horizon runs for offline dry-runs and unit tests

Outputs a compressed `.npz` ready to upload to Colab (`train_produce_value.ipynb`).
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

TOTAL_WEEKS = 18
MIDTERM_WEEK = 10

# Exact 32 dense features aligned with `crates/gk-produce/src/sim/terminal.rs::Request`.
PRODUCE_DENSE_FEATURES: tuple[str, ...] = (
    "week_norm",
    "weeks_left",
    "post_midterm",
    "vo",
    "da",
    "vi",
    "stat_sum",
    "stat_max",
    "stat_min",
    "growth_vo",
    "growth_da",
    "growth_vi",
    "stamina",
    "max_stamina",
    "stamina_ratio",
    "p_points",
    "deck_size",
    "upgraded_cards",
    "drinks_count",
    "items_count",
    "custom_cards",
    "custom_picks_total",
    "rests_used",
    "upgrade_count",
    "delete_count",
    "rerolls_left",
    "trig_cards_acquired",
    "trig_slot1",
    "trig_school_end",
    "trig_every3",
    "midterm_score_k",
    "midterm_rank",
)
N_PRODUCE_DENSE = len(PRODUCE_DENSE_FEATURES)

PRODUCE_VALUE_JSON_KEYS: tuple[str, ...] = (
    "schema_version",
    "model_kind",
    "feature_names",
    "n_dense",
    "card_names",
    "card_emb_dim",
    "card_emb",
    "drink_names",
    "drink_emb_dim",
    "drink_emb",
    "item_names",
    "item_emb_dim",
    "item_emb",
    "h1",
    "h2",
    "w1",
    "b1",
    "w2",
    "b2",
    "w3",
    "b3",
    "mu",
    "sd",
    "ymu",
    "ysd",
)


def _build_vocab(names: Sequence[str]) -> tuple[list[str], dict[str, int]]:
    vocab = ["?"] + sorted({str(n) for n in names if n and str(n) != "?"})
    return vocab, {name: i for i, name in enumerate(vocab)}


def _parse_stats(raw: Any) -> tuple[float, float, float]:
    if isinstance(raw, Mapping):
        return float(raw.get("vo", 0)), float(raw.get("da", 0)), float(raw.get("vi", 0))
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return float(raw[0]), float(raw[1]), float(raw[2])
    return 0.0, 0.0, 0.0


def _parse_growth(raw: Any) -> tuple[float, float, float]:
    if raw is None:
        return 0.0, 0.0, 0.0
    return _parse_stats(raw)


def _parse_triggers(raw: Any) -> tuple[float, float, float, float]:
    if not isinstance(raw, Mapping):
        return 0.0, 0.0, 0.0, 0.0
    return (
        float(raw.get("cards_acquired", 0)),
        float(raw.get("slot1", 0)),
        float(raw.get("school_end", 0)),
        float(raw.get("every3", 0)),
    )


def _parse_custom_slots(raw: Any, fallback_count: int = 0) -> tuple[float, float]:
    if isinstance(raw, Mapping) and raw:
        n_cards = len(raw)
        n_picks = sum(len(v) if isinstance(v, (list, tuple)) else 1 for v in raw.values())
        return float(n_cards), float(n_picks)
    return float(fallback_count), float(fallback_count)


def _parse_midterm(snap: Mapping[str, Any]) -> tuple[float, float]:
    mr = snap.get("midterm_result")
    score = snap.get("midterm_score")
    rank = snap.get("midterm_rank")
    if isinstance(mr, Mapping):
        if score is None:
            score = mr.get("score")
        if rank is None:
            rank = mr.get("rank")
    score_k = float(score) / 1000.0 if score is not None else 0.0
    rank_f = float(rank) if rank is not None else 0.0
    return score_k, rank_f


def encode_produce_dense(snap: Mapping[str, Any]) -> list[float]:
    """Encode a `terminal.rs`-aligned Produce state snapshot into 32 dense floats."""
    week = int(snap.get("week", 1))
    vo, da, vi = _parse_stats(snap.get("stats"))
    gvo, gda, gvi = _parse_growth(snap.get("growth_pct"))
    stamina = float(snap.get("stamina", 0))
    max_stamina = max(1.0, float(snap.get("max_stamina", 1)))
    p_points = float(snap.get("p_points", 0))
    deck = list(snap.get("deck") or ())
    drinks = list(snap.get("drinks") or ())
    items = list(snap.get("items") or ())
    upgraded = sum(1 for c in deck if str(c).endswith("+"))
    custom_cards, custom_picks = _parse_custom_slots(
        snap.get("custom_slots"), int(snap.get("custom_count", 0))
    )
    t_acq, t_s1, t_sch, t_e3 = _parse_triggers(snap.get("triggers"))
    mid_score_k, mid_rank = _parse_midterm(snap)

    vec = [
        week / float(TOTAL_WEEKS),
        float(max(0, TOTAL_WEEKS - week)),
        1.0 if week >= MIDTERM_WEEK else 0.0,
        vo,
        da,
        vi,
        vo + da + vi,
        max(vo, da, vi),
        min(vo, da, vi),
        gvo,
        gda,
        gvi,
        stamina,
        max_stamina,
        stamina / max_stamina,
        p_points,
        float(len(deck)),
        float(upgraded),
        float(len(drinks)),
        float(len(items)),
        custom_cards,
        custom_picks,
        float(snap.get("rests_used", 0)),
        float(snap.get("upgrade_count", 0)),
        float(snap.get("delete_count", 0)),
        float(snap.get("rerolls_left", 0)),
        t_acq,
        t_s1,
        t_sch,
        t_e3,
        mid_score_k,
        mid_rank,
    ]
    assert len(vec) == N_PRODUCE_DENSE
    return vec


def snapshots_from_sim_run(run: Mapping[str, Any], run_id: int) -> list[dict[str, Any]]:
    """Extract weekly trajectory snapshots from one `produce_sim --dump` JSON object."""
    final_eval = float(run["eval_score"])
    passed = run.get("failed_week") is None
    trace = run.get("trace") or []
    acquisitions = run.get("acquisitions") or []
    growth_pct = run.get("growth_pct")
    items = list(run.get("items") or ())
    mid_score = run.get("midterm_score")
    mid_rank = run.get("midterm_rank")

    # Group card acquisitions by week so we can reconstruct approximate deck at each week.
    acq_by_week: dict[int, list[str]] = {}
    for acq in acquisitions:
        w = int(acq.get("week", 0))
        name = acq.get("card") or acq.get("name")
        if name:
            acq_by_week.setdefault(w, []).append(str(name))

    deck_so_far: list[str] = list(acq_by_week.get(0, ()))
    rests_used = 0
    cards_acquired = 0
    school_end = 0
    slot1 = 0
    every3 = 0

    out: list[dict[str, Any]] = []
    for step in trace:
        week = int(step["week"])
        new_cards = acq_by_week.get(week, [])
        for card in new_cards:
            deck_so_far.append(card)
            cards_acquired += 1
            if len(deck_so_far) >= 17 and slot1 < 5:
                slot1 += 1
            if cards_acquired % 3 == 0 and every3 < 5:
                every3 += 1

        action = str(step.get("action", ""))
        if "休む" in action or "rest" in action.lower():
            rests_used += 1
        if "授業" in action or "class" in action.lower():
            school_end = min(3, school_end + 1)

        # If trace has no acquisitions, fall back to final_deck slice up to deck_size.
        deck_snap = list(deck_so_far)
        target_len = int(step.get("deck_size", len(deck_snap)))
        if not deck_snap and run.get("final_deck"):
            deck_snap = list(run["final_deck"])[:target_len]

        snap: dict[str, Any] = {
            "run_id": run_id,
            "week": week,
            "stats": list(step.get("stats", [0, 0, 0])),
            "growth_pct": growth_pct,
            "stamina": int(step.get("stamina", 0)),
            "max_stamina": int(step.get("max_stamina", 40)),
            "p_points": int(step.get("p_points", 0)),
            "deck": deck_snap,
            "drinks": list(step.get("drinks") or ()),
            "items": items,
            "custom_slots": {},
            "custom_count": int(run.get("custom_count", 0)) if week >= 15 else 0,
            "rests_used": rests_used,
            "upgrade_count": 0,
            "delete_count": 0,
            "rerolls_left": 0,
            "triggers": {
                "cards_acquired": cards_acquired,
                "slot1": slot1,
                "school_end": school_end,
                "every3": every3,
            },
            "midterm_score": mid_score if week >= MIDTERM_WEEK else None,
            "midterm_rank": mid_rank if week >= MIDTERM_WEEK else None,
            "final_evaluation": final_eval,
            "passed": passed,
        }
        out.append(snap)
    return out


def snapshots_from_live_run(run: Mapping[str, Any], run_id: int) -> list[dict[str, Any]]:
    """Extract trajectory snapshots from a completed live/auto run JSON under `produce/runs/`."""
    final_eval = run.get("eval_score")
    if final_eval is None:
        final_eval = run.get("final_score")
    if final_eval is None:
        return []
    final_eval_f = float(final_eval)
    passed = str(run.get("status", "")).lower() in ("completed", "finished", "cleared", "ok") or (
        run.get("final_rank") is not None
    )

    history = run.get("history") or []
    seen_weeks: set[int] = set()
    out: list[dict[str, Any]] = []
    for h in history:
        w = h.get("week")
        if w is None:
            continue
        week = int(w)
        if week in seen_weeks or week < 1 or week >= TOTAL_WEEKS:
            continue
        seen_weeks.add(week)
        snap = {
            "run_id": run_id,
            "week": week,
            "stats": h.get("stats") or run.get("stats") or [0, 0, 0],
            "growth_pct": h.get("growth_pct") or run.get("growth_pct"),
            "stamina": int(h.get("stamina", run.get("stamina", 0))),
            "max_stamina": int(h.get("max_stamina", run.get("max_stamina", 40))),
            "p_points": int(h.get("p_points", run.get("p_points", 0))),
            "deck": list(h.get("deck") or run.get("deck") or ()),
            "drinks": list(h.get("drinks") or run.get("drinks") or ()),
            "items": list(h.get("items") or run.get("items") or ()),
            "custom_slots": h.get("custom_slots") or {},
            "triggers": h.get("triggers") or {},
            "midterm_score": h.get("midterm_score") if week >= MIDTERM_WEEK else None,
            "midterm_rank": h.get("midterm_rank") if week >= MIDTERM_WEEK else None,
            "final_evaluation": final_eval_f,
            "passed": passed,
        }
        out.append(snap)
    return out


def pack_produce_trajectories(
    snapshots: Sequence[Mapping[str, Any]],
    meta: dict[str, Any] | None = None,
) -> dict[str, np.ndarray]:
    """Pack Produce trajectory snapshots into a compact `.npz` dictionary."""
    if not snapshots:
        raise ValueError("Cannot pack empty Produce trajectory dataset")

    all_cards: set[str] = set()
    all_drinks: set[str] = set()
    all_items: set[str] = set()
    for s in snapshots:
        all_cards.update(str(c) for c in (s.get("deck") or ()))
        all_drinks.update(str(d) for d in (s.get("drinks") or ()))
        all_items.update(str(it) for it in (s.get("items") or ()))

    card_names, card_idx = _build_vocab(sorted(all_cards))
    drink_names, drink_idx = _build_vocab(sorted(all_drinks))
    item_names, item_idx = _build_vocab(sorted(all_items))

    x_rows: list[list[float]] = []
    y_rows: list[float] = []
    passed_rows: list[int] = []
    week_rows: list[int] = []
    run_rows: list[int] = []

    card_counts: list[int] = []
    card_ids: list[int] = []
    drink_counts: list[int] = []
    drink_ids: list[int] = []
    item_counts: list[int] = []
    item_ids: list[int] = []

    for i, s in enumerate(snapshots):
        x_rows.append(encode_produce_dense(s))
        y_rows.append(float(s["final_evaluation"]))
        passed_rows.append(1 if s.get("passed", True) else 0)
        week_rows.append(int(s.get("week", 1)))
        run_rows.append(int(s.get("run_id", i)))

        c_ids = [card_idx.get(str(c), 0) for c in (s.get("deck") or ())]
        card_counts.append(len(c_ids))
        card_ids.extend(c_ids)

        d_ids = [drink_idx.get(str(d), 0) for d in (s.get("drinks") or ())]
        drink_counts.append(len(d_ids))
        drink_ids.extend(d_ids)

        it_ids = [item_idx.get(str(it), 0) for it in (s.get("items") or ())]
        item_counts.append(len(it_ids))
        item_ids.extend(it_ids)

    full_meta = {
        "schema_version": 1,
        "n_dense": N_PRODUCE_DENSE,
        "n_samples": len(x_rows),
        "n_runs": len(set(run_rows)),
        "card_vocab": len(card_names),
        "drink_vocab": len(drink_names),
        "item_vocab": len(item_names),
        **(meta or {}),
    }
    return {
        "X": np.asarray(x_rows, dtype=np.float32),
        "Y": np.asarray(y_rows, dtype=np.float32),
        "passed": np.asarray(passed_rows, dtype=np.int8),
        "weeks": np.asarray(week_rows, dtype=np.int32),
        "run_ids": np.asarray(run_rows, dtype=np.int64),
        "feature_names": np.asarray(PRODUCE_DENSE_FEATURES),
        "card_names": np.asarray(card_names),
        "card_counts": np.asarray(card_counts, dtype=np.int32),
        "card_ids": np.asarray(card_ids, dtype=np.int32),
        "drink_names": np.asarray(drink_names),
        "drink_counts": np.asarray(drink_counts, dtype=np.int32),
        "drink_ids": np.asarray(drink_ids, dtype=np.int32),
        "item_names": np.asarray(item_names),
        "item_counts": np.asarray(item_counts, dtype=np.int32),
        "item_ids": np.asarray(item_ids, dtype=np.int32),
        "meta_json": np.array(json.dumps(full_meta, ensure_ascii=False)),
    }


def write_produce_dataset(path: Path, arrays: dict[str, np.ndarray]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **arrays)
    return path


def write_produce_value_json(
    path: Path,
    *,
    card_names: Sequence[str],
    card_emb: np.ndarray,
    drink_names: Sequence[str],
    drink_emb: np.ndarray,
    item_names: Sequence[str],
    item_emb: np.ndarray,
    w1: np.ndarray,
    b1: np.ndarray,
    w2: np.ndarray,
    b2: np.ndarray,
    w3: np.ndarray,
    b3: float,
    mu: np.ndarray,
    sd: np.ndarray,
    ymu: float,
    ysd: float,
    metrics: dict[str, Any] | None = None,
) -> Path:
    """Write compact Rust-loadable `produce_value.json` for `terminal.rs` control variates."""
    c_emb = np.ascontiguousarray(card_emb, dtype=np.float32)
    d_emb = np.ascontiguousarray(drink_emb, dtype=np.float32)
    i_emb = np.ascontiguousarray(item_emb, dtype=np.float32)
    b1_f32 = np.ascontiguousarray(b1, dtype=np.float32).reshape(-1)
    b2_f32 = np.ascontiguousarray(b2, dtype=np.float32).reshape(-1)

    payload: dict[str, Any] = {
        "schema_version": 1,
        "model_kind": "produce_value_mlp",
        "feature_names": list(PRODUCE_DENSE_FEATURES),
        "n_dense": N_PRODUCE_DENSE,
        "card_names": list(card_names),
        "card_emb_dim": int(c_emb.shape[1]),
        "card_emb": c_emb.reshape(-1).tolist(),
        "drink_names": list(drink_names),
        "drink_emb_dim": int(d_emb.shape[1]),
        "drink_emb": d_emb.reshape(-1).tolist(),
        "item_names": list(item_names),
        "item_emb_dim": int(i_emb.shape[1]),
        "item_emb": i_emb.reshape(-1).tolist(),
        "h1": int(b1_f32.shape[0]),
        "h2": int(b2_f32.shape[0]),
        "w1": np.ascontiguousarray(w1, dtype=np.float32).reshape(-1).tolist(),
        "b1": b1_f32.tolist(),
        "w2": np.ascontiguousarray(w2, dtype=np.float32).reshape(-1).tolist(),
        "b2": b2_f32.tolist(),
        "w3": np.ascontiguousarray(w3, dtype=np.float32).reshape(-1).tolist(),
        "b3": float(b3),
        "mu": np.ascontiguousarray(mu, dtype=np.float32).reshape(-1).tolist(),
        "sd": np.ascontiguousarray(sd, dtype=np.float32).reshape(-1).tolist(),
        "ymu": float(ymu),
        "ysd": float(ysd),
    }
    if metrics is not None:
        payload["metrics"] = metrics

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def generate_synthetic_produce_trajectories(n_runs: int = 20, seed: int = 0) -> list[dict[str, Any]]:
    """Generate synthetic 18-week Produce trajectories for offline testing."""
    rng = random.Random(seed)
    cards = ["アピールの基本", "ポーズの基本", "表情の基本", "魅惑の視線+", "国民的アイドル+", "情熱ターン+", "静かな意志+"]
    drinks = ["センブリソーダ", "初星ブーストエキス", "特製ハツボシエキス", "プロテイン"]
    items = ["はつぼしメダル（橙）", "はつぼしブレス", "思い出のペンライト"]

    snaps: list[dict[str, Any]] = []
    for run_id in range(n_runs):
        vo, da, vi = rng.randint(150, 300), rng.randint(150, 300), rng.randint(100, 220)
        growth = [rng.uniform(10.0, 28.0), rng.uniform(10.0, 28.0), rng.uniform(5.0, 20.0)]
        max_hp = rng.randint(36, 44)
        hp = max_hp
        pts = rng.randint(80, 220)
        deck = rng.choices(cards[:3], k=8)
        cur_drinks: list[str] = []
        cur_items: list[str] = [items[0]]
        custom_slots: dict[int, list[int]] = {}
        rests = 0
        upgrades = 0
        deletes = 0
        mid_score: int | None = None
        mid_rank: int | None = None

        run_snaps: list[dict[str, Any]] = []
        for week in range(1, TOTAL_WEEKS):
            vo += rng.randint(35, 110)
            da += rng.randint(30, 100)
            vi += rng.randint(20, 80)
            hp = max(4, min(max_hp, hp + rng.randint(-8, 6)))
            pts = max(0, pts + rng.randint(-40, 75))
            if rng.random() < 0.65:
                deck.append(rng.choice(cards[3:]))
            if rng.random() < 0.35 and len(cur_drinks) < 3:
                cur_drinks.append(rng.choice(drinks))
            if week == MIDTERM_WEEK:
                mid_score = int(12000 + 8.0 * (vo + da + vi) + rng.gauss(0, 1500))
                mid_rank = 1 if mid_score >= 22000 else 2
                cur_items.append(items[1])
            if week >= 14 and rng.random() < 0.4:
                custom_slots[len(custom_slots)] = [1]

            run_snaps.append(
                {
                    "run_id": run_id,
                    "week": week,
                    "stats": [vo, da, vi],
                    "growth_pct": growth,
                    "stamina": hp,
                    "max_stamina": max_hp,
                    "p_points": pts,
                    "deck": list(deck),
                    "drinks": list(cur_drinks),
                    "items": list(cur_items),
                    "custom_slots": dict(custom_slots),
                    "rests_used": rests,
                    "upgrade_count": upgrades,
                    "delete_count": deletes,
                    "rerolls_left": max(0, 2 - week // 7),
                    "triggers": {
                        "cards_acquired": max(0, len(deck) - 8),
                        "slot1": min(5, max(0, len(deck) - 16)),
                        "school_end": min(3, week // 5),
                        "every3": min(5, max(0, len(deck) - 8) // 3),
                    },
                    "midterm_score": mid_score,
                    "midterm_rank": mid_rank,
                }
            )

        # Synthetic final evaluation correlated with final stats, deck upgrades, and midterm score
        n_plus = sum(1 for c in deck if c.endswith("+"))
        final_eval = float(
            6500.0
            + 2.3 * (vo + da + vi)
            + 180.0 * n_plus
            + 0.05 * (mid_score or 0)
            + rng.gauss(0.0, 450.0)
        )
        for s in run_snaps:
            s["final_evaluation"] = final_eval
            s["passed"] = True
        snaps.extend(run_snaps)
    return snaps


def main(argv: Sequence[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Export Produce trajectories for Colab value-network training.")
    ap.add_argument("--out", type=Path, required=True, help="Output `.npz` path.")
    ap.add_argument("--sim-dump", type=Path, nargs="+", help="JSONL files produced by `produce_sim --dump`.")
    ap.add_argument("--trajectory-jsonl", type=Path, nargs="+", help="Pre-formatted trajectory JSONL files.")
    ap.add_argument("--live-runs-dir", type=Path, help="Directory of completed live run JSON files (`GK_DATA/produce/runs`).")
    ap.add_argument("--synthetic", type=int, default=0, help="If >0, generate N synthetic runs (dry-run).")
    ap.add_argument("--seed", type=int, default=0, help="Random seed for --synthetic.")
    args = ap.parse_args(argv)

    snapshots: list[dict[str, Any]] = []
    sources: list[str] = []
    next_run_id = 0

    if args.synthetic > 0:
        snapshots.extend(generate_synthetic_produce_trajectories(args.synthetic, seed=args.seed))
        sources.append(f"synthetic:{args.synthetic}")
        next_run_id += args.synthetic

    for p in args.sim_dump or ():
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                run = json.loads(line)
                snapshots.extend(snapshots_from_sim_run(run, run_id=next_run_id))
                next_run_id += 1
        sources.append(f"sim_dump:{p.name}")

    for p in args.trajectory_jsonl or ():
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if "run_id" not in obj:
                    obj["run_id"] = next_run_id
                    next_run_id += 1
                snapshots.append(obj)
        sources.append(f"trajectory_jsonl:{p.name}")

    if args.live_runs_dir:
        for p in sorted(args.live_runs_dir.glob("*.json")):
            try:
                run = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            snaps = snapshots_from_live_run(run, run_id=next_run_id)
            if snaps:
                snapshots.extend(snaps)
                next_run_id += 1
        sources.append(f"live_runs:{args.live_runs_dir}")

    if not snapshots:
        raise SystemExit("No trajectories extracted. Supply --sim-dump, --trajectory-jsonl, --live-runs-dir, or --synthetic.")

    arrays = pack_produce_trajectories(snapshots, meta={"sources": sources})
    out_path = write_produce_dataset(args.out, arrays)
    print(
        f"wrote {out_path} ({arrays['X'].shape[0]} snapshots across {len(set(arrays['run_ids'].tolist()))} runs, "
        f"dense={arrays['X'].shape[1]}, cards={len(arrays['card_names'])}, "
        f"drinks={len(arrays['drink_names'])}, items={len(arrays['item_names'])})",
        flush=True,
    )


if __name__ == "__main__":
    main()
