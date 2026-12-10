"""アイドルへの道 deals: the draw order a stage gives a deck, which is the same on every try.

The game shuffles with a fixed seed per (idol, stage, deck): the same memory set on the same stage draws the
same cards in the same order on every try, whatever is played, up to the first reshuffle (docs/architecture.md,
Fixed deals). This module reads that order off battle traces, keeps it per stage, and puts it under the search:

    order, missing = pile_draws(rows, deck)        # one trace: the initial pile's draws (None = a card not read)
    order = merge([o1, o2, ...], deck)             # tries of one deal → one order, misreads filled in
    rec = record(root, idol, stage, trace_path)    # add a trace to $GK_DATA/road/deals/<idol>-<stage>.json
    known = Known(order, deck_size)                # in the mirror: align(state) after each hand sync
    play = explore(stats, prefix, tried, target)   # retry: an equivalent play this deal has not tried yet

The file holds, per deal key (the memory set's key, else the deck's), the merged `order`, the deck and each
try: its play sequence [[turn, card], ...], final score, rank and result.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import time
from pathlib import Path

from . import sim
from .stage import _cards
from .traces import fold, final_mark, played, read_file, snapshot_path

DRAW = sim.DRAW_PER_TURN


def set_key(key: str) -> str:
    """A memory set's key in one spelling: the Main, then the Subs sorted (the ranker lists them in any order)."""
    parts = [x.strip() for x in key.split(" + ") if x.strip()]
    return " + ".join(parts[:1] + sorted(parts[1:]))


def deal_key(memset: str | None, deck: list[str] | None) -> str:
    """The key a deal is filed under: the memory set formed (road-clear), else the deck read in battle."""
    if memset:
        return "set:" + set_key(memset)
    return "deck:" + hashlib.md5("|".join(sorted(fold(n) for n in deck or ())).encode()).hexdigest()[:10]


def _counts(deck: list[str]) -> collections.Counter:
    return collections.Counter(fold(n) for n in deck)


def pile_draws(rows: list[dict], deck: list[str], extra_draw: int = 0) -> list[str | None]:
    """The initial draw pile's cards in the order one trace drew them, up to the reshuffle (None: a card drawn
    but not read). A turn's draws are its first hand (cards left from the turn before are not kept: the hand is
    discarded at turn end), a later read in the turn adds the cards that came on its right (a draw effect).
    A hand read short of the turn's draw count (3 + 応援) holds a None at its end for the card it missed. A card
    the deck does not hold is kept when a turn drew it (a trouble card the stage put in the pile) and skipped
    when a later read added it (made in battle). Stops at a partial read, a turn not following on, a
    card drawn more often than the deck holds it, or when the pile is used up."""
    want = _counts(deck)
    size = sum(want.values())
    seen: collections.Counter = collections.Counter()
    out: list[str | None] = []
    prev = None
    for i, r in enumerate(rows):
        hand = [fold(n) for n in r.get("hand") or []]
        if r.get("hand_partial"):
            break
        if prev is None:
            if r.get("turn") != 1:
                break
            new = hand
            short = max(0, DRAW + extra_draw - len(hand))
        elif r["turn"] == prev["turn"]:
            left = collections.Counter(fold(n) for n in prev["hand"])
            p = played(prev, r)
            if p and p != "SKIP":
                left[fold(p)] -= 1
            extra = collections.Counter(hand) - left
            new = [n for n in hand if extra[n] > 0 and not extra.subtract([n])]
            short = 0
        elif r["turn"] == prev["turn"] + 1:
            new = hand
            short = max(0, DRAW + extra_draw - len(hand))
        else:
            break
        start = prev is None or r["turn"] != prev["turn"]
        prev = r
        stop = False
        for n in new:
            if n not in want:
                if start:   # in the pile but not in the deck read: a trouble card the stage put in (眠気)
                    out.append(n)
                    size += 1
                continue    # a card the battle made
            if seen[n] >= want[n] or len(out) >= size:
                stop = True
                break
            seen[n] += 1
            out.append(n)
        if stop:
            break
        out.extend([None] * min(short, size - len(out)))
        if len(out) >= size:
            break
    while out and out[-1] is None:
        out.pop()
    return out


SLACK = 2   # reshuffles(): cards the order may hold beyond the real pile


