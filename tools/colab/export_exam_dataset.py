#!/usr/bin/env python3
"""Export search-labeled Legend battle decision datasets for Colab GPU training (`q_v3`).

Produces a compact `.npz` dataset aligned with `crates/gk-exam/src/distill.rs`
(`N_DENSE = 82`, `LEARNED_TBUFFS` = 13 turn buffs, 3 card zones: deck / hand / discard+held)
and `server/gk/exam/learned.py`.

Usage examples:
  # Generate fresh search-labeled decisions from saved stages:
  python tools/colab/export_exam_dataset.py \\
      --out /tmp/exam_q_v3_data.npz --games 2000 --worlds 16 --sample 0.25

  # Convert an existing `tools/exam/distill.py --save-data` JSON dump:
  python tools/colab/export_exam_dataset.py \\
      --from-distill-json /tmp/raw_dec.json --out /tmp/exam_q_v3_data.npz

  # Generate a tiny synthetic dataset for smoke-testing the Colab notebook:
  python tools/colab/export_exam_dataset.py \\
      --synthetic 64 --out /tmp/exam_q_v3_synth.npz
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Sequence

import numpy as np

# Exact schema constants mirrored from `crates/gk-exam/src/distill.rs` & `server/gk/exam/learned.py`.
AHEAD = 8
N_DENSE = 82
LEARNED_TBUFFS: tuple[str, ...] = (
    "half_cost",
    "double_cost",
    "no_genki",
    "stance_lock",
    "pride",
    "enthusiasm_extend",
    "no_active",
    "no_mental",
    "no_card",
    "bad",
    "anxiety",
    "whim",
    "slump",
)
RES_FEATURES: tuple[str, ...] = (
    "stamina",
    "max_stamina",
    "genki",
    "impression",
    "focus",
    "motivation",
    "good",
    "perfect",
    "fullpower",
    "enthusiasm",
    "cost_cut",
    "debuff_immune",
    "consumed_genki",
    "consumed_impression",
    "consumed_stamina",
)
PCT_FEATURES: tuple[str, ...] = (
    "score_boost",
    "gain_focus",
    "gain_impression",
    "gain_good",
    "gain_motivation",
    "gain_genki",
    "boost_impression",
    "timid",
    "hand_down",
    "score_down",
)
STANCE_FEATURES: tuple[str, ...] = ("", "strength", "preserve", "fullpower", "lazy")

DISTILL_NPZ_KEYS: tuple[str, ...] = (
    "names",
    "emb",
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
    "qmode",
)

DISTILL_JSON_KEYS: tuple[str, ...] = (
    "names",
    "emb",
    "emb_dim",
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
    "qmode",
)


def _ensure_server_on_path() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    server_dir = str(repo_root / "server")
    exam_tools_dir = str(repo_root / "tools" / "exam")
    if server_dir not in sys.path:
        sys.path.insert(0, server_dir)
    if exam_tools_dir not in sys.path:
        sys.path.insert(0, exam_tools_dir)


def build_vocab(names: Sequence[str]) -> tuple[list[str], dict[str, int]]:
    """Build deterministic card vocab matching `learned.Vocab` (row 0 = '?')."""
    vocab = ["?"] + sorted({n for n in names if n and n != "?"})
    index = {name: i for i, name in enumerate(vocab)}
    return vocab, index


def pack_decisions(
    decisions: Sequence[dict[str, Any]],
    extra_vocab: Sequence[str] = (),
    meta: dict[str, Any] | None = None,
) -> dict[str, np.ndarray]:
    """Pack a list of decision dicts into contiguous NumPy arrays for Colab training.

    Each decision dict has:
      - `stage`: str (stage name)
      - `m_left`: float
      - `actions`: list of dicts, each with:
          - `dense`: sequence of 82 floats
          - `zones`: 3-tuple of lists of card names `(deck, hand, discard_plus_held)`
          - `q`: float (paired rollout Q-value)
          - `adv`: optional float (defaults to `(q - mean_q) / max(1.0, m_left)`)
    """
    all_names: set[str] = set(extra_vocab)
    for dec in decisions:
        for act in dec["actions"]:
            for z in act["zones"]:
                all_names.update(z)
    vocab, vidx = build_vocab(sorted(all_names))

    stage_names = sorted({str(dec.get("stage", "unknown")) for dec in decisions})
    stage_to_id = {s: i for i, s in enumerate(stage_names)}

    x_rows: list[list[float]] = []
    y_rows: list[float] = []
    q_rows: list[float] = []
    ml_rows: list[float] = []
    g_rows: list[int] = []
    best_rows: list[int] = []
    stage_rows: list[int] = []
    z_counts: list[list[int]] = []
    z_flat: list[int] = []

    for g_id, dec in enumerate(decisions):
        acts = dec["actions"]
        if not acts:
            continue
        ml = max(1.0, float(dec.get("m_left", 1.0)))
        qs = [float(a["q"]) for a in acts]
        mean_q = sum(qs) / len(qs)
        best_q = max(qs)
        best_idx = qs.index(best_q)
        sid = stage_to_id[str(dec.get("stage", "unknown"))]

        for j, act in enumerate(acts):
            dense_vec = list(act["dense"])
            if len(dense_vec) != N_DENSE:
                raise ValueError(f"Expected {N_DENSE} dense features, got {len(dense_vec)}")
            zones = act["zones"]
            if len(zones) != 3:
                raise ValueError(f"Expected 3 card zones (deck, hand, discard+held), got {len(zones)}")
            adv = float(act["adv"]) if "adv" in act and act["adv"] is not None else (qs[j] - mean_q) / ml

            x_rows.append(dense_vec)
            y_rows.append(adv)
            q_rows.append(qs[j])
            ml_rows.append(ml)
            g_rows.append(g_id)
            best_rows.append(1 if j == best_idx else 0)
            stage_rows.append(sid)

            c3 = []
            for z in zones:
                ids = [vidx.get(name, 0) for name in z]
                c3.append(len(ids))
                z_flat.extend(ids)
            z_counts.append(c3)

    if not x_rows:
        raise ValueError("Cannot pack empty decision dataset")

    full_meta = {
        "schema_version": 1,
        "n_dense": N_DENSE,
        "n_tbuffs": len(LEARNED_TBUFFS),
        "ahead": AHEAD,
        "n_decisions": len(decisions),
        "n_actions": len(x_rows),
        "vocab_size": len(vocab),
        **(meta or {}),
    }
    return {
        "names": np.array(vocab),
        "X": np.asarray(x_rows, dtype=np.float32),
        "zone_counts": np.asarray(z_counts, dtype=np.int32),
        "zone_ids": np.asarray(z_flat, dtype=np.int32),
        "Y": np.asarray(y_rows, dtype=np.float32),
        "Q_raw": np.asarray(q_rows, dtype=np.float32),
        "m_left": np.asarray(ml_rows, dtype=np.float32),
        "groups": np.asarray(g_rows, dtype=np.int64),
        "is_best": np.asarray(best_rows, dtype=np.int8),
        "stage_ids": np.asarray(stage_rows, dtype=np.int32),
        "stage_names": np.array(stage_names),
        "meta_json": np.array(json.dumps(full_meta, ensure_ascii=False)),
    }


def write_exam_dataset(path: Path, arrays: dict[str, np.ndarray]) -> Path:
    """Write the training dataset `.npz` (compressed for fast upload to Colab)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **arrays)
    return path


