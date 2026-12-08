#!/usr/bin/env python3
"""How closely the exam engine matches real battles: replays the road agent's play traces.

    server/.venv/bin/python tools/exam/fidelity.py [--data DIR] [--worst 15] [--trace GLOB] [--rows]

Each `data/road/traces/<idol>-<stage>-<start>.jsonl` (one row per play, docs/architecture.md, アイドルへの道
battles) is replayed in a fresh engine mirror built from `data/road/stages/<idol>-<stage>.json`, with the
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
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import sim  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402
from gk.exam.rulelang import stage_rules  # noqa: E402
from gk.exam.stage import TYPES, _cards, stage_turns, turn_mults  # noqa: E402

# status list name → (engine attribute or buff key, which number to compare); only the statuses the road
# agent reads (road.STATUS_NAMES), so a status missing from the list really is 0
STATUS = {
    "集中": ("focus", "n"), "好印象": ("impression", "n"), "やる気": ("motivation", "n"),
    "好調": ("good", "turns"), "絶好調": ("perfect", "turns"), "全力値": ("fullpower", "n"),
    "消費体力減少": ("tbuff:half_cost", "turns"), "消費体力増加": ("tbuff:double_cost", "turns"),
    "消費体力削減": ("cost_cut", "n"), "不調": ("tbuff:bad", "turns"), "不安": ("tbuff:anxiety", "turns"),
    "低下状態無効": ("debuff_immune", "n"),
    "パラメータ上昇量増加": ("pct:score_boost", "pct"), "パラメータ上昇量減少": ("pct:score_down", "pct"),
    "好印象強化": ("pct:boost_impression", "pct"),
}


def status_value(s: sim.State, key: str) -> float:
    if key.startswith("tbuff:"):
        return s.tbuff.get(key[6:], 0)
    if key.startswith("pct:"):
        return sum(v for v, _ in s.pct.get(key[4:], ()))
    return getattr(s, key)


def read_value(d: dict, which: str) -> int | None:
    v = d.get(which)
    return d.get("n") if v is None else v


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


class Mirror:
    """The engine state kept in step with a trace, as the road agent's mirror does."""

    def __init__(self, config: dict, first_turn: int):
        deck, lib = _cards(config)
        self.rng = random.Random(0)
        st = stage_turns(config)  # {mults: per type, turns: [type]}; old per-turn files too
        mults = turn_mults(st)
        types = [t if t in TYPES else "" for t in st["turns"]]
        self.known = dict(st["mults"])
        self.s = s = sim.new_state(deck, mults, int(config.get("stamina") or 30), self.rng, lib=lib, start=False)
        s.deck, s.hand = list(range(len(deck))), []
        s.turn = first_turn
        events, items, _ = stage_rules(config)
        sim.add_stage(s, events, items, types,
                      extra_draw=int(config.get("extra_draw") or 0), now=first_turn)

    def observe_turn(self, row: dict, turn: int | None = None) -> None:
        """This turn's type and multiplier as the HUD shows them (the schedule read can miss a turn). The
        schedule's % for that type wins over the HUD's (a misread digit), when the schedule has it."""
        s = self.s
        t = (turn or s.turn) - 1
        if row.get("turn") and row.get("turns_left"):
            total = row["turn"] + row["turns_left"] - 1
            if total > s.max_turns:
                s.mults = s.mults + [s.mults[-1]] * (total - s.max_turns)
                if s.turn_types:
                    s.turn_types = s.turn_types + [s.turn_types[-1]] * (total - s.max_turns)
                s.max_turns = total
        mult = self.known.get(row.get("type")) or (row.get("mult") or 0) / 100
        if mult and 0 <= t < len(s.mults):
            s.mults[t] = mult
        if row.get("type") in TYPES:
            while len(s.turn_types) <= t:
                s.turn_types.append("")
            s.turn_types[t] = row["type"]

    def end_turn(self) -> None:
        s = self.s
        sim.end_turn(s, self.rng)
        s.deck += s.hand
        s.hand = []
        s.whim = {}

    def sync_hand(self, names: list[str]) -> list[int]:
        s = self.s
        s.deck += s.hand
        s.hand = []
        out = []
        for n in names:
            piles = (s.deck, s.discard, s.removed, s.held)
            if not any(s.cards[i].name == n for p in piles for i in p):
                # a short read ("シュプレヒコール" for "シュプレヒコール+"): the deck card it starts
                n = next((s.cards[i].name for p in piles for i in p if s.cards[i].name.startswith(n)), n)
            pool = next((p for p in piles if any(s.cards[i].name == n for i in p)), None)
            if pool is None:
                card = s.lib.get(n)
                if card is None:
                    continue
                out.append(sim._new_card(s, card))
                continue
            i = next(i for i in pool if s.cards[i].name == n)
            pool.remove(i)
            out.append(i)
        s.hand = out
        return out

    def sync(self, row: dict, statuses: bool) -> None:
        s = self.s
        hud = row["hud"]
        if hud.get("hp") is not None:
            s.stamina = hud["hp"]
            s.max_stamina = max(s.max_stamina, s.stamina)
        if hud.get("genki") is not None:
            s.genki = hud["genki"]
        if hud.get("score") is not None:
            s.score = hud["score"]
        st = row.get("statuses")
        if not statuses or st is None:
            return
        for name, (key, which) in STATUS.items():
            v = read_value(st[name], which) if name in st else 0
            if v is None:
                continue
            if key.startswith("tbuff:"):
                if v:
                    s.tbuff[key[6:]] = v
                else:
                    s.tbuff.pop(key[6:], None)
            elif key.startswith("pct:"):
                if v:
                    s.pct[key[4:]] = ((v, st[name].get("turns")),)
                else:
                    s.pct.pop(key[4:], None)
            else:
                setattr(s, key, v)
        if "スキルカード使用数追加" in st:
            s.plays_left = 1 + (st["スキルカード使用数追加"].get("n") or 0)


