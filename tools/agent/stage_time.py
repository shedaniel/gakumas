#!/usr/bin/env python3
"""Where a road stage's wall-clock goes, from the gk-actions journal.

  journalctl --user -u gk-actions --since -6h -o cat | python3 tools/agent/stage_time.py
  python3 tools/agent/stage_time.py --since -6h          # runs journalctl itself
  python3 tools/agent/stage_time.py --since -6h --plays  # one row per play too

Each battle splits into phases by the run's step lines: navigation (run start or the last result to the
setup), memory forming (リセット → 「memory set #k」), setup events, battle setup (挑戦する → the first play line:
loading, 所持スキルカード, the schedule, the first statuses), plays (a 「T<n> hp …」 line to the next one in the
same turn), turn changes (to the next turn's first line; split by whether the status list was read), and the
result (the last play to 「ranking:」). The gk.road 「timing …」 lines (gk/agent/timing.py, from 2026-12-10)
add the exclusive time per kind (ocr, scene, sleep, think, tap, still, other) and the inclusive phases
(settle, landed, statuses, choice) of every play. Its 「ahead: …」 and 「statuses T…」 lines (from 2026-12-10) count the
searches ahead used and dropped, the turn-change guesses that held, and the status lists that changed the mirror;
「second read T…」 (gk.road), 「the tap at x … lifted …」, 「the tap played …」 and 「retire: …」 (steps, from the
third pass) count the turn changes whose second read differed, the selected-card checks, misplays and retires.
docs/architecture.md, Battle timing.
"""
from __future__ import annotations

import argparse
import itertools
import re
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import datetime

STAMP = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (gk\.\w+) (\w+) (.*)")
STEP = re.compile(r"run (\d+) ([\w-]+): (.*)")
PLAY = re.compile(r"T(\d+) hp ")
TIMING = re.compile(r"timing (T(\d+) [^:]*|before the battle|battle setup): (.*)")


def parse(lines):
    """(t, logger, text) for every line with a Python log stamp."""
    for line in lines:
        m = STAMP.search(line)
        if m:
            t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S,%f").timestamp()
            yield t, m.group(2), m.group(4)


def timing_fields(text: str) -> dict[str, float]:
    """`total 7.12 ocr 1.20/6 sleep 2.50/4 | settle 3.1` → {"total": 7.12, "ocr": 1.2, "ocr#": 6, …}."""
    out = {}
    for k, v, n in re.findall(r"(\w+) ([\d.]+)(?:/(\d+))?", text):
        out[k] = float(v)
        if n:
            out[k + "#"] = int(n)
    return out


class Battle:
    def __init__(self, t0: float, label: str):
        self.label = label
        self.t0 = t0
        self.marks: dict[str, float] = {}
        self.plays: list[tuple[float, int, str]] = []  # (t, turn, text)
        self.status_turns: set[int] = set()
        self.timings: list[tuple[str, dict]] = []
        self.end: float | None = None
        self.memform: list[float] = []  # each memory commit's time
        self.ahead = ""
        self.dry: dict[str, int] = defaultdict(int)
        self.lists: dict[str, int] = defaultdict(int)
        self.second: dict[str, int] = defaultdict(int)  # turn changes: the second read as the first, or not
        self.checks: dict[str, int] = defaultdict(int)  # wrong lifts, misplays followed, retires

    def phases(self) -> dict[str, float]:
        m, out = self.marks, {}
        start = m.get("start", self.t0)
        form0 = m.get("reset") or m.get("ranking")
        battle = m.get("battle")
        first = self.plays[0][0] if self.plays else None
        if form0:
            out["navigation"] = form0 - start
            if m.get("formed"):
                out["memory forming"] = m["formed"] - form0
        elif battle:
            out["navigation"] = (m.get("events0") or battle) - start
        if m.get("events0") and m.get("events1"):
            out["setup events"] = m["events1"] - m["events0"]
        if battle and first:
            out["battle setup"] = first - battle
        if self.plays and self.end:
            out["plays+turns"] = self.end - first
        return out

    def intervals(self) -> tuple[list[float], list[float], list[float]]:
        """Seconds per play within a turn, per turn change with a status read, and without."""
        same, read, skip = [], [], []
        pts = self.plays + ([(self.end, 10 ** 6, "")] if self.end else [])
        for (t, turn, _), (t2, turn2, _) in itertools.pairwise(pts):
            if turn2 == turn:
                same.append(t2 - t)
            elif turn2 < 10 ** 6:
                (read if turn2 in self.status_turns else skip).append(t2 - t)
        return same, read, skip