def write_distill_model_npz(
    path: Path,
    *,
    names: Sequence[str],
    emb: np.ndarray,
    w1: np.ndarray,
    b1: np.ndarray,
    w2: np.ndarray,
    b2: np.ndarray,
    w3: np.ndarray,
    b3: float | np.ndarray,
    mu: np.ndarray,
    sd: np.ndarray,
    ymu: float | np.ndarray = 0.0,
    ysd: float | np.ndarray = 1.0,
    qmode: bool = True,
) -> Path:
    """Write an UNCOMPRESSED `.npz` compatible with `crates/gk-exam/src/distill.rs`.

    `distill.rs::from_npz_bytes` uses `parse_zip_stored`, so `np.savez` (never
    `np.savez_compressed`) MUST be used.
    """
    names_arr = np.asarray(list(names))
    nv = len(names_arr)
    emb_f32 = np.ascontiguousarray(emb, dtype=np.float32)
    if emb_f32.ndim != 2 or emb_f32.shape[0] != nv:
        raise ValueError(f"emb shape must be ({nv}, d), got {emb_f32.shape}")
    emb_dim = emb_f32.shape[1]

    mu_f32 = np.ascontiguousarray(mu, dtype=np.float32).reshape(-1)
    sd_f32 = np.ascontiguousarray(sd, dtype=np.float32).reshape(-1)
    if mu_f32.shape != (N_DENSE,) or sd_f32.shape != (N_DENSE,):
        raise ValueError(f"mu/sd must have shape ({N_DENSE},), got {mu_f32.shape}/{sd_f32.shape}")

    nin = N_DENSE + 3 * emb_dim
    w1_f32 = np.ascontiguousarray(w1, dtype=np.float32)
    b1_f32 = np.ascontiguousarray(b1, dtype=np.float32).reshape(-1)
    h1 = b1_f32.shape[0]
    if w1_f32.shape != (nin, h1):
        raise ValueError(f"w1 shape must be ({nin}, {h1}), got {w1_f32.shape}")

    w2_f32 = np.ascontiguousarray(w2, dtype=np.float32)
    b2_f32 = np.ascontiguousarray(b2, dtype=np.float32).reshape(-1)
    h2 = b2_f32.shape[0]
    if w2_f32.shape != (h1, h2):
        raise ValueError(f"w2 shape must be ({h1}, {h2}), got {w2_f32.shape}")

    w3_f32 = np.ascontiguousarray(w3, dtype=np.float32).reshape(h2, 1)
    b3_f32 = np.asarray([float(np.asarray(b3).reshape(-1)[0])], dtype=np.float32)
    ymu_f32 = np.asarray([float(np.asarray(ymu).reshape(-1)[0])], dtype=np.float32)
    ysd_f32 = np.asarray([float(np.asarray(ysd).reshape(-1)[0])], dtype=np.float32)

    payload: dict[str, np.ndarray] = {
        "names": names_arr,
        "emb": emb_f32,
        "w1": w1_f32,
        "b1": b1_f32,
        "w2": w2_f32,
        "b2": b2_f32,
        "w3": w3_f32,
        "b3": b3_f32,
        "mu": mu_f32,
        "sd": sd_f32,
        "ymu": ymu_f32,
        "ysd": ysd_f32,
    }
    if qmode:
        payload["qmode"] = np.array([1], dtype=np.int8)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **payload)

    # Verify ZIP_STORED so Rust `distill.rs` will never reject it.
    with zipfile.ZipFile(path, "r") as zf:
        for info in zf.infolist():
            if info.compress_type != zipfile.ZIP_STORED:
                raise RuntimeError(f"Archive entry {info.filename} is compressed; distill.rs requires ZIP_STORED")
    return path