def clean(rows: list[dict], max_hp: int) -> None:
    """Drop HUD reads that cannot be right: a score off the longest non-decreasing run of scores (a score
    never drops, so a misread digit shows up as a dip or a spike), 体力 above the maximum."""
    idx = [i for i, r in enumerate(rows) if r["hud"].get("score") is not None]
    vals = [rows[i]["hud"]["score"] for i in idx]
    best: list[int] = []   # longest non-decreasing subsequence, O(n²) is fine for a battle
    prev = [-1] * len(vals)
    length = [1] * len(vals)
    for j in range(len(vals)):
        for k in range(j):
            if vals[k] <= vals[j] and length[k] + 1 > length[j]:
                length[j], prev[j] = length[k] + 1, k
    if vals:
        j = max(range(len(vals)), key=lambda x: length[x])
        while j >= 0:
            best.append(j)
            j = prev[j]
    keep = {idx[j] for j in best}
    for i in idx:
        if i not in keep:
            rows[i]["hud"]["score"] = None
    for r in rows:
        if r["hud"].get("hp") is not None and not 0 <= r["hud"]["hp"] <= max_hp:
            r["hud"]["hp"] = None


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


def played(row: dict, nxt: dict | None) -> str | None:
    """The card the trace says was played at `row` ("SKIP" for a rest), or None when it stayed in the
    next hand (a missed tap); the next row's `misplay` (the road agent found the tap played another card)
    wins."""
    p = row["play"]
    mis = (nxt or {}).get("misplay")
    if mis and mis.get("meant") == p:   # the road agent saw that the tap played another card
        return mis["played"]
    if p == "SKIP" or nxt is None or nxt["turn"] != row["turn"]:
        return p
    if collections.Counter(nxt["hand"])[p] < collections.Counter(row["hand"])[p]:
        return p
    return None


def answers(row: dict, nxt: dict | None) -> tuple:
    """The popup answers to force on the play at `row` (sim.State.forced; card names, None for none): the
    row's `choices`, or the next row's `misplay` ones when the tap played another card (the same tiles
    named other cards then)."""
    mis = (nxt or {}).get("misplay")
    got = mis.get("choices") if mis and mis.get("meant") == row["play"] and "choices" in mis else row.get("choices")
    return tuple(None if c == "なし" else c for _, c in got or ())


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
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    if not rows:
        return
    stem = path.stem.rsplit("-", 1)[0]
    cfg_path = stages / f"{stem}.json"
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
