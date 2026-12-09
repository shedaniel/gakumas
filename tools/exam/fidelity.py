#!/usr/bin/env python3
"""How closely the exam engine matches real battles: replays the road agent's play traces.

    server/.venv/bin/python tools/exam/fidelity.py [--data DIR] [--worst 15] [--trace GLOB] [--rows]

Each `data/road/traces/<idol>-<stage>-<start>.jsonl` (one row per play, docs/architecture.md, アイドルへの道
battles) is replayed in a fresh engine mirror built from its `<trace>.config.json` snapshot (else `data/road/stages/<idol>-<stage>.json`), with the
current rules: at each row the mirror is synced to what the screen showed (体力, 元気, score, the status
list at a turn's start, the hand, this turn's type and %), the card that was really played is applied,
and the result is compared with the next row's HUD. A play whose next row is in the same turn is a
"play"; one that ends the turn also runs the engine's turn end and next turn start ("turn"), and the
status list read then is compared with the engine's.

The card really played is taken from the hands: the trace's `play` when it left the hand; a play that
left the hand unchanged (a missed tap) is a no-op. Prints per-metric accuracy (exact / within 5%), the
worst mismatches with card texts, and what the engine could not parse in the played cards, items and
events. GK_DATA picks the data directory when --data is not given.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import sim  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402
from gk.exam.traces import (STATUS, Mirror, answers, clean, played, read_value,  # noqa: E402,F401
                            read_rows, snapshot_path, status_value)


@dataclass
class Check:
    kind: str           # play / turn
    trace: str
    turn: int
    card: str
    metric: str         # score / hp / genki / status:<name>
    pred: float
    obs: float
    base: float = 0     # the value before, for a delta (score)
    note: str = ""

    @property
    def exact(self) -> bool:
        return round(self.pred) == round(self.obs)

    @property
    def close(self) -> bool:
        d = abs(self.pred - self.obs)
        return d <= max(1.0, 0.05 * abs(self.obs))

    @property
    def err(self) -> float:
        return abs(self.pred - self.obs) / max(1.0, abs(self.obs))


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)
    unparsed: collections.Counter = field(default_factory=collections.Counter)
    notes: list[str] = field(default_factory=list)
    texts: dict[str, tuple] = field(default_factory=dict)


def same_hud(a: dict, b: dict) -> bool:
    """Both reads show the same 体力 and score (and 元気 when both read it)."""
    if any(a.get(k) is None or b.get(k) is None for k in ("hp", "score")):
        return False
    return all(a.get(k) is None or b.get(k) is None or a[k] == b[k] for k in ("hp", "genki", "score"))


def agreement(s: sim.State, row: dict) -> int:
    """How many of the row's reads (HUD, statuses) the engine state matches."""
    hud = row["hud"]
    n = sum(hud.get(k) is not None and hud[k] == v for k, v in (("score", s.score), ("hp", s.stamina), ("genki", s.genki)))
    st = row.get("statuses")
    if st is not None:
        for name, (key, which) in STATUS.items():
            obs = read_value(st[name], which) if name in st else 0
            n += obs is not None and obs == status_value(s, key)
    return n


def card_text(s: sim.State, name: str) -> tuple:
    c = next((c for c in s.cards if c.name == name), None) or s.lib.get(name)
    return (c.lines, c.unknown) if c else ((), ())


def compare_hud(rep: Report, kind: str, trace: str, turn: int, card: str, s: sim.State, base: dict, obs: dict,
                note: str = "") -> None:
    if obs.get("score") is not None and base.get("score") is not None:
        rep.checks.append(Check(kind, trace, turn, card, "score", s.score - base["score"], obs["score"] - base["score"],
                                base["score"], note))
    if obs.get("hp") is not None:
        rep.checks.append(Check(kind, trace, turn, card, "hp", s.stamina, obs["hp"], note=note))
    if obs.get("genki") is not None:
        rep.checks.append(Check(kind, trace, turn, card, "genki", s.genki, obs["genki"], note=note))


