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


def legacy_agitato(data, run_id, *, persist=False, estimate=weekly.estimate):
    """Replay the verified five-file route that predates campaign IDs.

    The registry below indexes evidence, never forecasts. This is an
    explicit offline adapter for the recording documented in agitato_ledger.
    It cannot authorize a live join or change which run the controller resumes.
    """
    import re
    runs = []
    for stamp in ("082537", "084016", "085909", "091931", "092213"):
        path, = (data/"produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
        row = json.loads(path.read_text())
        if (row["run_id"] != path.stem or row.get("dry_run") is not False
                or row.get("campaign_origin") or row["idol"] != "葛城リーリヤ【Agitato】"
                or runs and row["started_at"] <= runs[-1]["updated_at"]):
            raise ValueError("unexpected legacy segment identity or chronology")
        runs.append(row)
    a, b, c, d, e = runs
    if run_id != e["run_id"]:
        raise ValueError("the legacy Agitato option only accepts the 092213 terminal archive")

    def receipt(record, index, pattern, cutoff):
        entry = record["guard_audit"][index]
        match = re.search(pattern, entry["screen_summary"])
        if not match or entry["ts"] > cutoff:
            raise ValueError(f"missing contemporaneous receipt at {record['run_id']} #{index}")
        return match.groups()

    rates = receipt(a, 0, r"80 ([0-9.]+)% .*152 ([0-9.]+)% .*271 六([0-9.]+)%", a["history"][24]["ts"])
    growth = dict(zip(weekly.AXES, map(float, rates), strict=True))
    # Step numbers come from the independently checked stat ledger. On a
    # legacy resume the displayed week could stick at 1, 7, 13 or 17.
    entries = ((1,a,25), (2,a,56), (3,a,86), (4,a,108), (5,b,15), (6,b,45),
               (7,b,68), (9,b,117), (10,b,140), (12,d,35), (13,e,25),
               (15,e,62), (16,e,82), (17,e,107), (18,e,126))
    history, rows = [], []
    for week, record, step in entries:
        event = dict(record["history"][step-1], week=week)
        if event["step"] != step:
            raise ValueError(f"missing entry W{week}")
        ts = event["ts"]
        if week in (1, 2):
            values = receipt(a, 23 if week == 1 else 41, r"\| (\d+) \| (\d+) \| (\d+)$", ts)
            event["stats"] = dict(zip(weekly.AXES, map(int, values), strict=True))
        if week == 9:
            receipt(b, 80, "2週 中間まで", ts)
        battle = None
        if week == 10:
            receipt(b, 88, "中間試験", ts)
            battle = dict(week=10, kind="midterm")
        if week == 13:
            vo, da = receipt(e, 10, r"最終まで 6週 .*\| (\d+) \| (\d+)$", ts)
            event["stats"] = dict(event["stats"], vo=int(vo), da=int(da))
        if week == 18:
            battle = e["last_battle_spec"]
        midterm = None
        if week > 10:
            score, = receipt(c, 6, r"1st \| 葛城リーリヤ ([\d,]+)pt", ts)
            midterm = dict(midterm_rank=1, midterm_score=int(score.replace(",", "")))
        obs = weekly.observation(event, record, history, growth=growth, midterm=midterm, battle=battle)
        if not obs or obs["week"] != week or 100 in obs["stats"].values():
            raise ValueError(f"invalid legacy entry at W{week}")
        obs["assumptions"].append("archived_agitato_ledger")
        if week == 10:
            obs["assumptions"].append("last_observed_pre_midterm_stats")
        history.append(obs)
        result = estimate(obs, "replay")
        if result:
            rows.append(result)
    forecasts = weekly.merge(rows, weekly.read_saved(data, e))
    if persist:
        weekly.write_saved(data, e, forecasts)
    return {**e, "weekly_forecasts": forecasts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="unambiguous saved segment stem or timestamp prefix")
    parser.add_argument("--out", type=Path, help="new UI replay snapshot")
    parser.add_argument("--write-sidecars", action="store_true",
                        help="publish sidecars for verified linked segments, preserving live samples")
    parser.add_argument("--legacy-agitato", action="store_true",
                        help="use only with the audited Dec 12 092213 route predating campaign links")
    args = parser.parse_args()
    matches = [p for p in (CONFIG.data / "produce/runs").glob("*.json") if p.stem.startswith(args.run)]
    if len(matches) != 1:
        parser.error("expected one matching run")
    loader = legacy_agitato if args.legacy_agitato else replay
    snapshot = loader(CONFIG.data, matches[0].stem, persist=args.write_sidecars)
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
