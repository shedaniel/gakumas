"""Shared helpers for offline `produce_sim` CRN loadout studies."""

from __future__ import annotations

import hashlib
import json
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

SS_PLUS_THRESHOLD = 18_000
SSS_THRESHOLD = 20_000


@dataclass(frozen=True)
class ArmSummary:
    count: int
    mean_eval: float
    se_eval: float
    final_pass: int
    midterm_pass: int
    ss_plus: int
    sss: int
    mean_vo: float
    mean_da: float
    mean_vi: float
    mean_mid_score: float
    mean_final_score: float


@dataclass(frozen=True)
class ContrastSummary:
    count: int
    mean_diff: float
    se_diff: float
    t_stat: float
    wins: int
    ties: int
    losses: int


def mean_se(values: Sequence[float]) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        raise ValueError("cannot compute mean/SE on empty sequence")
    mu = statistics.mean(values)
    se = statistics.stdev(values) / (n ** 0.5) if n > 1 else 0.0
    return mu, se


def fmt_mean_se(values: Sequence[float], decimals: int = 6) -> str:
    mu, se = mean_se(values)
    return f"{mu:.{decimals}f} ± {se:.{decimals}f}"


def load_rows(path: Path, seed: int, count: int) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows.sort(key=lambda row: row["seed"])
    expected = list(range(seed, seed + count))
    if [row["seed"] for row in rows] != expected:
        raise ValueError(f"unexpected or incomplete seeds in {path}")
    return rows


def is_final_pass(row: dict) -> bool:
    return row["failed_week"] is None and 1 <= row["final_rank"] <= 3


def is_midterm_pass(row: dict) -> bool:
    return row["failed_week"] != 10 and 1 <= row["midterm_rank"] <= 3


def summarize_rows(rows: Sequence[dict]) -> ArmSummary:
    evals = [float(r["eval_score"]) for r in rows]
    mu, se = mean_se(evals)
    n = len(rows)
    return ArmSummary(
        count=n,
        mean_eval=mu,
        se_eval=se,
        final_pass=sum(is_final_pass(r) for r in rows),
        midterm_pass=sum(is_midterm_pass(r) for r in rows),
        ss_plus=sum(r["eval_score"] >= SS_PLUS_THRESHOLD for r in rows),
        sss=sum(r["eval_score"] >= SSS_THRESHOLD for r in rows),
        mean_vo=statistics.mean(r["stats"][0] for r in rows),
        mean_da=statistics.mean(r["stats"][1] for r in rows),
        mean_vi=statistics.mean(r["stats"][2] for r in rows),
        mean_mid_score=statistics.mean(r["midterm_score"] for r in rows),
        mean_final_score=statistics.mean(r["final_score"] for r in rows),
    )


def paired_contrast(rows_a: Sequence[dict], rows_b: Sequence[dict]) -> ContrastSummary:
    if [r["seed"] for r in rows_a] != [r["seed"] for r in rows_b]:
        raise ValueError("seed mismatch in paired contrast")
    diffs = [float(a["eval_score"] - b["eval_score"]) for a, b in zip(rows_a, rows_b, strict=True)]
    mu, se = mean_se(diffs)
    t_stat = (mu / se) if se > 0.0 else (float("inf") if mu > 0.0 else (float("-inf") if mu < 0.0 else 0.0))
    wins = sum(d > 0.0 for d in diffs)
    ties = sum(d == 0.0 for d in diffs)
    losses = len(diffs) - wins - ties
    return ContrastSummary(
        count=len(diffs),
        mean_diff=mu,
        se_diff=se,
        t_stat=t_stat,
        wins=wins,
        ties=ties,
        losses=losses,
    )


def rental_args(rental_code: str, level: int = 60, limit_break: int = 4) -> tuple[str, str]:
    sid = rental_code if rental_code.startswith("s_card-") else f"s_card-3-{rental_code}"
    return ("--rental-support", f"{sid}:{level}:{limit_break}")


def verify_inventory_digests(data_dir: Path, digests: Iterable[tuple[str, str]]) -> None:
    for source, prefix in digests:
        raw = (data_dir / f"inventory/{source}.json").read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if not actual.startswith(prefix):
            raise ValueError(
                f"expected inventory/{source}.json sha256 prefix {prefix}, got {actual[:16]}"
            )


def base_sim_cmd(
    sim_bin: Path,
    data_dir: Path,
    rules_dir: Path,
    workers: int,
    nice_level: int | None = None,
) -> list[str]:
    cmd: list[str] = []
    if nice_level is not None:
        cmd.extend(["nice", "-n", str(nice_level)])
    cmd.extend([
        str(sim_bin),
        "--workers", str(workers),
        "--rules-dir", str(rules_dir),
        "--data-dir", str(data_dir / "master"),
    ])
    return cmd


def run_sim_batch(
    sim_cmd: Sequence[str],
    idol: str,
    loadout: Path,
    dump_path: Path,
    seed: int,
    runs: int,
    deals: int,
    extra: Sequence[str] = (),
    resume: bool = False,
    chunk_size: int | None = None,
) -> list[dict]:
    if resume and dump_path.is_file():
        try:
            return load_rows(dump_path, seed, runs)
        except ValueError:
            pass
    if chunk_size is None or chunk_size >= runs:
        subprocess.run(
            [
                *sim_cmd,
                "--idol", idol,
                "--loadout", str(loadout),
                "--seed", str(seed),
                "--runs", str(runs),
                "--deals", str(deals),
                "--dump", str(dump_path),
                *extra,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return load_rows(dump_path, seed, runs)

    all_lines: list[str] = []
    part_paths: list[Path] = []
    for offset in range(0, runs, chunk_size):
        n = min(chunk_size, runs - offset)
        cseed = seed + offset
        part = dump_path.with_name(f"{dump_path.stem}.part-{offset:03d}.jsonl")
        part_paths.append(part)
        run_sim_batch(
            sim_cmd, idol, loadout, part, cseed, n, deals,
            extra=extra, resume=resume, chunk_size=None,
        )
        print(f"  [chunk] {dump_path.name} seeds {cseed}..{cseed + n - 1} done", flush=True)
        all_lines.extend(line for line in part.read_text(encoding="utf-8").splitlines() if line.strip())
    tmp = dump_path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(all_lines) + "\n", encoding="utf-8")
    tmp.replace(dump_path)
    for part in part_paths:
        part.unlink(missing_ok=True)
    return load_rows(dump_path, seed, runs)