def compare_status(rep: Report, trace: str, turn: int, card: str, s: sim.State, st: dict) -> None:
    for name, (key, which) in STATUS.items():
        obs = read_value(st[name], which) if name in st else 0
        if obs is None:
            continue
        pred = status_value(s, key)
        if pred or obs:
            rep.checks.append(Check("turn", trace, turn, card, "status:" + name, pred, obs))


def replay(path: Path, stages: Path, rep: Report, reference: bool = False) -> None:
    rows = read_rows(path)   # play rows only: resume / final marks left out
    if not rows:
        return
    stem = path.stem.rsplit("-", 1)[0]
    cfg_path = snapshot_path(path) if snapshot_path(path).is_file() else stages / f"{stem}.json"
    if not cfg_path.exists():
        rep.notes.append(f"{path.name}: no stage config {cfg_path.name}")
        return
    config = json.loads(cfg_path.read_text())
    if reference:   # master data's events in place of the read (a check; the live agent never has them)
        from gk.exam.master import with_reference

        config = with_reference(config)
    config = compile_stage(config)   # always with the current parser
    clean(rows, max(int(config.get("stamina") or 30), max((r["hud"].get("hp") or 0 for r in rows[:1]), default=0)))
    m = Mirror(config, rows[0]["turn"])
    s = m.s
    for part in config["rules"]["partial"]:
        rep.unparsed[f"item/event: {part}"] += 1
    pending = None   # (base hud, card, turn) of the play that ended the last turn
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        new_turn = row["turn"] != s.turn or i == 0
        if row["turn"] > s.turn:
            m.observe_turn(row, row["turn"])   # before its start runs (ビジュアルターンなら、ターン開始時…)
            steps = row["turn"] - s.turn
            alt = pending[3].copy() if pending and pending[1] != "SKIP" else None
            for _ in range(steps):
                m.end_turn()
            if alt is not None:
                # the same turn end without the last play: when that fits the screen better, the tap missed
                # and the turn ended anyway
                main_s = m.s
                m.s = alt
                for _ in range(steps):
                    m.end_turn()
                if agreement(alt, row) > agreement(main_s, row):
                    rep.notes.append(f"{path.name} T{pending[2]}: {pending[1]} did not land (the next turn fits the "
                                     f"engine without it), not compared")
                    s = m.s
                    pending = None
                else:
                    m.s = s = main_s
            if pending:
                base, card, turn, _ = pending
                compare_hud(rep, "turn", path.name, turn, card, s, base, row["hud"])
                if row.get("statuses") is not None:
                    compare_status(rep, path.name, turn, card, s, row["statuses"])
            s.plays_left = 1
        pending = None
        m.observe_turn(row)
        m.sync(row, statuses=new_turn)
        hand = m.sync_hand(row["hand"])
        s.turn_over = s.done = False
        s.plays_left = max(1, s.plays_left)
        p = played(row, nxt)
        if p is None:
            rep.notes.append(f"{path.name} T{row['turn']}: {row['play']} stayed in hand (missed tap), skipped")
            continue
        if p == "SKIP":
            act = sim.REST
        else:
            act = next((x for x in hand if s.cards[x].name == p), None)
            if act is None:   # a short read of the name, as sync_hand matched it
                act = next((x for x in hand if s.cards[x].name.startswith(p)), None)
                p = s.cards[act].name if act is not None else p
            if act is None:
                rep.notes.append(f"{path.name} T{row['turn']}: {p} not in the synced hand")
                continue
            if not sim.playable(s, act):
                rep.notes.append(f"{path.name} T{row['turn']}: engine says {p} is not playable")
            for ln in s.cards[act].unknown:
                rep.unparsed[f"{p}: {ln}"] += 1
            rep.texts[p] = card_text(s, p)
        # deltas are only compared from a value the screen showed
        base = dict(score=s.score if row["hud"].get("score") is not None else None, hp=s.stamina, genki=s.genki)
        before = s.copy()
        s.forced = answers(row, nxt)
        sim.apply(s, act, m.rng)
        s.forced = ()
        if nxt is None:
            break
        if (nxt["turn"] == row["turn"] and same_hud(row["hud"], nxt["hud"])
                and (s.stamina, s.score) != (before.stamina, before.score)):
            # the hand read lost the card (a selected card rises out of the label row) but nothing changed
            rep.notes.append(f"{path.name} T{row['turn']}: {p} changed nothing on screen (missed tap), undone")
            m.s = s = before
            continue
        if nxt["turn"] == row["turn"]:
            if s.turn_over:
                rep.notes.append(f"{path.name} T{row['turn']}: engine ended the turn after {p}, the game did not")
                s.turn_over = False
                s.plays_left = 1
            compare_hud(rep, "play", path.name, row["turn"], p, s, base, nxt["hud"])
        else:
            if not s.turn_over:
                rep.notes.append(f"{path.name} T{row['turn']}: the game ended the turn after {p}, the engine had "
                                 f"{s.plays_left} plays left")
            pending = (base, p, row["turn"], before)


