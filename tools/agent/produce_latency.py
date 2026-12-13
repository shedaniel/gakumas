"""Offline controller latency ledger. No display, live input, network or service reads."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"server"), str(ROOT/"server/tests/agent"), str(Path(__file__).parent)]
from produce_time import analyse, segments
from stage_time import parse, timing_fields


def model(report, target=1800.0):
    """Vary disjoint Clock counters only. Never add inclusive settlement or background work."""
    if not math.isfinite(target) or target <= 0:
        raise ValueError("target must be positive")
    active = report["active"]
    if abs(sum(report["phases"].values())-active) > .1:
        raise ValueError("inconsistent phase boundaries")
    buckets = sum((Counter(v) for v in report["exclusive"].values()), Counter())
    reads = buckets["scene"] + buckets["ocr"]
    search = report["exclusive"]["play"].get("think", 0.)
    if not 0 < reads <= active - search or abs(active - buckets["total"] - report["unclocked"]) > .1:
        raise ValueError("missing or overlapping counters")
    battles = []
    for row in report["battles"]:
        battles.append({k: row[k] for k in ("start","kind","moves","interrupted","setup","play","result","search")
                        if k in row})
    moves = sum(r["moves"] for r in battles)
    # Full, foreground use of each nominal budget is deliberately pessimistic.
    # Keep recorded search in all OCR scenarios and all other costs in thinking scenarios.
    return dict(wall=report["wall"], gaps=report["gaps"], active=active, phases=report["phases"],
                battles=battles, moves=moves, measured_search=search, unclocked=report["unclocked"],
                full_budget_stress={str(s):active-search+moves*s for s in (.5,1.,2.)},
                no_foreground_search=active-search,
                reads={k:buckets[k] for k in ("scene","scene#","ocr","ocr#")},
                read_reduction={str(p):active-reads*p/100 for p in (25,50,75,90,100)},
                target=target, required_read_reduction=max(0.,(active-target)/reads))


def battle_budget(report, lines, trace_dir):
    """Bind each actual foreground timing to its own observed play, once.

    These runs used the old 'final' label at midterm and concatenated traces
    across battles. Use the recorded order verified in produce-timing-review.
    """
    steps, budgets = [], []
    from datetime import datetime
    for t, _, message in parse(lines):
        if m := re.search(r"produce-play: handing off .*?think=([\d.]+)s",message):
            budgets.append(float(m[1]))
        if m := re.match(r"timing T(\d+) (.+?): total (.*)",message):
            steps.append((t,int(m[1]),m[2],timing_fields("total "+m[3])))
    actions = []
    for stamp in (1797064890,1797066028,1797067443):
        path, = trace_dir.glob(f"*Agitato*-{stamp}.jsonl")
        actions.extend(row for row in map(json.loads,path.read_text().splitlines()) if "play" in row)
    actions.sort(key=lambda r:r["t"])
    offset = 0
    if len(actions) != report["moves"] or len(steps) != len(actions):
        raise ValueError("archived move and clock counts disagree")
    for week, b, budget in zip((4,7,10,10,12,14,16,18),report["battles"],budgets,strict=True):
        b["week"] = week
        b["logged_kind"] = b.pop("kind")
        b["kind"] = "midterm" if week == 10 else b["logged_kind"]
        rows = []
        for _ in range(b["moves"]):
            a = actions[offset]
            t, turn, play, fields = steps[offset]
            if abs(a["t"]-t) > .1 or (turn,play) != (a["turn"],a["play"]):
                raise ValueError(f"unmatched trace at {datetime.fromtimestamp(t)}")
            rows.append(dict(turn=turn, seconds=fields["total"], search=fields.get("think",0.),
                             move="skip" if play=="SKIP" else "drink" if play.startswith("drink:") else "card"))
            offset += 1
        if abs(sum(r["search"] for r in rows)-b["search"]) > .01:
            raise ValueError("search timing boundary mismatch")
        b["logged_play_totals"] = sum(r["seconds"] for r in rows)
        b["moves_by_type"] = dict(Counter(r["move"] for r in rows))
        b["max_move"] = max((r["seconds"] for r in rows),default=0.)
        b["nominal_search_budget"] = budget*len(rows)
        b["seconds_per_move"] = budget
    if offset != len(actions):
        raise ValueError("untimed trace rows")
    return offset


def repeated_attempts(lines):
    """Independent second campaign, including resumption and repeated scans."""
    seq = [json.loads(line.split("INFO read_piles: ",1)[1])
           for line in lines if "INFO read_piles: {" in line]
    return dict(passes=len(seq), pages=sum(r["pages"] for r in seq),
                complete=sum(r["complete"] for r in seq))


def replay_controller():
    """Count real guarded route interactions. Virtual delivery dates never become latency data."""
    import pytest
    import test_campaign_replay as route
    from gk.agent.reader import Reader
    counts = Counter()

    class Measured(route.Route):
        async def read(self):
            counts["delivered"] += 1
            return await super().read()

        async def sleep(self, seconds):
            counts["requested_sleep"] += seconds
            return await super().sleep(seconds)

        async def scene(self, *args, **kwargs):
            result = await super().scene(*args, **kwargs)
            counts["accepted"] += 1
            return result

    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(route, "Route", Measured)
        start = time.perf_counter()
        route.test_sparse_campaign(Path(folder), monkeypatch, Reader(url=""), "clean")
        counts["offline_wall_with_fixture_loading"] = time.perf_counter()-start
        path, = (Path(folder)/"produce/runs").glob("*.json")
        saved = json.loads(path.read_text())
        counts["taps"] = sum(row["decision"]=="allow" for row in saved["guard_audit"])
        counts["weeks"] = len(set(row["week"] for row in saved["history"]))
        counts["history"] = len(saved["history"])
    # Battle execution is stubbed in the sparse route. Run the actual five
    # archived timeout recoveries independently through the next observed effect.
    import test_timeout_journey as battle
    start = time.perf_counter()
    for case in battle.CASES:
        with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as monkeypatch:
            battle.test_five_timeouts_to_recorded_action_and_visible_effect(monkeypatch,Path(folder),*case)
            counts["separate_timeout_recoveries"] += 1
    counts["timeout_replay_wall"] = time.perf_counter()-start
    return dict(counts)


def inventory_pages(reviews):
    from gk.agent import road
    for path in sorted(reviews.glob("20261212-*.json")):
        page = json.loads(path.read_text()).get("payload", {})
        elements = page.get("elements", [])
        if any("所持スキル" in (e.get("text") or "") for e in elements):
            yield [dict(text=e["text"],box=tuple(v*s for v,s in zip(e["box"],(road.W,road.H,road.W,road.H))))
                   for e in elements if e.get("text")]


def replay_parser(reviews):
    """Replay individual page parses. Distinct inventory snapshots are never merged."""
    import latency_reference as baseline
    from gk.agent import road
    names = sorted(road.load_cards())
    pages = list(inventory_pages(reviews))
    if not pages or not names:
        raise ValueError("missing archive or card catalogue")

    def measure():
        start, cpu = time.perf_counter(), time.thread_time()
        outputs = [road.page_entries(page, names) for page in pages]
        return outputs, time.perf_counter()-start, time.thread_time()-cpu

    with patch.multiple(road, best_name=baseline.best_name, _split_wide_entry=baseline._split_wide_entry):
        old, before, before_cpu = measure()
    road._catalogue_keys.cache_clear()
    new, after, after_cpu = measure()
    if old != new:
        raise ValueError("inventory outputs differ")
    return dict(pages=len(pages), entries=sum(map(len,new)), catalogue=len(names),
                before=before, after=after, reduction=1-after/before,
                before_cpu=before_cpu, after_cpu=after_cpu, cpu_reduction=1-after_cpu/before_cpu)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", required=True, type=Path, help="first Agitato gk-actions cat export")
    parser.add_argument("--second-journal", type=Path, help="second campaign only, cat export")

    parser.add_argument("--route", action="store_true")
    parser.add_argument("--parser", action="store_true")
    args = parser.parse_args()
    from gk.config import CONFIG
    base = CONFIG.data/"produce"
    runs = segments(base/"runs","20261212-082537","20261212-092213")
    lines = args.journal.read_text().splitlines()
    report = model(analyse(runs, lines))
    report["matched_moves"] = battle_budget(report, lines, CONFIG.data/"road/traces")
    if args.second_journal:
        report["second_attempts"] = repeated_attempts(args.second_journal.read_text().splitlines())
    if args.route:
        report["sparse_control"] = replay_controller()
    if args.parser:
        report["inventory_replay"] = replay_parser(base/"reviews")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