def reshuffles(rows: list[dict], order: list[str], once: set[str] = frozenset()) -> list[dict]:
    """Each reshuffle one trace went through: [{turn, src, got}], `src` the discard pile in the order it filled
    (each play as it was played, a `once` card to 除外 instead, then the hand left at turn end, in screen order)
    and `got` the cards then drawn from the new pile, in order, up to the next reshuffle or the trace's end.
    `order` is the deal's initial pile. A reshuffle is when the pile is empty, or, with at most SLACK cards
    left, a turn draws a card the pile no longer holds but the discard does (the order held a card the pile
    did not: a misread). A drawn card in
    neither is one the battle made. Approximate: holds, moves and made cards are not followed, and a read that
    missed a card leaves it out of `got`. Data for the reshuffle study (docs/architecture.md, Fixed deals)."""
    pile, discard, hand, out, cur, prev = [fold(n) for n in order], [], [], [], None, None
    for i, r in enumerate(rows):
        if r.get("hand_partial") or (prev is None and r.get("turn") != 1):
            break
        names = [fold(n) for n in r.get("hand") or []]
        if prev is None or r["turn"] != prev["turn"]:
            if prev is not None:
                if r["turn"] != prev["turn"] + 1:
                    break
                discard += hand
                hand = []
            new = names
        else:
            extra = collections.Counter(names) - collections.Counter(hand)
            new = [n for n in names if extra[n] > 0 and not extra.subtract([n])]
        for n in new:
            if not pile or (n not in pile and n in discard and len(pile) <= SLACK):
                cur = {"turn": r["turn"], "src": list(discard), "got": []}
                out.append(cur)
                pile, discard = list(discard), []
            if n in pile:
                pile.remove(n)
                if cur is not None:
                    cur["got"].append(n)
            hand.append(n)
        p = played(r, rows[i + 1] if i + 1 < len(rows) else None)
        if p and p != "SKIP" and fold(p) in hand:
            hand.remove(fold(p))
            if fold(p) not in once:
                discard.append(fold(p))
        prev = r
    return out


def permutation(src: list[str], got: list[str]) -> list[int] | None:
    """Positions: got[k] = src[perm[k]] (a repeated name takes its first unused copy); None when `got` holds a
    card `src` has not."""
    free = list(range(len(src)))
    perm = []
    for n in got:
        j = next((j for j in free if src[j] == n), None)
        if j is None:
            return None
        free.remove(j)
        perm.append(j)
    return perm


def predict_reshuffle(tries: list[dict], k: int, src: list[str], same_pile: bool = False) -> list[str] | None:
    """The `k`-th reshuffle's draws for a discard pile `src` (in discard order), from another try of the same
    deal. A try whose k-th pile was the same list gives its draws (same pile, same order: seen in every case).
    Else, unless `same_pile`, a try whose k-th pile had the same size gives its position permutation applied to
    `src` (the hypothesis that the shuffle permutes pile positions with the deal's fixed random stream; one
    pair supports it, docs/architecture.md, Fixed deals). None when no try fits."""
    rs = [t["reshuffles"][k] for t in tries if len(t.get("reshuffles") or []) > k]
    for r in rs:
        if r["src"] == src and r["got"]:
            return list(r["got"])
    if same_pile:
        return None
    for r in rs:
        if len(r["src"]) == len(src):
            perm = permutation(r["src"], r["got"])
            if perm is not None:
                return [src[j] for j in perm]
    return None