def pct(a: int, b: int) -> str:
    return f"{a}/{b} = {100 * a / b:.0f}%" if b else "–"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--trace", default="*", help="glob over trace file names")
    ap.add_argument("--worst", type=int, default=15)
    ap.add_argument("--rows", action="store_true", help="print every check")
    ap.add_argument("--reference", action="store_true",
                    help="use each stage's master data events (its `reference` block) instead of the read")
    a = ap.parse_args()
    data = Path(a.data)
    os.environ.setdefault("GK_DATA", str(data))
    rep = Report()
    files = sorted(p for p in (data / "road" / "traces").glob("*.jsonl") if fnmatch.fnmatch(p.name, a.trace))
    for p in files:
        replay(p, data / "road" / "stages", rep, a.reference)
    print(f"{len(files)} traces")
    by = collections.defaultdict(list)
    for c in rep.checks:
        group = "status" if c.metric.startswith("status:") else c.metric
        by[(c.kind, group)].append(c)
    for (kind, metric), cs in sorted(by.items()):
        print(f"  {kind:5} {metric:7} exact {pct(sum(c.exact for c in cs), len(cs)):>16}   "
              f"within 5% {pct(sum(c.close for c in cs), len(cs)):>16}")
    st = collections.defaultdict(list)
    for c in rep.checks:
        if c.metric.startswith("status:"):
            st[c.metric[7:]].append(c)
    if st:
        print("  statuses at turn start: " + ", ".join(f"{k} {sum(c.exact for c in v)}/{len(v)}" for k, v in st.items()))
    if a.rows:
        for c in rep.checks:
            print(f"    {c.kind} {c.trace} T{c.turn} {c.card} {c.metric}: engine {c.pred} game {c.obs}")
    bad = sorted((c for c in rep.checks if not c.exact), key=lambda c: -c.err)
    if bad:
        print(f"\nworst {min(a.worst, len(bad))} of {len(bad)} mismatches:")
        for c in bad[:a.worst]:
            lines = rep.texts.get(c.card, ((), ()))[0]
            print(f"  {c.kind} {c.trace} T{c.turn} {c.card} {c.metric}: engine {c.pred:g} game {c.obs:g}"
                  f" ({c.pred - c.obs:+g}) | {' / '.join(lines)}")
    if rep.unparsed:
        print("\nunparsed (played cards, items, events):")
        for k, n in rep.unparsed.most_common():
            print(f"  {n:3}× {k}")
    if rep.notes:
        print("\nnotes:")
        for n in rep.notes:
            print("  " + n)


if __name__ == "__main__":
    main()
