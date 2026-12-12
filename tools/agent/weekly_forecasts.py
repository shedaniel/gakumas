"""Project each recorded week from its own entry evidence. Never edit a run archive."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from gk.agent import weekly
from gk.config import CONFIG


def replay(data, run_id, *, persist=False, estimate=weekly.estimate):
    segments = weekly.load_segments(data, run_id)
    cache = {}
    for segment, points in weekly.reconstruct(segments):
        forecasts = []
        for obs in points:
            key = (obs["source_run"], obs["week"], obs["as_of"])
            if key not in cache:
                cache[key] = estimate(obs, "replay")
            if cache[key]:
                forecasts.append(cache[key])
        forecasts = weekly.merge(forecasts, weekly.read_saved(data, segment))
        if persist and forecasts:
            weekly.write_saved(data, segment, forecasts)
    return {**segments[-1], "weekly_forecasts": forecasts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="unambiguous saved segment stem or timestamp prefix")
    parser.add_argument("--out", type=Path, help="new UI replay snapshot")
    parser.add_argument("--write-sidecars", action="store_true",
                        help="publish sidecars for verified linked segments, preserving live samples")
    args = parser.parse_args()
    matches = [p for p in (CONFIG.data / "produce/runs").glob("*.json") if p.stem.startswith(args.run)]
    if len(matches) != 1:
        parser.error("expected one matching run")
    snapshot = replay(CONFIG.data, matches[0].stem, persist=args.write_sidecars)
    if not snapshot["weekly_forecasts"]:
        parser.error("no usable weekly observations")
    for row in snapshot["weekly_forecasts"]:
        print(f"W{row['week']:02d} {row['source']:6s} {row['mean']:.1f} "
              f"[{row['p10']:.1f}, {row['p90']:.1f}] n={row['n']} {row['phase']}")
    if args.out:
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(snapshot, out, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