def write_distill_model_json(
    path: Path,
    *,
    names: Sequence[str],
    emb: np.ndarray,
    w1: np.ndarray,
    b1: np.ndarray,
    w2: np.ndarray,
    b2: np.ndarray,
    w3: np.ndarray,
    b3: float | np.ndarray,
    mu: np.ndarray,
    sd: np.ndarray,
    ymu: float | np.ndarray = 0.0,
    ysd: float | np.ndarray = 1.0,
    qmode: bool = True,
) -> Path:
    """Write JSON matching `crates/gk-exam/src/distill.rs::DistillWeightsJson`."""
    emb_f32 = np.ascontiguousarray(emb, dtype=np.float32)
    payload = {
        "names": list(names),
        "emb": emb_f32.reshape(-1).tolist(),
        "emb_dim": int(emb_f32.shape[1]),
        "w1": np.ascontiguousarray(w1, dtype=np.float32).reshape(-1).tolist(),
        "b1": np.ascontiguousarray(b1, dtype=np.float32).reshape(-1).tolist(),
        "w2": np.ascontiguousarray(w2, dtype=np.float32).reshape(-1).tolist(),
        "b2": np.ascontiguousarray(b2, dtype=np.float32).reshape(-1).tolist(),
        "w3": np.ascontiguousarray(w3, dtype=np.float32).reshape(-1).tolist(),
        "b3": float(np.asarray(b3).reshape(-1)[0]),
        "mu": np.ascontiguousarray(mu, dtype=np.float32).reshape(-1).tolist(),
        "sd": np.ascontiguousarray(sd, dtype=np.float32).reshape(-1).tolist(),
        "ymu": float(np.asarray(ymu).reshape(-1)[0]),
        "ysd": float(np.asarray(ysd).reshape(-1)[0]),
        "qmode": bool(qmode),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def generate_synthetic_decisions(n_decisions: int = 32, seed: int = 0) -> list[dict[str, Any]]:
    """Generate synthetic 82-dim decisions for offline dry-runs and unit tests."""
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)
    sample_cards = [
        "アピールの基本",
        "ポーズの基本",
        "表情の基本",
        "魅惑の視線+",
        "国民的アイドル+",
        "静かな意志+",
        "情熱ターン+",
        "至高のエンタメ+",
    ]
    decisions: list[dict[str, Any]] = []
    for d in range(n_decisions):
        n_acts = rng.randint(2, 5)
        ml = rng.uniform(4.0, 24.0)
        base_q = rng.uniform(5000.0, 45000.0)
        acts = []
        for _ in range(n_acts):
            vec = np_rng.normal(0.0, 1.0, size=(N_DENSE,)).astype(np.float32)
            # Keep turn-fraction and stance one-hot plausible
            vec[0] = rng.uniform(0.0, 1.0)
            vec[77:82] = 0.0
            vec[77 + rng.randrange(4)] = 1.0
            zones = (
                rng.choices(sample_cards, k=rng.randint(2, 8)),
                rng.choices(sample_cards, k=rng.randint(1, 4)),
                rng.choices(sample_cards, k=rng.randint(0, 6)),
            )
            # Synthetic signal correlated with dense[0], dense[30] (focus), dense[32] (good)
            q = base_q + ml * (120.0 * float(vec[30]) + 80.0 * float(vec[32]) + rng.gauss(0.0, 15.0))
            acts.append({"dense": vec.tolist(), "zones": zones, "q": q})
        decisions.append({"stage": f"synth-stage-{d % 3}", "m_left": ml, "actions": acts})
    return decisions


