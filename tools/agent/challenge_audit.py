"""Read-only Produce warning and Challenge status audit. Use the journal host's timezone."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("since", type=datetime.fromisoformat)
    parser.add_argument("until", type=datetime.fromisoformat, nargs="?", default=datetime.now())
    parser.add_argument("--data", type=Path, default=Path(os.environ.get("GK_DATA", "data")))
    parser.add_argument("--events", action="store_true", help="also recompile all local stage and trace event text")
    args = parser.parse_args()
    start, end = args.since.timestamp(), args.until.timestamp()
    logs = subprocess.check_output([
        "journalctl", "--user", "-u", "gk-actions", "-o", "cat",
        "--since", f"@{int(start)}", "--until", f"@{int(end)}",
    ], text=True)
    warnings = Counter(line.split("): ", 1)[-1] for line in logs.splitlines() if "produce-play: 未対応 (" in line)
    print("Warnings", sum(warnings.values()))
    for text, n in warnings.items():
        print(n, text)
    for path in sorted((args.data / "produce/runs").glob("*.json")):
        run = json.loads(path.read_text())
        if not run.get("dry_run") and start <= run["updated_at"] and run["started_at"] <= end:
            print(path.stem, run["status"], run.get("school_weeks"), run.get("challenge_triggers"),
                  "last rival factor", (run.get("last_battle_spec") or {}).get("rival_mult"))
    if args.events:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
        from gk.exam.compiler import compile_text

        for pattern in ("stages/*.json", "traces/*.config.json"):
            counts = Counter(text for p in (args.data / "road").glob(pattern)
                             for text in json.loads(p.read_text()).get("events", {}).values())
            partial = {text: n for text, n in counts.items() if compile_text(text)[2] == "partial"}
            print(pattern, "unresolved rows", sum(partial.values()), "of", sum(counts.values()))
            for text, n in sorted(partial.items()):
                print(n, text)
    # Older files may span several battles and their .config.json describes only the first.
    for path in sorted((args.data / "road/traces").glob("*-produce-*.jsonl")):
        if path.stat().st_mtime < start:
            continue
        opening = True
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row.get("kind") == "final":
                opening = True
            if not opening or "sim_before" not in row:
                continue
            opening = False
            if not start <= row["t"] <= end:
                continue
            status, mirror = row.get("statuses") or {}, row["sim_before"]
            print(datetime.fromtimestamp(row["t"]), path.name, "T", row["turn"],
                  "observed", status.get("集中", {}).get("n"), status.get("パラメータ上昇量増加", {}).get("pct"),
                  "mirror", mirror.get("focus"), mirror.get("pct", {}).get("score_boost"))


if __name__ == "__main__":
    main()