def _merge2(a: list[str], b: list[tuple[int, str]]) -> list[str]:
    """`a` (a merged order) and `b` (one try's (position, card)): their longest common subsequence kept, the
    rest inserted between it, by position."""
    bn = [n for _, n in b]
    la, lb = len(a), len(bn)
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la - 1, -1, -1):
        for j in range(lb - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == bn[j] else max(dp[i + 1][j], dp[i][j + 1])
    out: list[str] = []
    i = j = 0
    while i < la or j < lb:
        if i < la and j < lb and a[i] == bn[j]:
            out.append(a[i])
            i, j = i + 1, j + 1
        elif j >= lb or (i < la and (dp[i + 1][j] > dp[i][j + 1] or (dp[i + 1][j] == dp[i][j + 1] and i <= b[j][0]))):
            out.append(a[i])
            i += 1
        else:
            out.append(bn[j])
            j += 1
    return out


def merge(orders: list[list[str | None]], deck: list[str]) -> list[str]:
    """One draw order from several tries of the same deal: each try's read cards (None dropped) merged on
    their longest common subsequence, so a card one read missed comes from another; capped at the deck's
    count of each card."""
    want = _counts(deck)
    out: list[str] = []
    for o in sorted(orders, key=lambda o: -sum(x is not None for x in o)):
        out = _merge2(out, [(i, n) for i, n in enumerate(o) if n is not None])
    seen: collections.Counter = collections.Counter()
    capped = []
    for n in out:
        if n not in want or seen[n] < want[n]:   # a trouble card the stage put in has no count to cap at
            seen[n] += 1
            capped.append(n)
    return capped


def play_sequence(rows: list[dict]) -> list[list]:
    """[[turn, card], ...]: what each read row played (traces.played; a tap that did not land is left out)."""
    out = []
    for i, r in enumerate(rows):
        p = played(r, rows[i + 1] if i + 1 < len(rows) else None)
        if p:
            out.append([r["turn"], fold(p)])
    return out


# ───────────────────────────── the per-stage file ─────────────────────────────

def path(root: Path, idol: str, stage) -> Path:
    return root / f"{idol}-{stage}.json"


def load(root: Path, idol: str, stage) -> dict:
    p = path(root, idol, stage)
    return json.loads(p.read_text()) if p.is_file() else {"idol": idol, "stage": stage, "deals": {}}


def add_trace(rec: dict, name: str, rows: list[dict], marks: list[dict], config: dict) -> str | None:
    """Add one trace to a stage record (in place; a trace already in it is replaced). Returns its deal key."""
    deck = config.get("deck") or []
    if not deck or not rows:
        return None
    ms = next((r["memset"].get("key") for r in rows if isinstance(r.get("memset"), dict)), None)
    key = deal_key(ms, deck)
    d = rec["deals"].setdefault(key, {"memset": ms and set_key(ms), "deck": deck, "tries": [], "order": []})
    fin = final_mark(marks) or {}
    tr = {"trace": name, "t": rows[0].get("t"), "draws": pile_draws(rows, deck, int(config.get("extra_draw") or 0)),
          "plays": play_sequence(rows), "score": fin.get("score"), "rank": fin.get("rank"),
          "result": fin.get("result"), "mirror": fin.get("mirror")}
    d["tries"] = [x for x in d["tries"] if x["trace"] != name] + [tr]
    d["tries"].sort(key=lambda x: x.get("t") or 0)
    d["deck"] = deck if len(deck) >= len(d.get("deck") or ()) else d["deck"]
    d["order"] = merge([x["draws"] for x in d["tries"]], d["deck"])
    try:
        once = {fold(c.name) for c in _cards(config)[0] if c.once}
    except Exception:   # a deck card the rule DB lacks: count every play as discarded
        once = set()
    for x in d["tries"]:
        if x["trace"] == name:
            x["reshuffles"] = reshuffles(rows, d["order"], once)
    return key


def record(root: Path, idol: str, stage, trace: Path) -> str | None:
    """Add a finished battle's trace to its stage file. Returns the deal key, or None when it has no deck."""
    snap = snapshot_path(trace)
    if not snap.is_file():
        return None
    rows, marks = read_file(trace)
    rec = load(root, idol, stage)
    key = add_trace(rec, trace.name, rows, marks, json.loads(snap.read_text()))
    if key:
        root.mkdir(parents=True, exist_ok=True)
        rec["updated"] = time.time()
        path(root, idol, stage).write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    return key


def find(rec: dict, memset: str | None, deck: list[str], hand: list[str] | None = None) -> dict | None:
    """The deal a battle is on: by the memory set's key, else the deck's; else (a pile read a card off) the
    one whose deck is within a card or two of `deck` and whose order starts with the opening `hand`."""
    deals = rec.get("deals", {})
    d = deals.get(deal_key(memset, deck))
    if d or memset or not hand:
        return d
    mine, opening = _counts(deck), collections.Counter(fold(n) for n in hand)
    for d in deals.values():
        theirs = _counts(d.get("deck") or [])
        near = sum(((mine - theirs) + (theirs - mine)).values()) <= 2
        if near and len(d.get("order") or ()) >= len(hand) and collections.Counter(d["order"][:len(hand)]) == opening:
            return d
    return None


def outcome(t: dict) -> float:
    """A try's score for comparing tries: the final read, else the mirror's."""
    return float(t.get("score") or t.get("mirror") or 0)


# ───────────────────────────── the search on a known order ─────────────────────────────

class Known:
    """A deal's known draw order kept on the mirror's draw pile. After each hand sync, `align` finds how far
    along the order the battle is (the fewest cards drawn such that the rest of the order is still in the pile)
    and puts those cards on top of the pile in that order, with `state.known` = how many; the search shuffles
    only the cards under them (sim.shuffle_pile). It turns itself off, for good, when the opening hand is not
    the order's start (another deal) or the pile holds more unknown cards than it can (a reshuffle)."""

    def __init__(self, order: list[str], deck_size: int):
        self.order = [fold(n) for n in order]
        self.size = deck_size
        self.at = 0
        self.on = bool(self.order)
        self.started = False
        self.why = ""

    def off(self, why: str) -> None:
        self.on, self.why = False, why

    def align(self, s: sim.State) -> int:
        """Order `s.deck` (top = end) by the known order; returns `s.known`."""
        s.known = 0
        if not self.on:
            return 0
        if not self.started:
            self.started = True
            names = {fold(c.name) for c in s.cards}
            self.order = [n for n in self.order if n in names]   # a card the mirror has no instance of: skipped
            self.tail = max(0, self.size - len(self.order))   # cards of the initial pile below the known part
            head = collections.Counter(self.order[:len(s.hand)])
            if collections.Counter(fold(s.cards[i].name) for i in s.hand) != head and len(s.hand) <= len(self.order):
                self.off("the opening hand is not this deal's")
                return 0
        pile = collections.Counter(fold(s.cards[i].name) for i in s.deck)
        d = self.at
        while d < len(self.order) and collections.Counter(self.order[d:]) - pile:
            d += 1
        self.at = d
        rest = self.order[d:]
        if not rest:
            self.off("the known order is used up")
            return 0
        if len(s.deck) - len(rest) > self.tail + DRAW - 1:   # more than a missed read or two: a reshuffle
            self.off("the pile was reshuffled")
            return 0
        top: list[int] = []
        pool = list(s.deck)
        for n in rest:
            i = next(i for i in pool if fold(s.cards[i].name) == n)
            pool.remove(i)
            top.append(i)
        s.deck = pool + top[::-1]
        s.known = len(top)
        return s.known


# ───────────────────────────── exploring plays across retries ─────────────────────────────

def _util(v: float, target: float | None) -> float:
    return v if target is None else (v >= target) + 1e-9 * v


def equivalent(stats, lead: int, z: float, target: float | None = None) -> list[int]:
    """The actions whose sampled finals (`stats.samples`) are not significantly below `lead`'s by the search's
    own test: the mean difference within `z` standard errors (paired over the common worlds when both played
    all of them, else Welch). `lead` first."""
    samples = getattr(stats, "samples", None) or {}
    lv = [_util(v, target) for v in samples.get(lead) or ()]
    out = [lead]
    if len(lv) < 2:
        return out
    for a, xs in samples.items():
        if a == lead or a not in stats or len(xs) < 2:
            continue
        xv = [_util(v, target) for v in xs]
        if len(xv) == len(lv):
            d = [p - q for p, q in zip(lv, xv)]
            m = sum(d) / len(d)
            var = sum((x - m) ** 2 for x in d) / (len(d) - 1) / len(d)
        else:
            ml, mx = sum(lv) / len(lv), sum(xv) / len(xv)
            m = ml - mx
            var = (sum((x - ml) ** 2 for x in lv) / (len(lv) - 1) / len(lv)
                   + sum((x - mx) ** 2 for x in xv) / (len(xv) - 1) / len(xv))
        if m <= 0 or m * m <= z * z * var:
            out.append(a)
    return out


def tried_after(deal: dict | None, prefix: list[list]) -> dict[str, float]:
    """Card → the best outcome of this deal's tries that played `prefix` and then that card."""
    out: dict[str, float] = {}
    for t in (deal or {}).get("tries") or ():
        seq = [[a, fold(b)] for a, b in t.get("plays") or ()]
        if len(seq) > len(prefix) and seq[:len(prefix)] == [[a, fold(b)] for a, b in prefix]:
            n = seq[len(prefix)][1]
            out[n] = max(out.get(n, -math.inf), outcome(t))
    return out


def explore(stats, lead: int, name_of, deal: dict | None, prefix: list[list], z: float,
            target: float | None = None) -> tuple[int, str]:
    """On a retry of a known deal: among the plays equivalent to `lead` (`equivalent`), the one this deal has
    not tried after the same plays, the search's best first; when every one was tried, the one whose tries went
    best. `name_of(a)` is the card name ("SKIP" for a rest). Returns (action, why)."""
    tried = tried_after(deal, prefix)
    if not tried:
        return lead, ""
    eq = equivalent(stats, lead, z, target)
    if len(eq) < 2:
        return lead, ""
    value = getattr(stats, "value", None) or {}
    eq.sort(key=lambda a: -value.get(a, stats[a][0]))
    fresh = [a for a in eq if fold(name_of(a)) not in tried]
    if fresh:
        a = fresh[0]
        return a, "" if a == lead else (f"{name_of(a)} instead of {name_of(lead)}: equivalent "
                                        f"({len(eq)} within the search's confidence), not tried on this deal")
    a = max(eq, key=lambda a: tried[fold(name_of(a))])
    return a, "" if a == lead else (f"{name_of(a)} instead of {name_of(lead)}: equivalent, its tries on this "
                                    f"deal went best ({tried[fold(name_of(a))]:,.0f})")