def load_distill_json(paths: Sequence[Path]) -> list[dict[str, Any]]:
    """Convert `tools/exam/distill.py --save-data` JSON dumps into packed decision dicts."""
    decisions: list[dict[str, Any]] = []
    for p in paths:
        raw = json.loads(Path(p).read_text(encoding="utf-8"))
        for dec in raw:
            acts = []
            for row in dec:
                dense_vec, zones, adv = row[0], row[1], float(row[2])
                acts.append({"dense": dense_vec, "zones": zones, "q": adv, "adv": adv})
            decisions.append({"stage": Path(p).stem, "m_left": 1.0, "actions": acts})
    return decisions


_ROLL_CACHE: dict[str, Any] = {}


def _gen_game(job: tuple[str, dict[str, Any], int, int, float, float, str | None]) -> list[dict[str, Any]]:
    _ensure_server_on_path()
    from gk.exam import learned, search, sim
    from gk.exam.stage import build
    from learn_value import perturb

    stage_name, cfg, seed, worlds, sample, pert, rollout = job
    r = random.Random(f"pert:{seed}")
    if r.random() < pert:
        cfg = perturb(cfg, r)
    s, rng = build(cfg, seed)
    w = search.weights_for(s)
    m = None
    if rollout:
        m = _ROLL_CACHE.get(rollout) or _ROLL_CACHE.setdefault(rollout, learned.Model.load(rollout))

    pick = random.Random(f"sample:{seed}")
    out: list[dict[str, Any]] = []
    k = 0
    while not s.done:
        if s.turn_over:
            sim.end_turn(s, rng)
            continue
        acts = sim.legal_actions(s)
        if len(acts) > 1 and pick.random() < sample:
            tot = [0.0] * len(acts)
            dec_seed = seed * 1000 + k
            k += 1
            for wi in range(worlds):
                ws = hash((dec_seed, wi)) & ((1 << 63) - 1)
                for j, a in enumerate(acts):
                    rr = random.Random(ws)
                    c = s.copy()
                    rr.shuffle(c.deck)
                    sim.apply(c, a, rr)
                    tot[j] += learned.playout(c, rr, m) if m else search.playout(c, rr, w)
            qs = [x / worlds for x in tot]
            ml = float(learned.m_left(s))
            mq = sum(qs) / len(qs)
            act_rows = []
            for a, qa in zip(acts, qs):
                c = s.copy()
                sim.apply(c, a, random.Random(0))
                zones = [
                    [c.cards[i].name for i in c.deck],
                    [c.cards[i].name for i in c.hand],
                    [c.cards[i].name for i in c.discard + c.held],
                ]
                act_rows.append(
                    {
                        "dense": learned.dense(c),
                        "zones": zones,
                        "q": qa,
                        "adv": (qa - mq) / ml,
                    }
                )
            out.append({"stage": stage_name, "m_left": ml, "actions": act_rows})
            best_a = acts[max(range(len(acts)), key=qs.__getitem__)]
            sim.apply(s, best_a, rng)
        elif len(acts) == 1:
            sim.apply(s, acts[0], rng)
        else:
            best, bv = None, -math.inf
            for a in acts:
                c = s.copy()
                sim.apply(c, a, rng)
                v = search.value(c, w)
                if v > bv:
                    best, bv = c, v
            s = best
    return out


