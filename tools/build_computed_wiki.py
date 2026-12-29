#!/usr/bin/env python3
"""Offline CRN Computed Wiki static JSON generator (`docs/public-release.md` PR2).

Invokes the compiled release Rust `produce_sim` binary (zero re-implemented game logic)
with Common Random Numbers (CRN) to generate versioned static JSON datasets for
定期公演『初』 レジェンド:
  - manifest.json  (schema version, masterdata hash/commit, seeds, effort tier, git SHA)
  - supports.json  (per-plan CRN support rankings: ΔEval ± SE, mean/p90/pass_rate, LB0 vs LB4)
  - cards.json     (offer-pool skill cards + 特別指導 custom metadata + sim pick/eval ratings)
  - drinks.json    (P-drink metadata + sim usage/eval ratings)
  - idols.json     (modeled idols, plan/specialty/growth, reference loadouts & best rentals)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
WIKI_SCHEMA = "computed_wiki_v1"
SCENARIO_NAME = "初 レジェンド"

# Default archetype SSR idols per plan (resolved dynamically against master/produce_hajime_legend.json).
DEFAULT_PLAN_ARCHETYPES: dict[str, tuple[str, ...]] = {
    "センス": ("葛城リーリヤ【Agitato】", "花海咲季【Fighting My Way】"),
    "ロジック": ("葛城リーリヤ【白線】", "藤田ことね【世界一可愛い私】"),
    "アノマリー": ("花海咲季【Campus mode!!】", "月村手毬【Luna say maybe】"),
}

PLAN_CODES = {
    "センス": "sense",
    "ロジック": "logic",
    "アノマリー": "anomaly",
    "フリー": "free",
}


def find_produce_sim(explicit: Path | None = None) -> Path:
    """Locate the compiled release `produce_sim` binary."""
    if explicit is not None:
        if not explicit.is_file():
            raise FileNotFoundError(f"--produce-sim not found: {explicit}")
        return explicit
    candidates: list[Path] = []
    cargo_target = os.environ.get("CARGO_TARGET_DIR")
    if cargo_target:
        target_root = Path(cargo_target)
        candidates.extend(
            [
                target_root / "release/produce_sim",
                target_root / "dev-release/produce_sim",
            ]
        )
    candidates.extend(
        [
            REPO_ROOT / "target/release/produce_sim",
            Path("/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim"),
            REPO_ROOT / "target/dev-release/produce_sim",
            Path("/home/shedaniel/.t3/projects/gakumas/target/dev-release/produce_sim"),
        ]
    )
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    which = shutil.which("produce_sim")
    if which:
        return Path(which)
    raise FileNotFoundError(
        "produce_sim binary not found; build with `cargo build --release -p gk-produce --bin produce_sim` "
        "or pass --produce-sim <path>"
    )


def git_commit_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True, stderr=subprocess.DEVNULL
        )
        return out.strip()
    except Exception:
        return "unknown"


def compute_master_sha256(master_dir: Path) -> str:
    h = hashlib.sha256()
    for name in (
        "produce_hajime_legend.json",
        "supports.json",
        "cards.json",
        "customs.json",
        "drinks.json",
        "memories.json",
    ):
        p = master_dir / name
        if p.is_file():
            h.update(name.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
    return h.hexdigest()


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _se(xs: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return math.sqrt(var / n)


def _percentile(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = min(len(s) - 1, lo + 1)
    frac = pos - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    evals = [float(r["eval_score"]) for r in runs]
    passes = [1.0 if r.get("failed_week") is None else 0.0 for r in runs]
    finals = [float(r.get("final_score", 0)) for r in runs]
    return {
        "n": len(runs),
        "mean_eval": round(_mean(evals), 1),
        "se_eval": round(_se(evals), 1),
        "p90_eval": round(_percentile(evals, 0.90), 1),
        "mean_final_score": round(_mean(finals), 1),
        "pass_rate": round(_mean(passes), 4),
    }


def paired_delta_stats(
    cand_runs: list[dict[str, Any]], base_runs: list[dict[str, Any]]
) -> dict[str, Any]:
    """Compute exact seed-paired CRN `ΔEval ± SE` between candidate and baseline runs."""
    base_by_seed = {int(r["seed"]): float(r["eval_score"]) for r in base_runs}
    diffs: list[float] = []
    wins = 0
    losses = 0
    ties = 0
    for r in cand_runs:
        s = int(r["seed"])
        if s not in base_by_seed:
            continue
        d = float(r["eval_score"]) - base_by_seed[s]
        diffs.append(d)
        if d > 0:
            wins += 1
        elif d < 0:
            losses += 1
        else:
            ties += 1
    summary = summarize_runs(cand_runs)
    summary["paired_n"] = len(diffs)
    summary["delta_eval"] = round(_mean(diffs), 1)
    summary["delta_se"] = round(_se(diffs), 1)
    summary["wlt"] = [wins, losses, ties]
    return summary


def run_produce_sim_batch(
    produce_sim: Path,
    *,
    idol: str,
    runs: int,
    seed: int,
    deals: int,
    exam_rollouts: int,
    lesson_rollouts: int,
    workers: int,
    data_dir: Path,
    rules_dir: Path,
    model_path: Path | None,
    rental_support: str | None = None,
) -> list[dict[str, Any]]:
    """Invoke the compiled Rust `produce_sim` binary and return parsed `ProduceRunResult` rows."""
    with tempfile.TemporaryDirectory(prefix="gk_wiki_") as td:
        dump_path = Path(td) / "runs.jsonl"
        cmd = [
            str(produce_sim),
            "--idol",
            idol,
            "--runs",
            str(runs),
            "--seed",
            str(seed),
            "--deals",
            str(deals),
            "--exam-rollouts",
            str(exam_rollouts),
            "--lesson-rollouts",
            str(lesson_rollouts),
            "--workers",
            str(workers),
            "--data-dir",
            str(data_dir),
            "--rules-dir",
            str(rules_dir),
            "--preset",
            "default",
            "--dump",
            str(dump_path),
        ]
        if model_path is not None and model_path.is_file():
            cmd.extend(["--model", str(model_path)])
        if rental_support is not None:
            cmd.extend(["--rental-support", rental_support])

        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"produce_sim failed (rc={proc.returncode}) for idol={idol} rental={rental_support}:\n"
                f"{proc.stderr.strip()}"
            )
        rows: list[dict[str, Any]] = []
        for line in dump_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
        return rows


def select_plan_archetypes(idols_map: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Pick one representative SSR archetype idol per plan from masterdata."""
    by_full = {v.get("full_name"): v for v in idols_map.values() if v.get("full_name")}
    chosen: dict[str, dict[str, Any]] = {}
    for plan, preferred in DEFAULT_PLAN_ARCHETYPES.items():
        for name in preferred:
            if name in by_full and by_full[name].get("plan") == plan:
                chosen[plan] = by_full[name]
                break
        if plan not in chosen:
            # Deterministic fallback: first SSR idol of that plan sorted by id.
            cands = sorted(
                (v for v in idols_map.values() if v.get("plan") == plan and v.get("rarity") == "SSR"),
                key=lambda x: x["id"],
            )
            if not cands:
                cands = sorted(
                    (v for v in idols_map.values() if v.get("plan") == plan),
                    key=lambda x: x["id"],
                )
            if cands:
                chosen[plan] = cands[0]
    return chosen


