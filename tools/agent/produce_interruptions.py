"""Audit one continuous range of saved live Produce segments against the local action journal."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")


def category(run, reason):
    """Group observable terminal events. Do not infer that blindly retrying one is safe."""
    if run.get("final_score") and run["history"][-1].get("screen") == "result":
        return "post-result"
    if reason == "cancelled":
        return "cancelled"
    if run["status"] == "guard_blocked":
        return "guard"
    if run["history"][-1].get("screen") == "delete_pick":
        return "deletion"
    if "inventory grid" in reason:
        return "inventory"
    if any(t in reason for t in ("selected card marker", "unverified card title", "crashed: 'ts'")):
        return "selection"
    if any(t in reason for t in ("battle did not come back", "HUD disagrees", "card row not located")):
        return "battle HUD"
    if "turn schedule" in reason:
        return "schedule"
    if "unknown screen" in reason or "cannot resume a lesson on" in reason or "had no planned tap" in reason:
        return "transition"
    if "repeated screen" in reason:
        return "repeated preview"
    return "review"


def audit(root, first, last):
    runs = {}
    for file in sorted(root.glob("*.json")):
        if not first <= file.name[:15] <= last:
            continue
        item = json.loads(file.read_text())
        if not item.get("dry_run") and item.get("status") != "running":
            runs[file.name] = item
    if (not runs or not next(iter(runs)).startswith(first) or not next(reversed(runs)).startswith(last)
            or len({(r["idol"], r["scenario"], r["difficulty"]) for r in runs.values()}) != 1):
        raise ValueError("Specify exact YYYYMMDD-HHMMSS endpoints for consecutive finished runs of one idol")
    begin = min(r["started_at"] for r in runs.values())
    end = max(r["updated_at"] for r in runs.values())
    logs = subprocess.check_output([
        "journalctl", "--user", "-u", "gk-actions", "--no-pager", "-o", "json",
        "--since", f"@{int(begin)-2}", "--until", f"@{int(end)+2}",
        "--output-fields=MESSAGE,_PID", "--grep=produce-play:",
    ], text=True)
    groups = {}
    for line in logs.splitlines():
        row = json.loads(line)
        match = re.search(r"\brun (\d+) produce-play: (.+)", row.get("MESSAGE", ""))
        if not match:
            continue
        text = match[2]
        key = row["_PID"], match[1]
        if text.startswith("start Play ") and "dry_run=0" in text and next(iter(runs.values()))["idol"] in text:
            groups[key] = {"time": datetime.fromtimestamp(int(row["__REALTIME_TIMESTAMP"])/1e6, JST).strftime("%T")}
        if key in groups:
            if name := re.search(r"\blog=(\S+\.json)", text):
                groups[key]["name"] = name[1]
            groups[key]["reason"] = text
    endings, preflight = [], []
    for g in groups.values():
        if "name" not in g:
            if g["reason"].startswith("stopped safely"):
                preflight.append(g)
            continue
        if g["name"] not in runs:
            continue
        run = runs[g["name"]]
        endings.append(dict(id=g["name"][:15], week=run["week"], status=run["status"],
                            end=datetime.fromtimestamp(run["updated_at"], JST).strftime("%T"),
                            category=category(run, g["reason"]), reason=g["reason"][:130]))
    if [e["id"] for e in endings] != [name[:15] for name in runs]:
        raise ValueError("Missing or inconsistent journal coverage. Check the endpoint files and local journal.")
    counts = Counter(e["category"] for e in endings)
    return {"interruptions": len(endings)-counts["post-result"], "counts": counts,
            "saved": endings, "before_save": preflight}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first")
    parser.add_argument("last")
    parser.add_argument("--root", type=Path, default=Path("data/produce/runs"))
    args = parser.parse_args()
    print(json.dumps(audit(args.root, args.first, args.last), ensure_ascii=False, indent=2))
