"""Offline Wave 78J Hakusen (葛城リーリヤ【白線】) 64-seed Loadout & Rental CRN study.

Run from the repository root with a fresh output directory (or `--resume` / `--report-only`).
Never modifies `/media/gakumas/data/produce/loadout_hakusen.json` in place.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from loadout_crn import (
    base_sim_cmd,
    load_rows,
    paired_contrast,
    rental_args,
    run_sim_batch,
    summarize_rows,
    verify_inventory_digests,
)

HAKUSEN_IDOL = "i_card-kllj-3-000"
HAKUSEN_NAME = "葛城リーリヤ【白線】"
HAKUSEN_PLAN = "ロジック"

INVENTORY_DIGESTS = (
    ("memories", "c4501a68ae750118"),
    ("supports", "19a5f9d4cd1e52b3"),
)

STAGE1_RENTALS = ("0100", "0079", "0105", "0094", "0112")
ALT_RENTALS = ("0105", "0094", "0112")

STAGE1_SEED = 78_700_000
STAGE1_RUNS = 16
STAGE1_DEALS = 2
STAGE1_BUDGET = ("--exam-rollouts", "24", "--lesson-rollouts", "8")

SEARCH_SEED = 78_705_000
SEARCH_DEALS = 2
SEARCH_BUDGET = ("--exam-rollouts", "24", "--lesson-rollouts", "8")

STAGE2_SEED = 78_710_000
STAGE2_RUNS = 64
STAGE2_DEALS = 4
STAGE2_BUDGET = ("--exam-rollouts", "64", "--lesson-rollouts", "16")

BASE_SUPPORTS = (
    "s_card-3-0007",
    "s_card-3-0025",
    "s_card-3-0026",
    "s_card-3-0038",
    "s_card-3-0092",
)
H3_SUPPORTS = (
    "s_card-3-0007",
    "s_card-3-0017",
    "s_card-3-0026",
    "s_card-3-0038",
    "s_card-3-0092",
)
H4_SUPPORTS = (
    "s_card-3-0007",
    "s_card-3-0110",
    "s_card-3-0026",
    "s_card-3-0038",
    "s_card-3-0092",
)

BASE_MEMORIES = (61, 64, 139, 147)
H5_MEMORIES = (61, 64, 159, 147)
H6_MEMORIES = (61, 126, 104, 147)

PROMOTION_T_THRESHOLD = 1.5


def _load_master_support_names(data_dir: Path) -> dict[str, str]:
    raw = json.loads((data_dir / "master/supports.json").read_text(encoding="utf-8"))
    rows = raw["supports"] if isinstance(raw, dict) else raw
    return {row["id"]: row["name"] for row in rows if isinstance(row, dict) and "id" in row}


def _inventory_phases(data_dir: Path) -> dict[int, str]:
    raw = json.loads((data_dir / "inventory/memories.json").read_text(encoding="utf-8"))
    return {
        row["idx"]: row["phase"]
        for row in raw["memories"]
        if isinstance(row.get("idx"), int) and row.get("phase")
    }


def _with_phase(mem: dict, phases: dict[int, str]) -> dict:
    out = dict(mem)
    phase = phases.get(mem["idx"])
    if phase:
        out["phase"] = phase
    elif isinstance(mem.get("card"), dict):
        out["phase"] = "EndAuditionMid" if mem["card"].get("after_midterm") else "ProduceStart"
    return out


def _build_loadout_spec(
    search_report: dict,
    phases: dict[int, str],
    support_ids: tuple[str, ...],
    memory_indices: tuple[int, ...],
    rental_support: dict,
) -> dict:
    cand_sups = {row["id"]: row for row in search_report["candidates"]["supports"]}
    cand_mems = {row["idx"]: row for row in search_report["candidates"]["memories"]}
    missing_sups = [sid for sid in support_ids if sid not in cand_sups]
    if missing_sups:
        raise ValueError(f"missing owned supports in Rust candidates: {missing_sups}")
    missing_mems = [idx for idx in memory_indices if idx not in cand_mems]
    if missing_mems:
        raise ValueError(f"missing owned memories in Rust candidates: {missing_mems}")
    return {
        "idol": HAKUSEN_NAME,
        "idol_id": HAKUSEN_IDOL,
        "plan": HAKUSEN_PLAN,
        "preset_slot": 20,
        "supports": [cand_sups[sid] for sid in support_ids],
        "rental_support": rental_support,
        "memories": [_with_phase(cand_mems[idx], phases) for idx in memory_indices],
    }


def _clean_search_winner(search_report: dict, phases: dict[int, str]) -> dict:
    return {
        "idol": HAKUSEN_NAME,
        "idol_id": HAKUSEN_IDOL,
        "plan": HAKUSEN_PLAN,
        "preset_slot": 20,
        "supports": search_report["supports"],
        "rental_support": search_report["rental_support"],
        "memories": [_with_phase(m, phases) for m in search_report["memories"]],
    }


def _print_stage1(out: Path, names: dict[str, str]) -> None:
    print(f"\n=== Stage 1: Rental Screen (seeds {STAGE1_SEED}..{STAGE1_SEED + STAGE1_RUNS - 1}, "
          f"n={STAGE1_RUNS}, deals={STAGE1_DEALS}, exam=24, lesson=8) ===")
    stage1_dir = out / "stage1"
    rows_by_code = {
        code: load_rows(stage1_dir / f"rental-{code}.jsonl", STAGE1_SEED, STAGE1_RUNS)
        for code in STAGE1_RENTALS
    }
    base_rows = rows_by_code["0100"]
    ranked = sorted(
        STAGE1_RENTALS,
        key=lambda c: summarize_rows(rows_by_code[c]).mean_eval,
        reverse=True,
    )
    print("| Rental | Name | Mean Eval ± SE | Δ vs 0100 ± SE (t) | W/T/L | Final Pass | >=SS+ | >=SSS | Mean Vo / Da / Vi |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for code in ranked:
        s = summarize_rows(rows_by_code[code])
        c = paired_contrast(rows_by_code[code], base_rows)
        label = f"s_card-3-{code}"
        name = names.get(label, "")
        delta_str = "baseline" if code == "0100" else f"{c.mean_diff:+.1f} ± {c.se_diff:.1f} ({c.t_stat:+.2f})"
        wtl = "—" if code == "0100" else f"{c.wins}/{c.ties}/{c.losses}"
        print(
            f"| {code} | {name} | {s.mean_eval:,.1f} ± {s.se_eval:.1f} | {delta_str} | {wtl} | "
            f"{s.final_pass}/{s.count} ({100*s.final_pass/s.count:.1f}%) | "
            f"{s.ss_plus}/{s.count} ({100*s.ss_plus/s.count:.1f}%) | "
            f"{s.sss}/{s.count} ({100*s.sss/s.count:.1f}%) | "
            f"{s.mean_vo:.0f} / {s.mean_da:.0f} / {s.mean_vi:.0f} |"
        )


def _print_stage2(out: Path, manifest: dict) -> dict:
    print(f"\n=== Stage 2: 64-Seed Held-Out CRN Matrix (seeds {STAGE2_SEED}..{STAGE2_SEED + STAGE2_RUNS - 1}, "
          f"n={STAGE2_RUNS}, deals={STAGE2_DEALS}, exam=64, lesson=16) ===")
    stage2_dir = out / "stage2"
    arm_order = manifest["arm_order"]
    arm_labels = manifest["arm_labels"]
    rows_by_arm = {
        arm: load_rows(stage2_dir / f"{arm}.jsonl", STAGE2_SEED, STAGE2_RUNS)
        for arm in arm_order
    }
    h0_rows = rows_by_arm["H0"]
    h0_sum = summarize_rows(h0_rows)

    print("| Arm | Setup | Mean Eval ± SE | Paired Δ vs H0 ± SE (t) | W/T/L | Final Pass | >=SS+ | >=SSS | Mean Vo / Da / Vi | Gate |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
    verdicts: dict[str, dict] = {}
    for arm in arm_order:
        s = summarize_rows(rows_by_arm[arm])
        c = paired_contrast(rows_by_arm[arm], h0_rows)
        clears = (
            arm != "H0"
            and c.mean_diff > PROMOTION_T_THRESHOLD * c.se_diff
            and s.sss >= h0_sum.sss
            and s.final_pass >= h0_sum.final_pass
        )
        verdicts[arm] = {
            "mean_eval": s.mean_eval,
            "se_eval": s.se_eval,
            "delta_vs_h0": c.mean_diff,
            "se_diff": c.se_diff,
            "t_stat": c.t_stat,
            "wins": c.wins,
            "ties": c.ties,
            "losses": c.losses,
            "final_pass": s.final_pass,
            "ss_plus": s.ss_plus,
            "sss": s.sss,
            "mean_vo": s.mean_vo,
            "mean_da": s.mean_da,
            "mean_vi": s.mean_vi,
            "clears_gate": clears,
        }
        delta_str = "baseline" if arm == "H0" else f"{c.mean_diff:+.1f} ± {c.se_diff:.1f} ({c.t_stat:+.2f})"
        wtl = "—" if arm == "H0" else f"{c.wins}/{c.ties}/{c.losses}"
        gate = "BASE" if arm == "H0" else ("PASS" if clears else "FAIL")
        print(
            f"| {arm} | {arm_labels[arm]} | {s.mean_eval:,.1f} ± {s.se_eval:.1f} | {delta_str} | {wtl} | "
            f"{s.final_pass}/{s.count} ({100*s.final_pass/s.count:.1f}%) | "
            f"{s.ss_plus}/{s.count} ({100*s.ss_plus/s.count:.1f}%) | "
            f"{s.sss}/{s.count} ({100*s.sss/s.count:.1f}%) | "
            f"{s.mean_vo:.0f} / {s.mean_da:.0f} / {s.mean_vi:.0f} | {gate} |"
        )

    best_arm = max(arm_order, key=lambda a: verdicts[a]["mean_eval"])
    print(f"\nTop Stage 2 arm: {best_arm} ({arm_labels[best_arm]}) — "
          f"Δ vs H0 = {verdicts[best_arm]['delta_vs_h0']:+.1f} ± {verdicts[best_arm]['se_diff']:.1f} "
          f"(t={verdicts[best_arm]['t_stat']:+.2f}), gate={'PASS' if verdicts[best_arm]['clears_gate'] else 'FAIL'}")
    return verdicts


def run_study(
    out: Path,
    data_dir: Path,
    sim_bin: Path,
    rules_dir: Path,
    workers: int,
    nice_level: int | None,
    resume: bool,
    until: str = "H7",
) -> bool:
    verify_inventory_digests(data_dir, INVENTORY_DIGESTS)
    out.mkdir(parents=True, exist_ok=resume)
    stage1_dir = out / "stage1"
    stage2_dir = out / "stage2"
    loadouts_dir = out / "loadouts"
    for d in (stage1_dir, stage2_dir, loadouts_dir):
        d.mkdir(exist_ok=True)

    sim = base_sim_cmd(sim_bin, data_dir, rules_dir, workers=workers, nice_level=nice_level)
    hakusen_base = data_dir / "produce/loadout_hakusen.json"
    names = _load_master_support_names(data_dir)
    phases = _inventory_phases(data_dir)

    # ── Stage 1: Rental Screen ────────────────────────────────────────────────
    stage1_means: dict[str, float] = {}
    for code in STAGE1_RENTALS:
        rows = run_sim_batch(
            sim, HAKUSEN_IDOL, hakusen_base, stage1_dir / f"rental-{code}.jsonl",
            STAGE1_SEED, STAGE1_RUNS, STAGE1_DEALS,
            (*STAGE1_BUDGET, *rental_args(code)),
            resume=resume,
        )
        s = summarize_rows(rows)
        stage1_means[code] = s.mean_eval
        print(f"[Stage 1] rental {code} ({names.get(f's_card-3-{code}', '')}): "
              f"{s.mean_eval:,.1f} ± {s.se_eval:.1f}, Final {s.final_pass}/{s.count}", flush=True)

    r_alt = max(ALT_RENTALS, key=lambda c: stage1_means[c])
    top2_non_incumbent = sorted(
        (c for c in STAGE1_RENTALS if c != "0100"),
        key=lambda c: stage1_means[c],
        reverse=True,
    )[:2]
    print(f"[Stage 1] top-2 non-incumbent rentals: {top2_non_incumbent}; R_alt={r_alt}", flush=True)
    if until == "stage1":
        return False

    # ── Stage 2a: Rental Arms (H0, H1, H2) ────────────────────────────────────
    rental_arm_codes = {"H0": "0100", "H1": "0079", "H2": r_alt}
    stage2_rows: dict[str, list[dict]] = {}
    for arm, code in rental_arm_codes.items():
        extra = (*STAGE2_BUDGET,) if arm == "H0" else (*STAGE2_BUDGET, *rental_args(code))
        rows = run_sim_batch(
            sim, HAKUSEN_IDOL, hakusen_base, stage2_dir / f"{arm}.jsonl",
            STAGE2_SEED, STAGE2_RUNS, STAGE2_DEALS, extra, resume=resume, chunk_size=16,
        )
        stage2_rows[arm] = rows
        s = summarize_rows(rows)
        print(f"[Stage 2] {arm} (rental {code}): {s.mean_eval:,.1f} ± {s.se_eval:.1f}, "
              f"Final {s.final_pass}/{s.count}, >=SSS {s.sss}/{s.count}", flush=True)
        if until == arm:
            return False

    best_rental_arm = max(("H0", "H1", "H2"), key=lambda a: summarize_rows(stage2_rows[a]).mean_eval)
    best_rental_code = rental_arm_codes[best_rental_arm]
    print(f"[Stage 2] best rental from {{H0, H1, H2}}: {best_rental_arm} ({best_rental_code})", flush=True)

    # ── Stage 2b: --search-loadout (H7) + authoritative Rust candidate resolution
    search_out = out / "search_h7.json"
    if not (resume and search_out.is_file()):
        subprocess.run(
            [
                *sim,
                *SEARCH_BUDGET,
                "--search-loadout",
                "--inventory", str(data_dir / "inventory"),
                "--idol", HAKUSEN_IDOL,
                *rental_args(best_rental_code),
                "--seed", str(SEARCH_SEED),
                "--deals", str(SEARCH_DEALS),
                "--final-runs", "2",
                "--out", str(search_out),
            ],
            check=True,
        )
    search_report = json.loads(search_out.read_text(encoding="utf-8"))
    best_rental_obj = search_report["rental_support"]
    if until == "search":
        return False

    # Build clean H0/H1/H2/H3/H4 loadouts using Rust-resolved records
    h0_loadout_path = loadouts_dir / "H0.json"
    h0_loadout_path.write_text(
        json.dumps(
            _build_loadout_spec(
                search_report, phases, BASE_SUPPORTS, BASE_MEMORIES,
                json.loads(hakusen_base.read_text(encoding="utf-8"))["rental_support"],
            ),
            ensure_ascii=False, indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    best_rental_spec = _build_loadout_spec(search_report, phases, BASE_SUPPORTS, BASE_MEMORIES, best_rental_obj)
    (loadouts_dir / f"{best_rental_arm}.json").write_text(
        json.dumps(best_rental_spec, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # ── Stage 2c: Support Arms (H3, H4) ───────────────────────────────────────
    support_specs = {"H3": H3_SUPPORTS, "H4": H4_SUPPORTS}
    for arm, sups in support_specs.items():
        path = loadouts_dir / f"{arm}.json"
        spec = _build_loadout_spec(search_report, phases, sups, BASE_MEMORIES, best_rental_obj)
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rows = run_sim_batch(
            sim, HAKUSEN_IDOL, path, stage2_dir / f"{arm}.jsonl",
            STAGE2_SEED, STAGE2_RUNS, STAGE2_DEALS, STAGE2_BUDGET, resume=resume, chunk_size=16,
        )
        stage2_rows[arm] = rows
        s = summarize_rows(rows)
        print(f"[Stage 2] {arm}: {s.mean_eval:,.1f} ± {s.se_eval:.1f}, "
              f"Final {s.final_pass}/{s.count}, >=SSS {s.sss}/{s.count}", flush=True)
        if until == arm:
            return False

    best_sup_arm = max((best_rental_arm, "H3", "H4"), key=lambda a: summarize_rows(stage2_rows[a]).mean_eval)
    best_supports = {best_rental_arm: BASE_SUPPORTS, "H3": H3_SUPPORTS, "H4": H4_SUPPORTS}[best_sup_arm]
    print(f"[Stage 2] best support/rental base: {best_sup_arm} ({best_supports}, rental {best_rental_code})", flush=True)

    # ── Stage 2d: Memory Arms (H5, H6) + Search Winner (H7) ───────────────────
    for arm, mems in (("H5", H5_MEMORIES), ("H6", H6_MEMORIES)):
        path = loadouts_dir / f"{arm}.json"
        spec = _build_loadout_spec(search_report, phases, best_supports, mems, best_rental_obj)
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rows = run_sim_batch(
            sim, HAKUSEN_IDOL, path, stage2_dir / f"{arm}.jsonl",
            STAGE2_SEED, STAGE2_RUNS, STAGE2_DEALS, STAGE2_BUDGET, resume=resume, chunk_size=16,
        )
        stage2_rows[arm] = rows
        s = summarize_rows(rows)
        print(f"[Stage 2] {arm}: {s.mean_eval:,.1f} ± {s.se_eval:.1f}, "
              f"Final {s.final_pass}/{s.count}, >=SSS {s.sss}/{s.count}", flush=True)
        if until == arm:
            return False

    h7_path = loadouts_dir / "H7.json"
    h7_spec = _clean_search_winner(search_report, phases)
    h7_path.write_text(json.dumps(h7_spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage2_rows["H7"] = run_sim_batch(
        sim, HAKUSEN_IDOL, search_out, stage2_dir / "H7.jsonl",
        STAGE2_SEED, STAGE2_RUNS, STAGE2_DEALS, STAGE2_BUDGET, resume=resume, chunk_size=16,
    )
    s7 = summarize_rows(stage2_rows["H7"])
    print(f"[Stage 2] H7 (search winner): {s7.mean_eval:,.1f} ± {s7.se_eval:.1f}, "
          f"Final {s7.final_pass}/{s7.count}, >=SSS {s7.sss}/{s7.count}", flush=True)

    h7_sup_codes = "/".join(s["id"].split("-")[-1] for s in search_report["supports"])
    h7_mem_idxs = [m["idx"] for m in search_report["memories"]]
    manifest = {
        "stage1_rentals": list(STAGE1_RENTALS),
        "stage1_top2_non_incumbent": top2_non_incumbent,
        "r_alt": r_alt,
        "best_rental_arm": best_rental_arm,
        "best_rental_code": best_rental_code,
        "best_sup_arm": best_sup_arm,
        "best_supports": list(best_supports),
        "arm_order": ["H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7"],
        "arm_labels": {
            "H0": "Baseline (0100, 0007/0025/0026/0038/0092, [61,64,139,147])",
            "H1": "Rental 0079 やっと見つけたぞ！",
            "H2": f"Rental {r_alt} {names.get(f's_card-3-{r_alt}', '')}".strip(),
            "H3": f"Rental {best_rental_code} + 0025→0017 (Da-balanced)",
            "H4": f"Rental {best_rental_code} + 0025→0110 (LB4 Vi)",
            "H5": f"{best_sup_arm} + mem [61,64,159,147] (#139→#159 手拍子+)",
            "H6": f"{best_sup_arm} + mem [61,126,104,147] (#139→#104, #64→#126)",
            "H7": f"Search winner ({best_rental_code}, {h7_sup_codes}, {h7_mem_idxs})",
        },
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output directory for JSONL traces and reports")
    parser.add_argument("--report-only", action="store_true", help="Re-print tables from existing traces")
    parser.add_argument("--resume", action="store_true", help="Reuse completed JSONL traces in output dir")
    parser.add_argument("--until", default="H7",
                        choices=("stage1", "H0", "H1", "H2", "search", "H3", "H4", "H5", "H6", "H7"),
                        help="Stop after completing this stage/arm (for incremental runs with --resume)")
    parser.add_argument("--sim", type=Path, default=Path("target/release/produce_sim"))
    parser.add_argument("--rules-dir", type=Path, default=Path("server/gk/exam/rules"))
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("GK_DATA", "/media/gakumas/data")))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--nice", type=int, default=10)
    args = parser.parse_args()

    completed = True
    if not args.report_only:
        completed = run_study(
            out=args.output,
            data_dir=args.data_dir,
            sim_bin=args.sim,
            rules_dir=args.rules_dir,
            workers=args.workers,
            nice_level=args.nice,
            resume=args.resume,
            until=args.until,
        )
    if not completed:
        return

    names = _load_master_support_names(args.data_dir)
    manifest = json.loads((args.output / "manifest.json").read_text(encoding="utf-8"))
    _print_stage1(args.output, names)
    verdicts = _print_stage2(args.output, manifest)
    (args.output / "summary.json").write_text(
        json.dumps({"manifest": manifest, "verdicts": verdicts}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
