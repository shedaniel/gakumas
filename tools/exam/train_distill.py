#!/usr/bin/env python3
"""Rust-accelerated multi-plan paired-Q distillation for `crates/gk-exam/src/distill.rs`.

Generates expert trajectories and CRN-adjusted paired Q targets using the Rust `gk_py`
battle search core across all three plans (アノマリー, センス, ロジック — both やる気 and
好印象) and the full 1,045-card master vocabulary, then trains a compact MLP exported as
an uncompressed `.npz` archive directly loadable by `gk_py.PyDistillModel.load`.

Example (Round 1 from Rust heuristic race -> q_v2_r1.npz):
    GK_DATA=/home/shedaniel/.t3/projects/gakumas/data \
    server/.venv/bin/python tools/exam/train_distill.py \
        --out ~/.cache/gk-research/q_v2_r1.npz \
        --save-data ~/.cache/gk-research/d_v2_r1.npz \
        --games 900 --max-rollouts 256 --jobs 6 --epochs 35

Example (Round 2 expert iteration pooling R1 + R2 -> q_v2.npz):
    GK_DATA=/home/shedaniel/.t3/projects/gakumas/data \
    server/.venv/bin/python tools/exam/train_distill.py \
        --out ~/.cache/gk-research/q_v2.npz \
        --rollout ~/.cache/gk-research/q_v2_r1.npz \
        --save-data ~/.cache/gk-research/d_v2_r2.npz \
        --pool-data ~/.cache/gk-research/d_v2_r1.npz \
        --games 600 --max-rollouts 256 --jobs 6 --epochs 40
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.exam import _rust, gbench, learned, sim, stage  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402

PLAN_TO_ID = {"アノマリー": 0, "センス": 1, "ロジック": 2}
ID_TO_PLAN = {v: k for k, v in PLAN_TO_ID.items()}

DEFAULT_EXCLUDE = ("藤田ことね-24", "葛城リーリヤ-24", "氷渡香名江-24")


def _detect_plan(cfg: dict, lib: dict) -> str:
    plans = [lib[n].plan for n in cfg.get("deck", []) if n in lib and lib[n].plan not in ("", "フリー")]
    return max(set(plans), key=plans.count) if plans else "フリー"


def _detect_subplan(plan: str, cfg: dict, lib: dict, mechanic: str = "") -> str:
    if mechanic:
        return f"{plan}/{mechanic}"
    deck = cfg.get("deck", [])
    if plan == "ロジック":
        # Distinguish 好印象 (review) vs やる気 (aggressive) from card effects
        imp = 0
        mot = 0
        for n in deck:
            c = lib.get(n)
            if not c:
                continue
            txt = repr(c.effects)
            if "impression" in txt:
                imp += 1
            if "motivation" in txt or "genki" in txt:
                mot += 1
        return "ロジック/review" if imp >= mot else "ロジック/aggressive"
    if plan == "センス":
        foc = sum(1 for n in deck if n in lib and "focus" in repr(lib[n].effects))
        gd = sum(1 for n in deck if n in lib and "'good'" in repr(lib[n].effects))
        return "センス/parameter_buff" if foc >= gd else "センス/lesson_buff"
    if plan == "アノマリー":
        fp = sum(1 for n in deck if n in lib and "fullpower" in repr(lib[n].effects))
        st = sum(1 for n in deck if n in lib and "strength" in repr(lib[n].effects))
        return "アノマリー/full_power" if fp >= st else "アノマリー/stance"
    return plan


def build_card_pools(lib: dict) -> dict[str, list[str]]:
    """Plan-matched + フリー master card pools for deck perturbation (full 1,045-card vocab)."""
    pools: dict[str, list[str]] = {}
    for plan in ("アノマリー", "センス", "ロジック", "フリー"):
        pools[plan] = sorted(
            n for n, c in lib.items()
            if c.plan in (plan, "フリー") and c.card_type != "trouble" and not c.unknown
        )
    return pools


def perturb_cfg(cfg: dict, plan: str, pools: dict[str, list[str]], rng: random.Random) -> dict:
    """Perturb a stage deck across the full master vocab (5..28 cards) so every card learns embeddings."""
    deck = list(cfg["deck"])
    pool = pools.get(plan) or pools["フリー"]
    n_drop = rng.randint(0, min(3, max(0, len(deck) - 5)))
    for _ in range(n_drop):
        deck.pop(rng.randrange(len(deck)))
    n_add = rng.randint(1, min(6, max(1, 28 - len(deck))))
    deck.extend(rng.choice(pool) for _ in range(n_add))
    return {**cfg, "deck": deck}


def load_stage_buckets(
    data_dir: Path,
    sources: set[str],
    exclude_road: set[str],
    lib: dict,
) -> dict[str, list[dict]]:
    """Load training stage configs grouped by sub-plan, strictly excluding eval slot-0 and held-out road stages.

    Each item is `{source, key, plan, subplan, cfg, slot}` (for idolroad, `slots` holds non-zero slots 1..31).
    """
    buckets: dict[str, list[dict]] = collections.defaultdict(list)

    if "idolroad" in sources:
        d = gbench.load("idolroad")
        if d:
            for p in d["problems"]:
                c0 = gbench.convert(p, 0, d)
                if c0["status"] != "ok" or c0["config"] is None:
                    continue
                bk = gbench.best_known(d, p["id"])
                # Strictly exclude slot 0 (evaluation slot!)
                train_slots = sorted(s for s in bk.keys() if s != 0)
                if not train_slots:
                    continue
                plan = c0["plan"]
                sub = _detect_subplan(plan, c0["config"], lib, c0.get("mechanic") or "")
                buckets[sub].append({
                    "source": "idolroad",
                    "key": p["id"],
                    "plan": plan,
                    "subplan": sub,
                    "problem": p,
                    "dataset": d,
                    "slots": train_slots,
                })

    if "hif" in sources:
        d = gbench.load("hif")
        if d:
            for p in d["problems"]:
                c = gbench.convert(p, 0, d)
                if c["config"] is None:
                    continue
                plan = c["plan"]
                if plan not in PLAN_TO_ID:
                    continue
                sub = _detect_subplan(plan, c["config"], lib, c.get("mechanic") or "")
                buckets[sub].append({
                    "source": "hif",
                    "key": p["id"],
                    "plan": plan,
                    "subplan": sub,
                    "cfg": ensure_compiled(c["config"]),
                })

    if "road" in sources:
        stages_dir = data_dir / "road" / "stages"
        if stages_dir.is_dir():
            for sp in sorted(stages_dir.glob("*.json")):
                if sp.stem in exclude_road:
                    continue
                cfg = ensure_compiled(json.loads(sp.read_text()))
                plan = _detect_plan(cfg, lib)
                if plan not in PLAN_TO_ID:
                    continue
                sub = _detect_subplan(plan, cfg, lib)
                buckets[sub].append({
                    "source": "road",
                    "key": sp.stem,
                    "plan": plan,
                    "subplan": sub,
                    "cfg": cfg,
                })

    return dict(buckets)


def sample_game_specs(
    buckets: dict[str, list[dict]],
    n_games: int,
    seed0: int,
    idolroad_share: float = 0.55,
) -> list[tuple[dict, int]]:
    """Build a balanced list of `(stage_item, game_seed)` across all 3 plans and 6 sub-plans."""
    rng = random.Random(f"schedule:{seed0}:{n_games}")
    by_plan: dict[str, list[str]] = collections.defaultdict(list)
    for sub in sorted(buckets):
        pl = sub.split("/", 1)[0]
        if pl in PLAN_TO_ID:
            by_plan[pl].append(sub)

    plans = sorted(by_plan.keys())
    specs: list[tuple[dict, int]] = []
    for i in range(n_games):
        pl = plans[i % len(plans)]
        subs = by_plan[pl]
        sub = subs[(i // len(plans)) % len(subs)]
        items = buckets[sub]
        # Prefer balancing idolroad vs hif/road when both exist in this sub-plan
        ir_items = [x for x in items if x["source"] == "idolroad"]
        other_items = [x for x in items if x["source"] != "idolroad"]
        if ir_items and other_items:
            pool = ir_items if rng.random() < idolroad_share else other_items
        else:
            pool = items
        item = rng.choice(pool)
        specs.append((item, seed0 + i))
    return specs


def resolve_cfg(item: dict, seed: int) -> dict:
    if item["source"] == "idolroad":
        r = random.Random(f"slot:{seed}")
        slot = r.choice(item["slots"])
        c = gbench.convert(item["problem"], slot, item["dataset"])
        return ensure_compiled(c["config"])
    return item["cfg"]


def crn_adjusted_q(acts: list[int], res: dict) -> list[float]:
    """Compute unbiased CRN-adjusted action Q-values relative to the winning action.

    Because `race` eliminates weak actions early (after >= `elim0` worlds) while keeping
    close contenders running longer, raw per-action means suffer world-luck mismatch across
    unequal rollout counts. Using the paired per-world `samples` from `workers=1`, we align
    every action against `best` over their shared prefix of common worlds:
        Q_adj[a] = mean(samples[best]) + mean(samples[a][:m] - samples[best][:m]).
    """
    best = int(res["best"])
    stats = res["stats"]
    samples = res.get("samples") or {}
    sb = samples.get(best) or []
    best_mean = (sum(sb) / len(sb)) if sb else (float(stats[best][0]) if best in stats else 0.0)

    out: list[float] = []
    for a in acts:
        if a == best:
            out.append(best_mean)
            continue
        sa = samples.get(a) or []
        m = min(len(sa), len(sb))
        if m >= 2:
            diff = sum(sa[k] - sb[k] for k in range(m)) / m
            out.append(best_mean + diff)
        elif a in stats:
            out.append(float(stats[a][0]))
        else:
            out.append(best_mean)
    return out


def generate_game(
    item: dict,
    seed: int,
    pools: dict[str, list[str]],
    perturb_prob: float,
    sample_prob: float,
    max_rollouts: int,
    elim0: int,
    z: float,
    rollout_model,
    mix_heuristic_prob: float,
    explore_eps: float,
) -> list[dict]:
    """Play one full game using Rust `race`, returning sampled decision groups."""
    plan = item["plan"]
    plan_id = PLAN_TO_ID[plan]
    cfg = resolve_cfg(item, seed)

    prng = random.Random(f"pert:{seed}")
    if perturb_prob > 0.0 and prng.random() < perturb_prob:
        cfg = perturb_cfg(cfg, plan, pools, prng)

    s, rng = stage.build(cfg, seed)
    hide = random.Random(f"hide:{seed}")
    pick = random.Random(f"pick:{seed}")
    use_model = rollout_model
    if rollout_model is not None and mix_heuristic_prob > 0.0 and pick.random() < mix_heuristic_prob:
        use_model = None

    groups: list[dict] = []
    step_k = 0
    while not s.done:
        if s.turn_over:
            sim.end_turn(s, rng)
            continue
        acts = sim.legal_actions(s)
        if not acts:
            break
        if len(acts) == 1:
            sim.apply(s, acts[0], rng)
            continue

        do_sample = sample_prob >= 1.0 or (pick.random() < sample_prob)
        if do_sample:
            view = s.copy()
            hide.shuffle(view.deck)
            ex = _rust.state_to_exam(view, seed=seed * 1009 + step_k)
            # Ensure enough rollouts so every legal action gets >= elim0 paired worlds
            n_roll = max(max_rollouts, elim0 * len(acts) + 64)
            res = ex.evaluate(
                budget=30.0,
                max_rollouts=n_roll,
                workers=1,
                seed=seed * 1009 + step_k,
                z=z,
                elim0=elim0,
                model=use_model,
                collect_traces=False,
            )
            qs = crn_adjusted_q(acts, res)
            ml = learned.m_left(view)
            q_max = max(qs)
            scale = max(abs(q_max), 100.0)

            rows_x = []
            rows_z = []
            # Use the hidden-deck `view` (not true `s`) to extract post-action states,
            # matching what the policy sees at rollout time (no draw-pile leakage).
            for a in acts:
                c = view.copy()
                sim.apply(c, a, random.Random(seed * 1009 + step_k))
                rows_x.append(learned.dense(c))
                rows_z.append([
                    [c.cards[i].name for i in c.deck],
                    [c.cards[i].name for i in c.hand],
                    [c.cards[i].name for i in (c.discard + c.held)],
                ])

            groups.append({
                "x": rows_x,
                "z": rows_z,
                "q": qs,
                "scale": scale,
                "m_left": ml,
                "plan_id": plan_id,
            })

            # Follow the expert's best action (occasionally exploring a top-2 action for state coverage)
            best = int(res["best"])
            if explore_eps > 0.0 and len(acts) > 1 and pick.random() < explore_eps:
                order = sorted(range(len(acts)), key=qs.__getitem__, reverse=True)
                chosen = acts[order[1]]
                forced = res["choices"].get(chosen, ())
            else:
                chosen = best
                forced = res["choices"].get(best, ())
            s.forced = forced
            sim.apply(s, chosen, rng)
            s.forced = ()
        else:
            # Fast step using Rust rollout policy (heuristic greedy or distilled model)
            if use_model is not None:
                best_a = acts[0]
                best_v = -math.inf
                for a in acts:
                    c = s.copy()
                    sim.apply(c, a, random.Random(seed * 1009 + step_k))
                    v = _rust.state_to_exam(c, seed=0).distill_raw(use_model)
                    if v > best_v:
                        best_v = v
                        best_a = a
                sim.apply(s, best_a, rng)
            else:
                ex = _rust.state_to_exam(s, seed=seed * 1009 + step_k)
                a = int(ex.greedy_action(seed=seed * 1009 + step_k))
                sim.apply(s, a, rng)

        step_k += 1

    return groups


def pack_groups(groups: list[dict], vocab: learned.Vocab) -> dict[str, np.ndarray]:
    """Pack decision groups into flat NumPy arrays for fast training and disk caching."""
    x_list = []
    q_list = []
    sc_list = []
    ml_list = []
    g_list = []
    pl_list = []
    cnt_list = []
    flat_list = []

    for gid, g in enumerate(groups):
        k = len(g["q"])
        x_list.extend(g["x"])
        q_list.extend(g["q"])
        sc_list.extend([g["scale"]] * k)
        ml_list.extend([g["m_left"]] * k)
        g_list.extend([gid] * k)
        pl_list.extend([g["plan_id"]] * k)
        for zones in g["z"]:
            ids = [[vocab.idx(n) for n in z] for z in zones]
            cnt_list.append([len(ids[0]), len(ids[1]), len(ids[2])])
            flat_list.extend(ids[0])
            flat_list.extend(ids[1])
            flat_list.extend(ids[2])

    return {
        "X": np.asarray(x_list, dtype=np.float32),
        "Q": np.asarray(q_list, dtype=np.float32),
        "S": np.asarray(sc_list, dtype=np.float32),
        "M": np.asarray(ml_list, dtype=np.float32),
        "G": np.asarray(g_list, dtype=np.int64),
        "plan_id": np.asarray(pl_list, dtype=np.int8),
        "cnt": np.asarray(cnt_list, dtype=np.int64),
        "flat": np.asarray(flat_list, dtype=np.int64),
        "names": np.asarray(vocab.names),
    }


def merge_datasets(parts: list[dict[str, np.ndarray]], vocab: learned.Vocab) -> dict[str, np.ndarray]:
    """Pool multiple packed datasets into one aligned to `vocab` with unique group IDs."""
    xs, qs, ss, ms, gs, pls, cnts, flats = [], [], [], [], [], [], [], []
    g_off = 0
    for d in parts:
        remap = np.array([vocab.idx(str(n)) for n in d["names"]], dtype=np.int64)
        g = d["G"].astype(np.int64)
        _, inv = np.unique(g, return_inverse=True)
        n_groups = int(inv.max()) + 1 if len(inv) else 0
        xs.append(d["X"].astype(np.float32))
        qs.append(d["Q"].astype(np.float32))
        ss.append(d["S"].astype(np.float32))
        ms.append(d["M"].astype(np.float32))
        gs.append(inv + g_off)
        pls.append(d["plan_id"].astype(np.int8))
        cnts.append(d["cnt"].astype(np.int64))
        flats.append(remap[d["flat"].astype(np.int64)])
        g_off += n_groups

    return {
        "X": np.concatenate(xs),
        "Q": np.concatenate(qs),
        "S": np.concatenate(ss),
        "M": np.concatenate(ms),
        "G": np.concatenate(gs),
        "plan_id": np.concatenate(pls),
        "cnt": np.concatenate(cnts),
        "flat": np.concatenate(flats),
        "names": np.asarray(vocab.names),
    }


def train_listnet_mlp(
    model: learned.Model,
    data: dict[str, np.ndarray],
    epochs: int = 35,
    lr0: float = 3e-3,
    lr_min: float = 1e-4,
    batch_groups: int = 128,
    wd: float = 1e-3,
    dropout: float = 0.15,
    tau: float = 0.025,
    mse_weight: float = 0.15,
    clip_norm: float = 5.0,
    val_frac: float = 0.05,
    patience: int = 10,
    seed: int = 0,
) -> dict:
    """Train paired-Q MLP with gap-weighted ListNet KL + aligned group-centered advantage MSE.

    Both losses share the exact same optimum z_a - mean(z) = (Q_a - mean(Q)) / (tau * S):
    - ListNet KL optimizes top-1 argmax accuracy and directly penalizes high-regret inversions.
    - Auxiliary group-centered relative-advantage MSE keeps logit scale calibrated.
    """
    X = data["X"]
    Q = data["Q"]
    S = data["S"]
    G = data["G"]
    plan_id = data["plan_id"]
    cnt = data["cnt"]
    flat = data["flat"]

    n = len(Q)
    p = model.p
    d = p["emb"].shape[1]

    # Build contiguous group spans (every group stays intact in both train and val!)
    breaks = np.concatenate([[0], np.nonzero(np.diff(G))[0] + 1, [n]])
    n_groups = len(breaks) - 1
    spans = [(int(breaks[k]), int(breaks[k + 1])) for k in range(n_groups)]

    # Precompute per-group target probabilities, scaled relative advantages, and impact weights
    P_tgt = np.zeros(n, dtype=np.float32)
    R_tgt = np.zeros(n, dtype=np.float32)
    regret_arr = np.zeros(n, dtype=np.float32)
    grp_weight = np.ones(n_groups, dtype=np.float32)
    grp_plan = np.zeros(n_groups, dtype=np.int8)

    for gi, (lo, hi) in enumerate(spans):
        qg = Q[lo:hi].astype(np.float64)
        sc = float(S[lo])
        qmax = float(qg.max())
        qmin = float(qg.min())
        qmean = float(qg.mean())
        reg = (qmax - qg) / sc
        regret_arr[lo:hi] = reg.astype(np.float32)

        logits_t = -reg / tau
        logits_t -= logits_t.max()
        ex = np.exp(np.clip(logits_t, -40.0, 0.0))
        P_tgt[lo:hi] = (ex / ex.sum()).astype(np.float32)

        # Scaled advantage (exact same logit scale as ListNet KL!)
        adv = np.clip((qg - qmean) / (tau * sc), -15.0, 15.0)
        R_tgt[lo:hi] = adv.astype(np.float32)

        # Upweight high-impact decisions (meaningful gap between best and worst action)
        gap = (qmax - qmin) / sc
        grp_weight[gi] = float(min(3.0, 0.25 + gap / 0.05))
        grp_plan[gi] = int(plan_id[lo])

    # Stratified train/val split by group
    rng = np.random.default_rng(seed)
    tr_g, va_g = [], []
    for pl in sorted(set(grp_plan.tolist())):
        idxs = np.nonzero(grp_plan == pl)[0]
        rng.shuffle(idxs)
        nv = max(1, int(len(idxs) * val_frac))
        va_g.extend(idxs[:nv].tolist())
        tr_g.extend(idxs[nv:].tolist())
    tr_g = np.asarray(tr_g, dtype=np.int64)
    va_g = np.asarray(va_g, dtype=np.int64)

    # Fit dense standardization strictly on training rows
    tr_rows = np.concatenate([np.arange(spans[gi][0], spans[gi][1]) for gi in tr_g])
    p["mu"] = X[tr_rows].mean(0).astype(np.float32)
    p["sd"] = (X[tr_rows].std(0) + 1e-3).astype(np.float32)
    # Output scale: qmode only ranks sibling actions, so ymu=0, ysd=1 keeps logits in natural units
    p["ymu"] = np.array([0.0], dtype=np.float32)
    p["ysd"] = np.array([1.0], dtype=np.float32)

    X_std = ((X - p["mu"]) / p["sd"]).astype(np.float32)
    off = np.concatenate([[0], np.cumsum(cnt.sum(1))])

    keys = ["emb", "w1", "b1", "w2", "b2", "w3", "b3"]
    decay_keys = {"emb", "w1", "w2", "w3"}
    mom = {k: np.zeros_like(p[k]) for k in keys}
    vel = {k: np.zeros_like(p[k]) for k in keys}
    step_t = 0

    def pooled(rows: np.ndarray):
        ii = np.concatenate([flat[off[j]:off[j + 1]] for j in rows]) if len(rows) else np.empty(0, np.int64)
        c = cnt[rows].reshape(-1)
        seg = np.nonzero(c)[0]
        out = np.zeros((len(rows) * 3, d), dtype=np.float32)
        if len(ii):
            starts = np.concatenate([[0], np.cumsum(c[seg])[:-1]])
            out[seg] = np.add.reduceat(p["emb"][ii], starts)
        return out.reshape(len(rows), 3 * d), (ii, np.repeat(np.arange(len(rows) * 3), c))

    def forward_batch(rows: np.ndarray, train: bool = False):
        xd = X_std[rows]
        e, flat_info = pooled(rows)
        h0 = np.concatenate([xd, e], axis=1)
        a1 = h0 @ p["w1"] + p["b1"]
        r1 = np.maximum(a1, 0.0)
        m1 = None
        if train and dropout > 0.0:
            keep = 1.0 - dropout
            m1 = (rng.random(r1.shape) < keep).astype(np.float32) / keep
            r1 = r1 * m1
        a2 = r1 @ p["w2"] + p["b2"]
        r2 = np.maximum(a2, 0.0)
        m2 = None
        if train and dropout > 0.0:
            keep = 1.0 - dropout
            m2 = (rng.random(r2.shape) < keep).astype(np.float32) / keep
            r2 = r2 * m2
        z = (r2 @ p["w3"] + p["b3"])[:, 0]
        return z, (h0, a1, r1, m1, a2, r2, m2, flat_info)

    def eval_groups(g_indices: np.ndarray) -> dict:
        kl_sum = 0.0
        top1_sum = 0.0
        reg_sum = 0.0
        by_pl = {0: [0.0, 0.0, 0], 1: [0.0, 0.0, 0], 2: [0.0, 0.0, 0]}
        for start in range(0, len(g_indices), 512):
            bg = g_indices[start:start + 512]
            lengths = [spans[gi][1] - spans[gi][0] for gi in bg]
            rows = np.concatenate([np.arange(spans[gi][0], spans[gi][1]) for gi in bg])
            z, _ = forward_batch(rows)
            pos = 0
            for gi, k in zip(bg, lengths):
                lo, hi = spans[gi]
                zg = z[pos:pos + k].astype(np.float64)
                pos += k
                pg = P_tgt[lo:hi].astype(np.float64)
                rg = regret_arr[lo:hi].astype(np.float64)

                z_shift = zg - zg.max()
                log_q = z_shift - math.log(float(np.exp(z_shift).sum()))
                # KL(p || q) = sum p * (log p - log q)
                p_safe = np.maximum(pg, 1e-12)
                kl = float(np.sum(pg * (np.log(p_safe) - log_q)))
                pick_i = int(np.argmax(zg))
                best_reg = float(rg[pick_i])
                is_top1 = 1.0 if best_reg <= 1e-6 else 0.0

                kl_sum += kl
                top1_sum += is_top1
                reg_sum += best_reg
                pl = int(grp_plan[gi])
                by_pl[pl][0] += is_top1
                by_pl[pl][1] += best_reg
                by_pl[pl][2] += 1

        ng = max(1, len(g_indices))
        return {
            "kl": kl_sum / ng,
            "top1": top1_sum / ng,
            "regret": reg_sum / ng,
            "by_plan": {
                ID_TO_PLAN[pl]: {
                    "n": cnt_pl,
                    "top1": t1 / max(1, cnt_pl),
                    "regret": rg / max(1, cnt_pl),
                }
                for pl, (t1, rg, cnt_pl) in by_pl.items()
                if cnt_pl > 0
            },
        }

    best_regret = math.inf
    best_params = None
    best_metrics = None
    best_epoch = 0
    no_improve = 0
    t_start = time.time()

    for ep in range(epochs):
        # Cosine LR schedule
        frac = ep / max(1, epochs - 1) if epochs > 1 else 1.0
        lr = lr_min + 0.5 * (lr0 - lr_min) * (1.0 + math.cos(math.pi * frac))

        rng.shuffle(tr_g)
        ep_loss = 0.0
        ep_batches = 0

        for start in range(0, len(tr_g), batch_groups):
            bg = tr_g[start:start + batch_groups]
            lengths = [spans[gi][1] - spans[gi][0] for gi in bg]
            rows = np.concatenate([np.arange(spans[gi][0], spans[gi][1]) for gi in bg])
            z, (h0, a1, r1, m1, a2, r2, m2, (ii, segof)) = forward_batch(rows, train=True)

            gz = np.zeros(len(rows), dtype=np.float32)
            w_tot = float(sum(grp_weight[gi] for gi in bg))
            pos = 0
            bloss = 0.0
            for gi, k in zip(bg, lengths):
                lo, hi = spans[gi]
                wg = float(grp_weight[gi]) / w_tot
                zg = z[pos:pos + k].astype(np.float64)
                pg = P_tgt[lo:hi].astype(np.float64)
                rt = R_tgt[lo:hi].astype(np.float64)

                # Softmax KL gradient wrt z: wg * (q - p)
                z_shift = zg - zg.max()
                ez = np.exp(z_shift)
                qg = ez / ez.sum()
                p_safe = np.maximum(pg, 1e-12)
                kl = float(np.sum(pg * (np.log(p_safe) - (z_shift - math.log(float(ez.sum()))))))
                grad_kl = qg - pg

                # Auxiliary group-centered MSE gradient wrt z
                zc = zg - zg.mean()
                diff = zc - rt
                mse = float(np.mean(diff * diff))
                grad_mse = (2.0 / k) * (diff - diff.mean())

                bloss += wg * (kl + mse_weight * mse)
                gz[pos:pos + k] = (wg * (grad_kl + mse_weight * grad_mse)).astype(np.float32)
                pos += k

            ep_loss += bloss
            ep_batches += 1

            # Backprop through 3-layer ReLU MLP + dropout + zone embeddings
            grads = {
                "w3": r2.T @ gz[:, None],
                "b3": np.array([gz.sum()], dtype=np.float32),
            }
            g2 = (gz[:, None] @ p["w3"].T)
            if m2 is not None:
                g2 = g2 * m2
            g2 = g2 * (a2 > 0)
            grads["w2"] = r1.T @ g2
            grads["b2"] = g2.sum(0)
            g1 = (g2 @ p["w2"].T)
            if m1 is not None:
                g1 = g1 * m1
            g1 = g1 * (a1 > 0)
            grads["w1"] = h0.T @ g1
            grads["b1"] = g1.sum(0)

            gh0 = g1 @ p["w1"].T
            ge = gh0[:, X.shape[1]:].reshape(len(rows) * 3, d)
            gemb = np.zeros_like(p["emb"])
            if len(ii):
                order = np.argsort(ii, kind="stable")
                si = ii[order]
                us = np.concatenate([[0], np.nonzero(np.diff(si))[0] + 1])
                gemb[si[us]] = np.add.reduceat(ge[segof[order]], us)
            grads["emb"] = gemb

            # Global gradient norm clipping
            gnorm = math.sqrt(sum(float(np.sum(grads[k] * grads[k])) for k in keys))
            scale_g = min(1.0, clip_norm / (gnorm + 1e-12))

            step_t += 1
            bc1 = 1.0 - 0.9 ** step_t
            bc2 = 1.0 - 0.999 ** step_t
            for kk in keys:
                gk = grads[kk].astype(np.float32) * scale_g
                mom[kk] = 0.9 * mom[kk] + 0.1 * gk
                vel[kk] = 0.999 * vel[kk] + 0.001 * gk * gk
                mh = mom[kk] / bc1
                vh = vel[kk] / bc2
                if kk in decay_keys and wd > 0.0:
                    p[kk] -= (lr * wd * p[kk]).astype(np.float32)
                p[kk] -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)

        vm = eval_groups(va_g)
        if vm["regret"] < best_regret:
            best_regret = vm["regret"]
            best_params = {k: v.copy() for k, v in p.items()}
            best_metrics = vm
            best_epoch = ep + 1
            no_improve = 0
        else:
            no_improve += 1

        if (ep + 1) % 5 == 0 or ep == 0 or ep == epochs - 1 or no_improve == 0:
            pl_str = " | ".join(
                f"{pl}: top1={m['top1']:.3f} reg={m['regret']*100:.2f}%"
                for pl, m in sorted(vm["by_plan"].items())
            )
            star = " *" if no_improve == 0 else ""
            print(
                f"epoch {ep + 1:2d}/{epochs} ({time.time() - t_start:4.0f}s) lr={lr:.4f} "
                f"loss={ep_loss / max(1, ep_batches):.4f} | "
                f"val kl={vm['kl']:.4f} top1={vm['top1']:.3f} reg={vm['regret']*100:.2f}% | {pl_str}{star}",
                flush=True,
            )
        if patience > 0 and no_improve >= patience:
            print(f"early stopping at epoch {ep + 1} (best epoch {best_epoch})", flush=True)
            break

    assert best_params is not None and best_metrics is not None
    model.p = best_params
    model.p["qmode"] = np.array([1], dtype=np.int8)
    return {
        "train_groups": int(len(tr_g)),
        "val_groups": int(len(va_g)),
        "total_actions": int(n),
        "best_epoch": int(best_epoch),
        "best_val_kl": best_metrics["kl"],
        "best_val_top1": best_metrics["top1"],
        "best_val_regret": best_metrics["regret"],
        "best_val_by_plan": best_metrics["by_plan"],
        "train_s": time.time() - t_start,
    }


def verify_rust_parity(model_path: Path, lib_py: dict) -> dict:
    """Verify the saved `.npz` loads in Rust `PyDistillModel` and matches Python `learned.Model`."""
    py_m = learned.Model.load(model_path)
    rs_m = _rust.distill_model(model_path)
    assert rs_m is not None, f"Rust failed to load {model_path}"
    assert rs_m.is_qmode, "Expected qmode=True"
    assert rs_m.n_dense == 82, f"Expected n_dense=82, got {rs_m.n_dense}"

    d = gbench.load("idolroad")
    assert d is not None
    diffs = []
    seen_plans = set()
    for p in d["problems"]:
        c = gbench.convert(p, 0, d)
        if c["status"] != "ok" or c["plan"] in seen_plans:
            continue
        seen_plans.add(c["plan"])
        cfg = ensure_compiled(c["config"])
        s, rng = stage.build(cfg, seed=0)
        for _ in range(5):
            if s.done:
                break
            ex = _rust.state_to_exam(s, seed=0)
            pv = float(py_m.raw([s])[0])
            rv = float(ex.distill_raw(rs_m))
            diffs.append(abs(pv - rv))
            acts = sim.legal_actions(s)
            sim.step(s, rng.choice(acts), rng)
        if len(seen_plans) == 3:
            break

    max_diff = max(diffs) if diffs else 0.0
    print(
        f"Rust parity check ({model_path.name}): vocab={rs_m.vocab_size}, "
        f"emb={rs_m.emb_dim}, hidden={rs_m.hidden_dims}, qmode={rs_m.is_qmode}, "
        f"max_abs_diff={max_diff:.3e} over {len(diffs)} states",
        flush=True,
    )
    return {
        "vocab_size": rs_m.vocab_size,
        "emb_dim": rs_m.emb_dim,
        "hidden_dims": list(rs_m.hidden_dims),
        "max_abs_diff": max_diff,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Rust-accelerated multi-plan paired-Q distillation")
    ap.add_argument("--out", type=Path, required=True, help="Output uncompressed .npz model path")
    ap.add_argument("--data", type=Path, default=None, help="GK_DATA directory (default: CONFIG.data)")
    ap.add_argument("--sources", default="idolroad,hif,road", help="Comma-separated training stage sources")
    ap.add_argument("--exclude", default=",".join(DEFAULT_EXCLUDE), help="Road stage stems held out from training")
    ap.add_argument("--games", type=int, default=900, help="Number of expert games to generate")
    ap.add_argument("--seed0", type=int, default=10000, help="Starting game seed (strictly != 0)")
    ap.add_argument("--idolroad-share", type=float, default=0.55, help="Share of idolroad non-slot-0 when mixed with hif/road")
    ap.add_argument("--perturb", type=float, default=0.35, help="Probability of master-vocab deck perturbation")
    ap.add_argument("--sample", type=float, default=0.75, help="Fraction of multi-action decisions to evaluate & record")
    ap.add_argument("--max-rollouts", type=int, default=256, help="Rollout cap per sampled decision in Rust race")
    ap.add_argument("--elim0", type=int, default=12, help="Minimum paired CRN rounds before race elimination")
    ap.add_argument("--z", type=float, default=2.5, help="CRN race elimination z-score")
    ap.add_argument("--explore-eps", type=float, default=0.05, help="Probability of taking 2nd-best action for state diversity")
    ap.add_argument("--rollout", type=Path, default=None, help="Previous distilled .npz for expert-iteration rollouts")
    ap.add_argument("--mix-heuristic", type=float, default=0.0, help="Fraction of games using heuristic rollouts when --rollout is set")
    ap.add_argument("--jobs", type=int, default=6, help="Concurrent Rust game threads")
    ap.add_argument("--save-data", type=Path, default=None, help="Save newly generated dataset (.npz)")
    ap.add_argument("--pool-data", type=Path, nargs="*", default=[], help="Additional saved dataset .npz files to pool")
    ap.add_argument("--load-only", type=Path, nargs="*", default=[], help="Skip generation and train only on these dataset .npz files")
    ap.add_argument("--dim", type=int, default=32, help="Card embedding dimension (pre-projected in Rust, 0 runtime cost)")
    ap.add_argument("--h1", type=int, default=128, help="Hidden layer 1 width")
    ap.add_argument("--h2", type=int, default=64, help="Hidden layer 2 width")
    ap.add_argument("--epochs", type=int, default=35, help="Training epochs")
    ap.add_argument("--lr", type=float, default=2.5e-3, help="Initial learning rate")
    ap.add_argument("--wd", type=float, default=1e-3, help="AdamW decoupled weight decay")
    ap.add_argument("--dropout", type=float, default=0.15, help="Hidden-layer dropout probability")
    ap.add_argument("--patience", type=int, default=10, help="Early stopping patience in epochs (0=off)")
    ap.add_argument("--tau", type=float, default=0.025, help="ListNet softmax temperature (fraction of final score)")
    ap.add_argument("--mse-weight", type=float, default=0.15, help="Weight on aligned group-centered MSE term")
    ap.add_argument("--batch-groups", type=int, default=128, help="Decision groups per optimizer step")
    ap.add_argument("--val-frac", type=float, default=0.05, help="Validation group fraction")
    ap.add_argument("--seed", type=int, default=42, help="Training RNG seed")
    a = ap.parse_args()

    from gk.config import CONFIG
    data_dir = a.data or CONFIG.data
    lib, _ = stage.catalogue()
    pools = build_card_pools(lib)

    # Full master vocab (1,045 master cards + 眠気 + any extra names seen in datasets)
    base_names = set(lib.keys()) | {"眠気"}

    parts: list[dict[str, np.ndarray]] = []
    gen_s = 0.0

    if a.load_only:
        for fp in a.load_only:
            z = np.load(fp, allow_pickle=False)
            parts.append({k: z[k] for k in z.files})
            base_names.update(str(x) for x in z["names"])
        print(f"loaded {len(parts)} dataset(s) from --load-only", flush=True)
    else:
        for fp in a.pool_data:
            z = np.load(fp, allow_pickle=False)
            parts.append({k: z[k] for k in z.files})
            base_names.update(str(x) for x in z["names"])

        sources = {s.strip() for s in a.sources.split(",") if s.strip()}
        exclude_road = {s.strip() for s in a.exclude.split(",") if s.strip()}
        buckets = load_stage_buckets(data_dir, sources, exclude_road, lib)
        print("Training stage buckets:", {k: len(v) for k, v in sorted(buckets.items())}, flush=True)
        specs = sample_game_specs(buckets, a.games, a.seed0, idolroad_share=a.idolroad_share)

        rollout_model = _rust.distill_model(a.rollout) if a.rollout else None
        if a.rollout:
            assert rollout_model is not None, f"Failed to load rollout model {a.rollout}"
            print(f"Expert iteration rollouts from {a.rollout} (mix_heuristic={a.mix_heuristic})", flush=True)

        t0 = time.time()
        all_groups: list[dict] = []
        done = 0
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            futs = [
                ex.submit(
                    generate_game,
                    item,
                    gseed,
                    pools,
                    a.perturb,
                    a.sample,
                    a.max_rollouts,
                    a.elim0,
                    a.z,
                    rollout_model,
                    a.mix_heuristic,
                    a.explore_eps,
                )
                for item, gseed in specs
            ]
            step_log = max(1, a.games // 10)
            for fut in as_completed(futs):
                all_groups.extend(fut.result())
                done += 1
                if done % step_log == 0 or done == a.games:
                    dt = time.time() - t0
                    n_act = sum(len(g["q"]) for g in all_groups)
                    print(
                        f"gen {done:4d}/{a.games} games ({dt:5.1f}s) | "
                        f"{len(all_groups):6d} decisions ({len(all_groups)/max(dt,1e-3):5.1f} dec/s), "
                        f"{n_act:7d} actions",
                        flush=True,
                    )
        gen_s = time.time() - t0
        for g in all_groups:
            for zones in g["z"]:
                for zcards in zones:
                    base_names.update(zcards)
        vocab = learned.Vocab(sorted(base_names))
        packed = pack_groups(all_groups, vocab)
        if a.save_data:
            a.save_data.parent.mkdir(parents=True, exist_ok=True)
            np.savez(a.save_data, **packed)
            print(f"saved dataset to {a.save_data} ({len(packed['Q'])} actions)", flush=True)
        parts.append(packed)

    vocab = learned.Vocab(sorted(base_names))
    merged = merge_datasets(parts, vocab)
    plan_counts = collections.Counter(int(x) for x in merged["plan_id"])
    n_dec = int(merged["G"].max()) + 1 if len(merged["G"]) else 0
    print(
        f"Training corpus: {n_dec:,} decisions, {len(merged['Q']):,} actions, vocab={len(vocab.names)} | "
        f"actions by plan: { {ID_TO_PLAN[k]: v for k, v in sorted(plan_counts.items())} }",
        flush=True,
    )

    model = learned.Model.init(vocab, n_dense=82, d=a.dim, h1=a.h1, h2=a.h2, seed=a.seed)
    info = train_listnet_mlp(
        model,
        merged,
        epochs=a.epochs,
        lr0=a.lr,
        wd=a.wd,
        dropout=a.dropout,
        tau=a.tau,
        mse_weight=a.mse_weight,
        batch_groups=a.batch_groups,
        val_frac=a.val_frac,
        patience=a.patience,
        seed=a.seed,
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    model.save(a.out)
    print(f"saved model to {a.out} ({a.out.stat().st_size:,} bytes)", flush=True)

    parity = verify_rust_parity(a.out, lib)
    summary = {
        "out": str(a.out),
        "gen_s": round(gen_s, 1),
        "decisions": n_dec,
        "actions": int(len(merged["Q"])),
        "vocab": len(vocab.names),
        **info,
        "parity": parity,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