def battles(rows) -> list[Battle]:
    out: list[Battle] = []
    cur: Battle | None = None
    start: float | None = None
    for t, logger, text in rows:
        if logger == "gk.road":
            m = TIMING.match(text)
            if m and cur:
                cur.timings.append((m.group(1), timing_fields(m.group(3))))
            elif cur and (m := re.match(r"ahead: T\d+ turn change without the list: the guess (\w+)", text)):
                cur.dry[m.group(1)] += 1
            elif cur and re.match(r"statuses T\d+: ", text):
                cur.lists["as the mirror" if text.endswith("as the mirror") else "changed it"] += 1
            elif cur and (m := re.match(r"second read T\d+( \(no list\))?: (.*)", text)):
                cur.second[("no list, " if m.group(1) else "list, ") + ("same" if m.group(2) == "as the first"
                                                                        else "changed")] += 1
            continue
        s = STEP.match(text)
        if not s or not s.group(2).startswith("road"):
            continue
        msg = s.group(3)
        if msg.startswith("start "):
            start = t
            continue
        if (cur is None or cur.end is not None) and (
                "empty the memories" in msg or "ranking the memory sets" in msg or "setup events:" in msg
                or "start stage" in msg or PLAY.match(msg)):
            cur = Battle(start or t, "")
            out.append(cur)
            cur.marks["start"] = start or t
            start = None
        if cur is None:
            continue
        mk = cur.marks
        if "ranking the memory sets" in msg:
            mk.setdefault("ranking", t)
        elif "empty the memories" in msg:
            mk.setdefault("reset", t)
        elif "決定」 · " in msg and "#" in msg:
            cur.memform.append(t)
        elif msg.startswith("memory set #"):
            mk["formed"] = t
        elif msg.startswith("setup events:") and "icons at" in msg:
            mk.setdefault("events0", t)
        elif msg.startswith("setup events read"):
            mk["events1"] = t
        elif "start stage" in msg:
            mk["battle"] = t
            cur.label = msg.split("start ")[-1]
        elif m := re.match(r"fast: statuses read at T(\d+)", msg):
            cur.status_turns.add(int(m.group(1)))
        elif m := PLAY.match(msg):
            cur.plays.append((t, int(m.group(1)), msg))
        elif msg.startswith("searched ahead:"):
            cur.ahead = msg.split(": ", 1)[1]
        elif re.match(r"the tap at x \d+ lifted ", msg):
            cur.checks["wrong lift, found" if " is at x " in msg else "wrong lift, re-read"] += 1
        elif msg.startswith("the tap played "):
            cur.checks["misplay followed"] += 1
        elif msg.startswith("retire: "):
            cur.checks["retired"] += 1
            cur.end = t
            start = t
        elif msg.startswith("ranking:"):
            cur.end = t
            start = t  # the next try's navigation starts here
        elif "the game exited" in msg or msg.startswith("failed"):
            cur.end = cur.end or t
    return [b for b in out if b.plays]


def fmt(xs: list[float]) -> str:
    if not xs:
        return "-"
    return f"n {len(xs):3d}  mean {statistics.mean(xs):5.1f}  median {statistics.median(xs):5.1f}  sum {sum(xs):6.0f}"


def report(bs: list[Battle], per_play: bool) -> None:
    allsame, allread, allskip = [], [], []
    for b in bs:
        same, read, skip = b.intervals()
        allsame += same
        allread += read
        allskip += skip
        when = datetime.fromtimestamp(b.t0).strftime("%m-%d %H:%M")
        print(f"\n== {when} {b.label or '(resumed)'}: {len(b.plays)} plays, {len({p[1] for p in b.plays})} turns")
        for k, v in b.phases().items():
            print(f"  {k:<16} {v:7.1f} s")
        if len(b.memform) > 1:
            gaps = [y - x for x, y in itertools.pairwise(b.memform)]
            print(f"  memory commits   {len(b.memform)}, {statistics.mean(gaps):.1f} s apart")
        print(f"  play             {fmt(same)}")
        print(f"  turn, statuses   {fmt(read)}")
        print(f"  turn, no read    {fmt(skip)}")
        if b.ahead:
            print(f"  searched ahead   {b.ahead}")
        if b.dry:
            print("  turn, no read: guess " + ", ".join(f"{k} {v}" for k, v in sorted(b.dry.items())))
        if b.lists:
            print("  status lists     " + ", ".join(f"{k} {v}" for k, v in sorted(b.lists.items())))
        if b.second:
            print("  second read      " + ", ".join(f"{k} {v}" for k, v in sorted(b.second.items())))
        if b.checks:
            print("  checks           " + ", ".join(f"{k} {v}" for k, v in sorted(b.checks.items())))
        if b.timings:
            tot: dict[str, float] = defaultdict(float)
            plays = [f for what, f in b.timings if what.startswith("T")]
            for f in plays:
                for k, v in f.items():
                    tot[k] += v
            if plays:
                print("  per play (timing lines, mean s): " + "  ".join(
                    f"{k} {v / len(plays):.2f}" for k, v in sorted(tot.items(), key=lambda kv: -kv[1])
                    if not k.endswith("#")))
            for what, f in b.timings:
                if not what.startswith("T"):
                    print(f"  {what}: " + "  ".join(f"{k} {v:.1f}" for k, v in f.items() if not k.endswith("#")))
        if per_play:
            for (t, turn, msg), (t2, *_) in zip(b.plays, b.plays[1:] + [(b.end or b.plays[-1][0], 0, "")]):
                print(f"    {datetime.fromtimestamp(t).strftime('%H:%M:%S')} +{t2 - t:5.1f}  {msg[:70]}")
    if len(bs) > 1:
        print(f"\n== all {len(bs)} battles")
        print(f"  play             {fmt(allsame)}")
        print(f"  turn, statuses   {fmt(allread)}")
        print(f"  turn, no read    {fmt(allskip)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", help="run journalctl --user -u gk-actions --since SINCE instead of reading stdin")
    ap.add_argument("--plays", action="store_true", help="one row per play")
    a = ap.parse_args()
    if a.since:
        text = subprocess.run(["journalctl", "--user", "-u", "gk-actions", "--since", a.since, "-o", "cat",
                               "--no-pager"], check=False, capture_output=True, text=True, timeout=120).stdout.splitlines()
    else:
        text = sys.stdin
    report(battles(parse(text)), a.plays)


if __name__ == "__main__":
    main()