def select_candidate_supports(
    supports: list[dict[str, Any]], plan: str, max_supports: int
) -> list[dict[str, Any]]:
    """Select plan-eligible supports (plan-exclusive SSRs first, then free SSRs, sorted by id)."""
    eligible = [
        s
        for s in supports
        if s.get("rarity") == "SSR" and s.get("plan") in (plan, "フリー")
    ]
    # Prioritize plan-specific SSRs before free SSRs, then deterministic id order.
    eligible.sort(key=lambda s: (0 if s.get("plan") == plan else 1, s["id"]))
    return eligible[:max_supports] if max_supports > 0 else eligible


def is_offer_pool_card_id(card_id: str) -> bool:
    parts = card_id.split("-")
    if len(parts) < 3 or parts[2] not in ("act", "men"):
        return False
    tail = parts[-1]
    return not (tail.startswith("0_") or tail.startswith("100_"))


def build_cards_dataset(
    cards_raw: list[dict[str, Any]],
    customs_raw: dict[str, Any],
    all_runs_by_plan: dict[str, list[dict[str, Any]]],
    baselines_by_plan: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate offer-pool skill card metadata, 特別指導 custom options, and sim pick/eval ratings."""
    by_id: dict[str, dict[str, Any]] = {}
    for row in cards_raw:
        cid = row.get("id", "")
        if not is_offer_pool_card_id(cid):
            continue
        cur = by_id.get(cid)
        if cur is None or int(row.get("upgrade", 0)) < int(cur.get("upgrade", 0)):
            by_id[cid] = row

    # Aggregate real simulator offers, acquisitions, and final-deck presence per plan & card base name.
    offered: dict[tuple[str, str], int] = defaultdict(int)
    acquired: dict[tuple[str, str], int] = defaultdict(int)
    evals_with_card: dict[tuple[str, str], list[float]] = defaultdict(list)

    for plan, runs in all_runs_by_plan.items():
        for r in runs:
            ev = float(r["eval_score"])
            for off in r.get("offers") or []:
                for nm in off.get("cards") or []:
                    offered[(plan, nm.rstrip("+"))] += 1
            for acq in r.get("acquisitions") or []:
                nm = (acq.get("card") or acq.get("name") or "").rstrip("+")
                if nm and int(acq.get("week", 0)) > 0:
                    acquired[(plan, nm)] += 1
            seen_final = {nm.rstrip("+") for nm in (r.get("final_deck") or [])}
            for nm in seen_final:
                evals_with_card[(plan, nm)].append(ev)

    cards_out: list[dict[str, Any]] = []
    for cid in sorted(by_id):
        row = by_id[cid]
        name = row["name"]
        plan = row.get("plan", "フリー")
        # Extract 特別指導 customization metadata from master/customs.json (prefer `+` variant).
        cust_entry = customs_raw.get(f"{name}+") or customs_raw.get(name)
        custom_options = []
        if isinstance(cust_entry, dict):
            for opt in cust_entry.get("options") or []:
                custom_options.append(
                    {
                        "id": opt.get("id", ""),
                        "label": opt.get("label", ""),
                        "points": opt.get("points") or [],
                    }
                )

        sim_by_plan: dict[str, Any] = {}
        target_plans = [plan] if plan in baselines_by_plan else list(baselines_by_plan.keys())
        for p in target_plans:
            off_n = offered.get((p, name), 0)
            acq_n = acquired.get((p, name), 0)
            ev_list = evals_with_card.get((p, name), [])
            base_mean = baselines_by_plan[p]["mean_eval"]
            sim_by_plan[PLAN_CODES.get(p, p)] = {
                "offered": off_n,
                "acquired": acq_n,
                "pick_rate": round(acq_n / off_n, 4) if off_n > 0 else None,
                "final_deck_runs": len(ev_list),
                "mean_eval_when_held": round(_mean(ev_list), 1) if ev_list else None,
                "delta_vs_plan_mean": round(_mean(ev_list) - base_mean, 1) if ev_list else None,
                "se_eval": round(_se(ev_list), 1) if len(ev_list) >= 2 else None,
            }

        cards_out.append(
            {
                "id": cid,
                "name": name,
                "plan": plan,
                "plan_code": PLAN_CODES.get(plan, plan),
                "type": row.get("type", ""),
                "rarity": row.get("rarity", ""),
                "unlock_plv": int(row.get("unlock_plv", 0)),
                "customizable": bool(custom_options),
                "max_customs": int(cust_entry.get("max", 0)) if isinstance(cust_entry, dict) else 0,
                "custom_options": custom_options,
                "sim": sim_by_plan,
            }
        )

    return {
        "schema": WIKI_SCHEMA,
        "kind": "cards",
        "scenario": SCENARIO_NAME,
        "count": len(cards_out),
        "cards": cards_out,
    }


def build_drinks_dataset(
    drinks_raw: list[dict[str, Any]],
    all_runs_by_plan: dict[str, list[dict[str, Any]]],
    baselines_by_plan: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate P-drink metadata and empirical simulator usage/eval ratings."""
    runs_with_drink: dict[tuple[str, str], list[float]] = defaultdict(list)
    final_held: dict[tuple[str, str], int] = defaultdict(int)

    for plan, runs in all_runs_by_plan.items():
        for r in runs:
            ev = float(r["eval_score"])
            seen_any: set[str] = set()
            for w in r.get("trace") or []:
                for d in w.get("drinks") or []:
                    if d:
                        seen_any.add(d)
            for d in r.get("final_drinks") or []:
                if d:
                    seen_any.add(d)
                    final_held[(plan, d)] += 1
            for d in seen_any:
                runs_with_drink[(plan, d)].append(ev)

    drinks_out: list[dict[str, Any]] = []
    for row in sorted(drinks_raw, key=lambda x: x["id"]):
        name = row["name"]
        plan = row.get("plan", "フリー")
        sim_by_plan: dict[str, Any] = {}
        target_plans = [plan] if plan in baselines_by_plan else list(baselines_by_plan.keys())
        for p in target_plans:
            total_runs = len(all_runs_by_plan.get(p, []))
            ev_list = runs_with_drink.get((p, name), [])
            base_mean = baselines_by_plan[p]["mean_eval"]
            sim_by_plan[PLAN_CODES.get(p, p)] = {
                "runs_observed": len(ev_list),
                "total_runs": total_runs,
                "observation_rate": round(len(ev_list) / total_runs, 4) if total_runs > 0 else 0.0,
                "final_held_count": final_held.get((p, name), 0),
                "mean_eval_when_held": round(_mean(ev_list), 1) if ev_list else None,
                "delta_vs_plan_mean": round(_mean(ev_list) - base_mean, 1) if ev_list else None,
                "se_eval": round(_se(ev_list), 1) if len(ev_list) >= 2 else None,
            }
        drinks_out.append(
            {
                "id": row["id"],
                "name": name,
                "plan": plan,
                "plan_code": PLAN_CODES.get(plan, plan),
                "rarity": row.get("rarity", ""),
                "lines": row.get("lines") or [],
                "sim": sim_by_plan,
            }
        )

    return {
        "schema": WIKI_SCHEMA,
        "kind": "drinks",
        "scenario": SCENARIO_NAME,
        "count": len(drinks_out),
        "drinks": drinks_out,
    }


def build_idols_dataset(
    idols_map: dict[str, dict[str, Any]],
    archetypes: dict[str, dict[str, Any]],
    baselines_by_plan: dict[str, dict[str, Any]],
    support_rankings_by_plan: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Build modeled idols catalog with growth ratios, baseline stats, and top rental priorities."""
    idols_out: list[dict[str, Any]] = []
    for iid in sorted(idols_map):
        info = idols_map[iid]
        plan = info.get("plan", "")
        top_rentals = [
            {
                "id": s["id"],
                "name": s["name"],
                "delta_eval": s["delta_eval"],
                "delta_se": s["delta_se"],
                "mean_eval": s["mean_eval"],
            }
            for s in support_rankings_by_plan.get(plan, [])[:5]
        ]
        idols_out.append(
            {
                "id": iid,
                "full_name": info.get("full_name", ""),
                "character_name": info.get("character_name", ""),
                "card_name": info.get("card_name", ""),
                "rarity": info.get("rarity", ""),
                "plan": plan,
                "plan_code": PLAN_CODES.get(plan, plan),
                "specialty": info.get("specialty", ""),
                "family": info.get("family", ""),
                "base_stats": info.get("base_stats", {}),
                "growth_rate_permil": info.get("growth_rate_permil", {}),
                "stat_bias": info.get("stat_bias", []),
                "stamina": info.get("stamina", 0),
                "signature_card_id": info.get("signature_card_id", ""),
                "signature_card_name": info.get("signature_card_name", ""),
                "signature_item_name": info.get("signature_item_name", ""),
                "plan_archetype_idol": archetypes.get(plan, {}).get("full_name"),
                "plan_baseline": baselines_by_plan.get(plan),
                "best_rentals": top_rentals,
            }
        )

    return {
        "schema": WIKI_SCHEMA,
        "kind": "idols",
        "scenario": SCENARIO_NAME,
        "count": len(idols_out),
        "idols": idols_out,
    }


def generate_wiki(args: argparse.Namespace) -> dict[str, Any]:
    data_dir: Path = args.data_dir
    master_dir = data_dir / "master" if (data_dir / "master").is_dir() else data_dir
    rules_dir: Path = args.rules_dir
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    produce_sim = find_produce_sim(args.produce_sim)
    model_path = args.model
    if model_path is None:
        default_model = data_dir / "models/q_v2.npz"
        if default_model.is_file():
            model_path = default_model

    legend = json.loads((master_dir / "produce_hajime_legend.json").read_text(encoding="utf-8"))
    supports_file = json.loads((master_dir / "supports.json").read_text(encoding="utf-8"))
    cards_raw = json.loads((master_dir / "cards.json").read_text(encoding="utf-8"))
    customs_raw = json.loads((master_dir / "customs.json").read_text(encoding="utf-8"))
    drinks_raw = json.loads((master_dir / "drinks.json").read_text(encoding="utf-8"))

    idols_map: dict[str, dict[str, Any]] = legend["idols"]
    supports_list: list[dict[str, Any]] = supports_file["supports"]
    archetypes = select_plan_archetypes(idols_map)

    if args.quick:
        seeds = args.seeds if args.seeds is not None else 4
        deals = 1
        exam_rollouts = 8
        lesson_rollouts = 4
        max_supports = args.max_supports if args.max_supports is not None else 2
        lb_curve_top = 1
        effort_tier = "quick"
    else:
        seeds = args.seeds if args.seeds is not None else 32
        deals = 4
        exam_rollouts = 32
        lesson_rollouts = 16
        max_supports = args.max_supports if args.max_supports is not None else 0
        lb_curve_top = 10
        effort_tier = "standard"

    baselines_by_plan: dict[str, dict[str, Any]] = {}
    base_runs_by_plan: dict[str, list[dict[str, Any]]] = {}
    all_runs_by_plan: dict[str, list[dict[str, Any]]] = defaultdict(list)
    support_rankings_by_plan: dict[str, list[dict[str, Any]]] = {}

    for plan, idol_info in archetypes.items():
        idol_name = idol_info["full_name"]
        print(
            f"[wiki] plan={plan} archetype={idol_name} baseline ({seeds} seeds)...",
            file=sys.stderr,
        )
        base_runs = run_produce_sim_batch(
            produce_sim,
            idol=idol_name,
            runs=seeds,
            seed=args.seed,
            deals=deals,
            exam_rollouts=exam_rollouts,
            lesson_rollouts=lesson_rollouts,
            workers=args.workers,
            data_dir=data_dir,
            rules_dir=rules_dir,
            model_path=model_path,
        )
        base_runs_by_plan[plan] = base_runs
        baselines_by_plan[plan] = summarize_runs(base_runs)
        all_runs_by_plan[plan].extend(base_runs)

        cands = select_candidate_supports(supports_list, plan, max_supports)
        plan_rows: list[dict[str, Any]] = []
        for idx, sup in enumerate(cands):
            caps = sup.get("level_caps") or [40, 45, 50, 55, 60]
            lb4_cap = int(caps[-1])
            print(
                f"[wiki] plan={plan} support {idx + 1}/{len(cands)}: {sup['id']} {sup['name']} (LB4 Lv{lb4_cap})",
                file=sys.stderr,
            )
            lb4_runs = run_produce_sim_batch(
                produce_sim,
                idol=idol_name,
                runs=seeds,
                seed=args.seed,
                deals=deals,
                exam_rollouts=exam_rollouts,
                lesson_rollouts=lesson_rollouts,
                workers=args.workers,
                data_dir=data_dir,
                rules_dir=rules_dir,
                model_path=model_path,
                rental_support=f"{sup['id']}:{lb4_cap}:4",
            )
            all_runs_by_plan[plan].extend(lb4_runs)
            lb4_stats = paired_delta_stats(lb4_runs, base_runs)

            row: dict[str, Any] = {
                "id": sup["id"],
                "name": sup["name"],
                "rarity": sup.get("rarity", ""),
                "type": sup.get("type", ""),
                "plan": sup.get("plan", ""),
                "evaluated_plan": plan,
                "archetype_idol": idol_name,
                "level": lb4_cap,
                "limit_break": 4,
                **lb4_stats,
                "lb_curve": {"4": {"level": lb4_cap, **lb4_stats}},
            }
            plan_rows.append(row)

        plan_rows.sort(key=lambda r: r["delta_eval"], reverse=True)

        # Compute LB0 vs LB4 scaling curve for top-ranked supports in this plan.
        for row in plan_rows[:lb_curve_top]:
            sup = next(s for s in cands if s["id"] == row["id"])
            caps = sup.get("level_caps") or [40, 45, 50, 55, 60]
            lb0_cap = int(caps[0])
            print(
                f"[wiki] plan={plan} LB0 curve: {sup['id']} {sup['name']} (LB0 Lv{lb0_cap})",
                file=sys.stderr,
            )
            lb0_runs = run_produce_sim_batch(
                produce_sim,
                idol=idol_name,
                runs=seeds,
                seed=args.seed,
                deals=deals,
                exam_rollouts=exam_rollouts,
                lesson_rollouts=lesson_rollouts,
                workers=args.workers,
                data_dir=data_dir,
                rules_dir=rules_dir,
                model_path=model_path,
                rental_support=f"{sup['id']}:{lb0_cap}:0",
            )
            all_runs_by_plan[plan].extend(lb0_runs)
            lb0_stats = paired_delta_stats(lb0_runs, base_runs)
            row["lb_curve"]["0"] = {"level": lb0_cap, **lb0_stats}
            row["lb4_vs_lb0_delta_eval"] = round(row["delta_eval"] - lb0_stats["delta_eval"], 1)

        support_rankings_by_plan[plan] = plan_rows

    supports_doc = {
        "schema": WIKI_SCHEMA,
        "kind": "supports",
        "scenario": SCENARIO_NAME,
        "seeds": seeds,
        "effort_tier": effort_tier,
        "archetypes": {
            PLAN_CODES[p]: {
                "plan": p,
                "idol_id": archetypes[p]["id"],
                "idol_name": archetypes[p]["full_name"],
                "baseline": baselines_by_plan[p],
            }
            for p in archetypes
        },
        "rankings": {
            PLAN_CODES[p]: support_rankings_by_plan[p] for p in archetypes
        },
    }
    cards_doc = build_cards_dataset(cards_raw, customs_raw, all_runs_by_plan, baselines_by_plan)
    drinks_doc = build_drinks_dataset(drinks_raw, all_runs_by_plan, baselines_by_plan)
    idols_doc = build_idols_dataset(
        idols_map, archetypes, baselines_by_plan, support_rankings_by_plan
    )

    manifest_doc = {
        "schema": WIKI_SCHEMA,
        "scenario": SCENARIO_NAME,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit_sha": git_commit_sha(),
        "master_commit": legend.get("commit", "unknown"),
        "master_sha256": compute_master_sha256(master_dir),
        "seeds": seeds,
        "seed0": args.seed,
        "effort_tier": effort_tier,
        "sim_params": {
            "deals": deals,
            "exam_rollouts": exam_rollouts,
            "lesson_rollouts": lesson_rollouts,
        },
        "files": {
            "supports.json": sum(len(v) for v in support_rankings_by_plan.values()),
            "cards.json": cards_doc["count"],
            "drinks.json": drinks_doc["count"],
            "idols.json": idols_doc["count"],
        },
    }

    for fname, payload in (
        ("manifest.json", manifest_doc),
        ("supports.json", supports_doc),
        ("cards.json", cards_doc),
        ("drinks.json", drinks_doc),
        ("idols.json", idols_doc),
    ):
        (out_dir / fname).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    return manifest_doc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_data = Path(os.environ.get("GK_DATA", "/media/gakumas/data"))
    p = argparse.ArgumentParser(
        description="Generate offline CRN Computed Wiki static JSON datasets using Rust produce_sim."
    )
    p.add_argument("--data-dir", type=Path, default=default_data, help="Data dir containing master/ and models/")
    p.add_argument("--rules-dir", type=Path, default=REPO_ROOT / "server/gk/exam/rules", help="Rules JSON directory")
    p.add_argument("--out-dir", type=Path, required=True, help="Output directory for static JSON files")
    p.add_argument("--seeds", type=int, default=None, help="CRN seeds per arm (default: 4 in --quick, 32 otherwise)")
    p.add_argument("--seed", type=int, default=42, help="Starting RNG seed (default: 42)")
    p.add_argument("--quick", action="store_true", help="Fast smoke preset (few seeds, 2 supports/plan, low rollouts)")
    p.add_argument("--workers", type=int, default=0, help="Worker threads passed to produce_sim (0 = all CPUs)")
    p.add_argument("--max-supports", type=int, default=None, help="Cap evaluated SSR supports per plan")
    p.add_argument("--produce-sim", type=Path, default=None, help="Explicit path to compiled produce_sim binary")
    p.add_argument("--model", type=Path, default=None, help="Optional path to q_v2.npz model")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = generate_wiki(args)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
