#!/usr/bin/env python3
"""Reconstruct one Produce from saved run snapshots and local gk-actions journal lines.

Run on the game host in its logging timezone. The first and last arguments are
unique run ID prefixes, not the service's small integer IDs (reused on restart).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

from stage_time import parse, timing_fields


def segments(root: Path, first: str, last: str) -> list[dict]:
    runs = sorted(root.glob("*.json"))

    def match(prefix):
        matches = [p for p in runs if p.stem.startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"{prefix!r} matched {len(matches)} run files, expected one")
        return matches[0]

    lo, hi = match(first), match(last)
    chosen = [json.loads(p.read_text()) for p in runs if lo <= p <= hi]
    if not chosen or any(d.get("dry_run") or d.get("status") == "running" for d in chosen):
        raise ValueError("Select consecutive finished live run segments")
    if len({(d["idol"], d["scenario"], d["difficulty"]) for d in chosen}) != 1:
        raise ValueError("Run range mixes idols or scenarios")
    if any(d["updated_at"] > n["started_at"] for d, n in zip(chosen, chosen[1:])):
        raise ValueError("Overlapping segments cannot be added")
    return chosen


def stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def analyse(runs: list[dict], lines) -> dict:
    # stage_time parses single-level logger names. Preserve grabber rotation and produce tail timing too.
    logs = list(parse(
        line.replace("gk.agent.frames INFO", "gk.frames INFO", 1)
            .replace("gk.agent.produce INFO", "gk.produce INFO", 1)
        for line in lines
    ))
    start = next((t for t, _, text in logs if runs[0]["started_at"] <= t <= runs[0]["updated_at"]
                  and "produce-play: tap 「プロデュース開始」" in text), None)
    if start is None:
        raise ValueError("Missing プロデュース開始 tap in first segment. Check journal coverage and timezone.")
    end = runs[-1]["updated_at"]
    segments_out, battles = [], []
    groups = {k: Counter() for k in ("between", "setup", "play")}
    phases, inclusive, counts = Counter(), Counter(), Counter()
    deck_retries, item_retries, landscape = [], [], []
    pre_start = start - runs[0]["started_at"]
    first_seg_clocked_pre_start = False
    tail_overrun = 0.0
    prev = start
    for i, run in enumerate(runs):
        a, b = max(start, run["started_at"]), run["updated_at"]
        next_a = runs[i + 1]["started_at"] if i + 1 < len(runs) else float("inf")
        tail_end = min(next_a - .001, b + 2.0)
        rows = [
            (t, text) for t, _, text in logs
            if (a <= t <= b + .001) or (b + .001 < t <= tail_end and text.startswith("timing produce tail: total "))
        ]
        if not rows:
            raise ValueError(f"No journal coverage for {run['run_id']}")
        segments_out.append(dict(id=run["run_id"], start=stamp(a), end=stamp(b), active=b-a,
                                 gap=a-prev, steps=len(run["history"]), status=run["status"]))
        prev = b
        current = retry = pitem = wide = None
        before = len(battles)
        for t, text in rows:
            if m := re.search(r"grabber region .* -> Region\(.*w=(\d+), h=(\d+)", text):
                if int(m[1]) > int(m[2]):
                    wide = t
                elif wide is not None:
                    landscape.append(dict(start=stamp(wide), end=stamp(t), seconds=t-wide))
                    wide = None
            if "produce-play: handing off " in text:
                if current:
                    raise ValueError("Missing battle finish")
                current = dict(start=stamp(t), kind=text.split("handing off ")[1].split()[0], t0=t,
                               moves=0, search=0., ocr=0.)
                battles.append(current)
            match = re.match(r"timing (before the battle|produce tail|battle setup|T\d+ .+?): total (.*)", text)
            if match:
                label, fields = match.groups()
                stats = timing_fields("total " + fields)
                group = {"before the battle": "between", "produce tail": "between", "battle setup": "setup"}.get(label, "play")
                if not current and label != "produce tail":
                    raise ValueError(f"Orphan {label} at {stamp(t)}")
                if i == 0 and group == "between":
                    first_seg_clocked_pre_start = True
                if label == "produce tail" and t > b:
                    tail_overrun += t - b
                for key, value in stats.items():
                    if key in ("landed", "settle", "statuses", "choice"):
                        inclusive[key] += value
                    else:
                        groups[group][key] += value
                if group == "setup":
                    current["setup_end"] = t
                if group == "play":
                    current["play_end"] = t
                    current["moves"] += 1
                if group != "between" and current:
                    current["search"] += stats.get("think", 0)
                    current["ocr"] += stats.get("ocr", 0)
            if not current:
                continue
            if "retrying one clean scroll pass" in text:
                retry = dict(start=t, before=int(re.search(r"read (\d+)/", text)[1]))
            if retry and "the Pアイテム tab" in text:
                retry["seconds"] = t - retry["start"]
            if retry and (m := re.search(r"produce-play: deck (\d+)/", text)):
                deck_retries.append(dict(seconds=retry.get("seconds"), before=retry["before"], after=int(m[1])))
                retry = None
            if "reading the tab again" in text:
                pitem = t
            if pitem and "P items still low confidence" in text:
                item_retries.append(t-pitem)
                pitem = None
            if m := re.search(r"searched ahead: (\d+) used, (\d+) dropped", text):
                counts.update(ahead_used=int(m[1]), ahead_dropped=int(m[2]))
            if m := re.search(r"fast: status list read (\d+)x, skipped (\d+)", text):
                counts.update(status_reads=int(m[1]), status_skips=int(m[2]))
            if "play did not land; again" in text:
                counts["input_retries"] += 1
            if ": battle finished (" in text:
                current["finish"] = t
                current = None
        expected = sum(e.get("screen") == "lesson_or_exam" for e in run["history"])
        if len(battles) - before != expected:
            raise ValueError(f"Missing handoff in {run['run_id']}. Check journal coverage.")
        if current:
            current["failed"] = b
    if not battles or not battles[-1].get("finish"):
        raise ValueError("No last battle completion found")
    last_finish = battles[-1]["finish"]
    phases["after_last_battle"] = sum(
        max(0.0, run["updated_at"] - max(max(start, run["started_at"]), last_finish))
        for run in runs
    )
    for battle in battles:
        a = battle.pop("t0")
        if "failed" in battle:
            seconds = battle.pop("failed") - a
            phases["interrupted_battle"] += seconds
            battle["interrupted"] = seconds
            continue
        setup, play, finish = (battle.pop(key) for key in ("setup_end", "play_end", "finish"))
        if not a <= setup <= play <= finish:
            raise ValueError("Invalid setup/play/finish ordering")
        for k, seconds in (("setup", setup-a), ("play", play-setup), ("result", finish-play)):
            battle[k] = seconds
            phases[k] += seconds
    active = sum(s["active"] for s in segments_out)
    phases["outside_battles"] = active - sum(phases.values())
    clocked_active = active + (pre_start if first_seg_clocked_pre_start else 0.0) + tail_overrun
    unclocked = clocked_active - sum(g["total"] for g in groups.values())
    if min(unclocked, phases["outside_battles"]) < -.1:
        raise ValueError("Clock coverage exceeds active time")
    return dict(wall=end-start, active=active, gaps=end-start-active, segments=segments_out,
                phases=phases, battles=battles, exclusive=groups, unclocked=unclocked,
                inclusive=inclusive, counts=counts, deck_retries=deck_retries, item_retries=item_retries,
                landscape=landscape, pre_start=pre_start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first")
    parser.add_argument("last")
    parser.add_argument("--runs", type=Path, default=Path("data/produce/runs"))
    parser.add_argument("--journal", type=Path, help="journalctl -o cat export instead of the local journal")
    args = parser.parse_args()
    runs = segments(args.runs, args.first, args.last)
    if args.journal:
        text = args.journal.read_text()
    else:
        text = subprocess.check_output([
            "journalctl", "--user", "-u", "gk-actions", "-o", "cat", "--since",
            f"@{int(runs[0]['started_at'])}", "--until", f"@{int(runs[-1]['updated_at']) + 4}",
        ], text=True)
    report = analyse(runs, text.splitlines())
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