def main(argv: Sequence[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Export search-labeled exam battle dataset for Colab q_v3 training.")
    ap.add_argument("--out", type=Path, required=True, help="Output `.npz` path.")
    ap.add_argument("--games", type=int, default=1500, help="Number of games to simulate (ignored with --synthetic/--from-distill-json).")
    ap.add_argument("--seed0", type=int, default=300000, help="Starting game seed.")
    ap.add_argument("--worlds", type=int, default=16, help="Paired rollout worlds per sampled decision.")
    ap.add_argument("--sample", type=float, default=0.2, help="Decision sampling probability.")
    ap.add_argument("--stages", default="*", help="Glob over stage JSON stems in GK_DATA/road/stages/.")
    ap.add_argument("--perturb", type=float, default=0.5, help="Deck perturbation probability.")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2), help="Worker processes.")
    ap.add_argument("--data", type=Path, help="Override GK_DATA directory.")
    ap.add_argument("--rollout", help="Optional existing `.npz` model path for expert-iteration rollouts.")
    ap.add_argument("--from-distill-json", type=Path, nargs="+", help="Convert existing distill.py --save-data JSON files.")
    ap.add_argument("--synthetic", type=int, default=0, help="If >0, generate N synthetic decisions (dry-run).")
    args = ap.parse_args(argv)

    extra_vocab: list[str] = []
    meta: dict[str, Any] = {}

    if args.synthetic > 0:
        decisions = generate_synthetic_decisions(args.synthetic, seed=args.seed0)
        meta = {"source": "synthetic", "seed0": args.seed0}
    elif args.from_distill_json:
        decisions = load_distill_json(args.from_distill_json)
        meta = {"source": "distill_json", "inputs": [str(p) for p in args.from_distill_json]}
    else:
        _ensure_server_on_path()
        from gk.config import CONFIG
        from gk.exam.stage import catalogue
        from learn_value import load_stages

        data_dir = args.data or CONFIG.data
        stages = load_stages(data_dir, args.stages)
        if not stages:
            raise SystemExit(f"No stages matched `{args.stages}` under {data_dir / 'road' / 'stages'}")
        keys = sorted(stages)
        lib, _ = catalogue()
        extra_vocab = sorted(lib)

        jobs = [
            (keys[i % len(keys)], stages[keys[i % len(keys)]], args.seed0 + i, args.worlds, args.sample, args.perturb, args.rollout)
            for i in range(args.games)
        ]
        t0 = time.time()
        decisions = []
        if args.jobs <= 1:
            for k, job in enumerate(jobs, 1):
                decisions.extend(_gen_game(job))
                if k % max(1, args.games // 10) == 0:
                    print(f"{k}/{args.games} games, {len(decisions)} decisions ({time.time() - t0:.1f}s)", flush=True)
        else:
            with ProcessPoolExecutor(args.jobs, mp_context=mp.get_context("fork")) as pool:
                for k, d in enumerate(pool.map(_gen_game, jobs, chunksize=2), 1):
                    decisions.extend(d)
                    if k % max(1, args.games // 10) == 0:
                        print(f"{k}/{args.games} games, {len(decisions)} decisions ({time.time() - t0:.1f}s)", flush=True)
        meta = {
            "source": "search_rollouts",
            "games": args.games,
            "seed0": args.seed0,
            "worlds": args.worlds,
            "sample": args.sample,
            "perturb": args.perturb,
            "stages": args.stages,
            "rollout": args.rollout,
        }

    arrays = pack_decisions(decisions, extra_vocab=extra_vocab, meta=meta)
    out_path = write_exam_dataset(args.out, arrays)
    print(
        f"wrote {out_path} ({arrays['X'].shape[0]} actions across {len(decisions)} decisions, "
        f"vocab={len(arrays['names'])}, dense={arrays['X'].shape[1]})",
        flush=True,
    )


if __name__ == "__main__":
    main()
