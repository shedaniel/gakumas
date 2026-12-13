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
import random
import time
from collections.abc import Sequence
from pathlib import Path

from . import sim
from .rulelang import load_cards
from .stage import _cards
from .traces import fold, final_mark, played, read_file, snapshot_path

DRAW = sim.DRAW_PER_TURN
_EPS = 1e-12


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


def reshuffles(rows: list[dict], order: list[str], once: set[str] = frozenset(),
               *, include_groups: bool = False) -> list[dict]:
    """Each reshuffle one trace went through: [{turn, src, got}], `src` the discard pile in the order it filled
    (each play as it was played, a `once` card to 除外 instead, then the hand left at turn end, in screen order)
    and `got` the cards then drawn from the new pile, in order, up to the next reshuffle or the trace's end.
    `order` is the deal's initial pile. A reshuffle is when the pile is empty, or, with at most SLACK cards
    left, a turn draws a card the pile no longer holds but the discard does (the order held a card the pile
    did not: a misread). A drawn card in
    neither is one the battle made. Approximate: holds, moves and made cards are not followed, and a read that
    missed a card leaves it out of `got`. When `include_groups` is True, each dict also carries `got_groups`:
    the batch size of each turn/draw event contributing to `got` (for same-turn unordered comparisons).
    Data for the reshuffle study (docs/architecture.md, Fixed deals)."""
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
        batch_added = 0
        for n in new:
            if not pile or (n not in pile and n in discard and len(pile) <= SLACK):
                if include_groups and cur is not None and batch_added:
                    cur["got_groups"].append(batch_added)
                    batch_added = 0
                cur = {"turn": r["turn"], "src": list(discard), "got": []}
                if include_groups:
                    cur["got_groups"] = []
                out.append(cur)
                pile, discard = list(discard), []
            if n in pile:
                pile.remove(n)
                if cur is not None:
                    cur["got"].append(n)
                    batch_added += 1
            hand.append(n)
        if include_groups and cur is not None and batch_added:
            cur["got_groups"].append(batch_added)
        p = played(r, rows[i + 1] if i + 1 < len(rows) else None)
        if p and p != "SKIP" and fold(p) in hand:
            hand.remove(fold(p))
            if fold(p) not in once:
                discard.append(fold(p))
        prev = r
    return out


# ───────────────────────────── backward Fisher-Yates inference ─────────────────────────────

def backward_fy_shuffle(src: list, uniforms: Sequence[float]) -> list:
    """Shuffle `src` (discard-entry order) using Gakuen Idolmaster's backward Fisher-Yates:
    `for i = n-1 down to 1: j = floor(u_k * (i+1)); swap(arr[i], arr[j])` with `k = 0..n-2`.
    Returns the shuffled pile in draw order (front-draw: index 0 drawn first)."""
    arr = list(src)
    n = len(arr)
    for step in range(n - 1):
        i = n - 1 - step
        m = i + 1
        j = min(m - 1, max(0, int(uniforms[step] * m)))
        arr[i], arr[j] = arr[j], arr[i]
    return arr


def _complete_got(src: list[str], got: list[str]) -> list[str] | None:
    """Return a length-`len(src)` draw sequence from `got` (exact or 1 card short -> append the 1 undrawn card),
    or None if `got` is shorter or does not match `src`'s multiset."""
    n = len(src)
    c_src = collections.Counter(src)
    c_got = collections.Counter(got)
    if len(got) == n:
        return list(got) if c_got == c_src else None
    if len(got) == n - 1 and not (c_got - c_src):
        rem = list((c_src - c_got).elements())
        if len(rem) == 1:
            return list(got) + rem
    return None


def _backward_fy_branches(src: list[str], got: list[str], max_branches: int = 16) -> list[list[tuple[float, float]]]:
    """All exact `[lo, hi)` backward-FY interval sequences (`k = 0..n-2`, front-draw) turning `src` into `got`.
    Distinct cards yield 1 branch; duplicate card names branch up to `max_branches`."""
    full = _complete_got(src, got)
    if full is None:
        return []
    n = len(src)
    if n < 2:
        return [[]]

    branches: list[list[tuple[float, float]]] = []

    def dfs(step: int, arr: list[str], acc: list[tuple[float, float]]) -> None:
        if len(branches) >= max_branches:
            return
        if step == n - 1:
            branches.append(list(acc))
            return
        i = n - 1 - step
        want = full[i]
        m = i + 1
        matches = [idx for idx in range(m) if arr[idx] == want]
        if not matches:
            return
        if len(matches) == 1:
            j = matches[0]
            arr[i], arr[j] = arr[j], arr[i]
            acc.append((j / m, (j + 1) / m))
            dfs(step + 1, arr, acc)
            acc.pop()
            arr[i], arr[j] = arr[j], arr[i]
        else:
            for j in matches:
                if len(branches) >= max_branches:
                    break
                arr[i], arr[j] = arr[j], arr[i]
                acc.append((j / m, (j + 1) / m))
                dfs(step + 1, arr, acc)
                acc.pop()
                arr[i], arr[j] = arr[j], arr[i]

    dfs(0, list(src), [])
    return branches


def backward_fy_intervals(src: list[str], got: list[str]) -> list[tuple[float, float]] | None:
    """Infer `[lo, hi)` uniform intervals for each backward Fisher-Yates swap `k = 0..n-2`
    (`i = n-1..1`, front-draw: `got[t] == arr[t]`) that turns `src` into `got`.
    Returns None if `got` is incomplete (< n-1 cards) or not a permutation of `src`.
    When duplicate card names create multiple valid swap paths, returns their per-step outer hull."""
    branches = _backward_fy_branches(src, got)
    if not branches:
        return None
    if len(branches) == 1:
        return branches[0]
    steps = len(branches[0])
    return [
        (min(b[k][0] for b in branches), max(b[k][1] for b in branches))
        for k in range(steps)
    ]


def intersect_intervals(
    a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]
) -> list[tuple[float, float]] | None:
    """Intersect two continuous-stream `[lo, hi)` sequences element-wise over their shared prefix,
    keeping any tail from the longer one. Returns None if any shared step has an empty intersection."""
    k = min(len(a), len(b))
    out: list[tuple[float, float]] = []
    for i in range(k):
        lo = max(float(a[i][0]), float(b[i][0]))
        hi = min(float(a[i][1]), float(b[i][1]))
        if lo >= hi - _EPS:
            return None
        out.append((lo, hi))
    for i in range(k, len(a)):
        out.append((float(a[i][0]), float(a[i][1])))
    for i in range(k, len(b)):
        out.append((float(b[i][0]), float(b[i][1])))
    return out


def _intersect_at(
    base: list[tuple[float, float]], offset: int, block: list[tuple[float, float]]
) -> list[tuple[float, float]] | None:
    """Intersect `block` placed at stream position `offset` into `base`, extending with `(0.0, 1.0)` if needed."""
    end = offset + len(block)
    out = list(base)
    if len(out) < end:
        out.extend([(0.0, 1.0)] * (end - len(out)))
    for k, (lo2, hi2) in enumerate(block):
        lo1, hi1 = out[offset + k]
        lo, hi = max(lo1, lo2), min(hi1, hi2)
        if lo >= hi - _EPS:
            return None
        out[offset + k] = (lo, hi)
    return out


def _reshuffle_variants(r: dict) -> list[tuple[bool, list[tuple[float, float]]]]:
    """Candidate interval sequences `(swapped_tail, intervals)` for one reshuffle record `{src, got}`.
    Includes swapping the last two cards when `len(got) == len(src) >= 2` to handle same-turn hand-order swaps."""
    src, got = r.get("src") or [], r.get("got") or []
    out: list[tuple[bool, list[tuple[float, float]]]] = []
    for br in _backward_fy_branches(src, got):
        out.append((False, br))
    if len(got) == len(src) >= 2 and got[-1] != got[-2]:
        swapped = list(got[:-2]) + [got[-1], got[-2]]
        for br in _backward_fy_branches(src, swapped):
            out.append((True, br))
    return out


def infer_reshuffle_u(tries: list[dict]) -> list[list[float]]:
    """Infer tightest continuous-stream backward-FY `[lo, hi)` uniform intervals `u_0, u_1, ...` across all tries
    of a deal (spanning R1, R2, ... along the single continuous RNG stream).

    Handles same-turn tail-pair hand-order swaps (like 2 remaining R1 cards drawn together) and rejects
    tries whose stream shifted (e.g., from a random-effect card before R2) without corrupting consensus."""
    # Per try, collect list of reshuffle blocks: (start_pos, n_steps, variants)
    per_try: list[list[tuple[int, int, list[tuple[bool, list[tuple[float, float]]]]]]] = []
    for t in tries:
        blocks = []
        pos = 0
        for r in t.get("reshuffles") or ():
            n = len(r.get("src") or ())
            if n < 2:
                continue
            vs = _reshuffle_variants(r)
            if not vs:
                break
            blocks.append((pos, n - 1, vs))
            pos += n - 1
        if blocks:
            per_try.append(blocks)
    if not per_try:
        return []

    max_blocks = max(len(b) for b in per_try)
    consensus: list[tuple[float, float]] = []
    active = list(range(len(per_try)))  # try indices still consistent with the stream up to block k

    for bk in range(max_blocks):
        elig = [ti for ti in active if len(per_try[ti]) > bk]
        if not elig:
            break

        # Filter each eligible try's variants to those consistent with `consensus` so far
        cand_by_try: dict[int, list[tuple[int, bool, list[tuple[float, float]]]]] = {}
        for ti in elig:
            offset, _, vs = per_try[ti][bk]
            valid = [(offset, sw, ivs) for sw, ivs in vs if _intersect_at(consensus, offset, ivs) is not None]
            if valid:
                cand_by_try[ti] = valid
        if not cand_by_try:
            break

        # Choose the seed variant that agrees with the most other eligible tries (tie-break: unswapped, longer)
        best_seed = None
        best_key = (-1, -1, -1, -1)
        for ti, cands in cand_by_try.items():
            for offset, sw, ivs in cands:
                merged0 = _intersect_at(consensus, offset, ivs)
                assert merged0 is not None
                agree = 0
                for tj, ocands in cand_by_try.items():
                    if tj == ti:
                        continue
                    if any(_intersect_at(merged0, o_off, o_ivs) is not None for o_off, _, o_ivs in ocands):
                        agree += 1
                key = (agree, 0 if sw else 1, len(ivs), ti)
                if key > best_key:
                    best_key = key
                    best_seed = (ti, offset, ivs, merged0)
        assert best_seed is not None
        seed_ti, _, _, cur = best_seed

        # Intersect all other agreeing tries into `cur` (preferring unswapped variants)
        next_active = [seed_ti]
        for ti, cands in cand_by_try.items():
            if ti == seed_ti:
                continue
            # Prefer unswapped first, then tightest valid intersection
            ordered = sorted(cands, key=lambda x: (1 if x[1] else 0))
            for offset, _, ivs in ordered:
                nxt = _intersect_at(cur, offset, ivs)
                if nxt is not None:
                    cur = nxt
                    next_active.append(ti)
                    break
        consensus = cur
        active = next_active

    return [[lo, hi] for lo, hi in consensus]


def sample_reshuffle_u(
    reshuffle_u: Sequence[Sequence[float]],
    src: list,
    pos: int = 0,
    rng: random.Random | None = None,
) -> list:
    """Predict a reshuffle's draw order (front-draw: index 0 drawn first) from `src` (discard-entry order)
    using backward Fisher-Yates with continuous-stream `[lo, hi)` intervals starting at `pos`.
    When `rng` is None, uses each interval's midpoint (deterministic point estimate).
    When `rng` is given, samples each `u_k` uniformly from `[lo_k, hi_k)`."""
    arr = list(src)
    n = len(arr)
    u_len = len(reshuffle_u)
    for step in range(n - 1):
        i = n - 1 - step
        m = i + 1
        idx = pos + step
        if idx < u_len:
            lo, hi = float(reshuffle_u[idx][0]), float(reshuffle_u[idx][1])
            if 0.0 <= lo < hi <= 1.0:
                if rng is None:
                    u = 0.5 * (lo + hi)
                else:
                    eps = min(_EPS, (hi - lo) * 1e-6)
                    u = (lo + eps) + (hi - lo - 2.0 * eps) * rng.random()
                j = min(m - 1, max(0, int(u * m)))
            else:
                j = rng.randrange(m) if rng is not None else m // 2
        else:
            j = rng.randrange(m) if rng is not None else m // 2
        arr[i], arr[j] = arr[j], arr[i]
    return arr


def reshuffle_pin_stats(reshuffle_u: Sequence[Sequence[float]], n: int, pos: int = 0) -> tuple[int, int]:
    """Return `(pinned_steps, total_steps)` for a reshuffle of size `n` at stream offset `pos`:
    how many of the `n - 1` backward-FY steps are uniquely pinned to a single swap index `j`."""
    if n < 2:
        return 0, 0
    pinned = 0
    total = n - 1
    u_len = len(reshuffle_u)
    for step in range(total):
        m = n - step
        idx = pos + step
        if idx < u_len:
            lo, hi = float(reshuffle_u[idx][0]), float(reshuffle_u[idx][1])
            if 0.0 <= lo < hi <= 1.0:
                eps = min(_EPS, (hi - lo) * 1e-6)
                j_lo = min(m - 1, int((lo + eps) * m))
                j_hi = min(m - 1, int((hi - eps) * m))
                if j_lo == j_hi:
                    pinned += 1
    return pinned, total


def apply(s: sim.State, deal: dict | None, pos: int = 0) -> int:
    """Attach a deal's inferred backward-FY `reshuffle_u` continuous-stream intervals onto `s` at `pos`.
    Returns the number of intervals attached (0 when the deal has none)."""
    raw = (deal or {}).get("reshuffle_u") or ()
    if not raw:
        s.reshuffle_u = ()
        s.reshuffle_pos = 0
        return 0
    s.reshuffle_u = tuple((float(lo), float(hi)) for lo, hi in raw)
    s.reshuffle_pos = int(pos)
    return len(s.reshuffle_u)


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


def _once_cards(config: dict) -> set[str]:
    """Folded card names in `config['deck']` that are レッスン中1回 (go to 除外 instead of discard)."""
    try:
        return {fold(c.name) for c in _cards(config)[0] if c.once} | {"眠気"}
    except Exception:
        pass
    try:
        lib = load_cards()
        out = {"眠気"}
        for n in config.get("deck") or ():
            c = lib.get(n) or lib.get(fold(n))
            if c is not None and c.once:
                out.add(fold(n))
        return out
    except Exception:
        return {"眠気"}


def add_trace(rec: dict, name: str, rows: list[dict], marks: list[dict], config: dict) -> str | None:
    """Add one trace to a stage record (in place; a trace already in it is replaced). Returns its deal key."""
    deck = config.get("deck") or []
    if not deck or not rows:
        return None
    ms = next((r["memset"].get("key") for r in rows if isinstance(r.get("memset"), dict)), None)
    key = deal_key(ms, deck)
    d = rec["deals"].setdefault(
        key, {"memset": ms and set_key(ms), "deck": deck, "tries": [], "order": [], "reshuffle_u": []}
    )
    fin = final_mark(marks) or {}
    tr = {"trace": name, "t": rows[0].get("t"), "draws": pile_draws(rows, deck, int(config.get("extra_draw") or 0)),
          "plays": play_sequence(rows), "score": fin.get("score"), "rank": fin.get("rank"),
          "result": fin.get("result"), "mirror": fin.get("mirror")}
    d["tries"] = [x for x in d["tries"] if x["trace"] != name] + [tr]
    d["tries"].sort(key=lambda x: x.get("t") or 0)
    d["deck"] = deck if len(deck) >= len(d.get("deck") or ()) else d["deck"]
    d["order"] = merge([x["draws"] for x in d["tries"]], d["deck"])
    once = _once_cards(config)
    for x in d["tries"]:
        if x["trace"] == name:
            x["reshuffles"] = reshuffles(rows, d["order"], once)
    d["reshuffle_u"] = infer_reshuffle_u(d["tries"])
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
    """A deal's known draw order kept on the mirror's draw pile, plus optional inferred backward-FY
    `reshuffle_u` intervals for post-reshuffle prediction. After each hand sync, `align` finds how far
    along the order the battle is (the fewest cards drawn such that the rest of the order is still in the pile)
    and puts those cards on top of the pile in that order, with `state.known` = how many; the search shuffles
    only the cards under them (sim.shuffle_pile). It turns itself off, for good, when the opening hand is not
    the order's start (another deal) or the pile holds more unknown cards than it can (a reshuffle). When
    `extend_reshuffle` supplies a 100%-pinned post-reshuffle draw order, `Known` continues tracking into R1+."""

    def __init__(self, order: list[str], deck_size: int, reshuffle_u: Sequence[Sequence[float]] = ()):
        self.order = [fold(n) for n in order]
        self.size = deck_size
        self.reshuffle_u: tuple[tuple[float, float], ...] = tuple((float(lo), float(hi)) for lo, hi in (reshuffle_u or ()))
        self.at = 0
        self.on = bool(self.order)
        self.started = False
        self.why = ""
        self._verify_head = False

    def off(self, why: str) -> None:
        self.on, self.why = False, why

    def extend_reshuffle(self, predicted_order: list[str]) -> None:
        """Continue tracking `s.known` into a 100%-pinned post-reshuffle deck order."""
        self.order = [fold(n) for n in predicted_order]
        self.size = len(self.order)
        self.tail = 0
        self.at = 0
        self.on = bool(self.order)
        self.started = True
        self.why = ""
        self._verify_head = True

    def align(self, s: sim.State) -> int:
        """Order `s.deck` (top = end) by the known order and keep `s.reshuffle_u` attached; returns `s.known`."""
        s.known = 0
        if not self.started and self.reshuffle_u and not s.reshuffle_u:
            s.reshuffle_u = self.reshuffle_u
            s.reshuffle_pos = 0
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
                s.reshuffle_u = ()
                s.reshuffle_pos = 0
                return 0
        elif self._verify_head:
            self._verify_head = False
            head = collections.Counter(self.order[:len(s.hand)])
            if collections.Counter(fold(s.cards[i].name) for i in s.hand) != head and len(s.hand) <= len(self.order):
                self.off("reshuffle prediction mismatched")
                s.reshuffle_u = ()
                s.reshuffle_pos = 0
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


# POLICY[ROAD-03] Try an untested close action on a repeated deal.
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
    eq.sort(key=lambda a: (-value.get(a, stats[a][0]), -stats[a][0]))
    fresh = [a for a in eq if fold(name_of(a)) not in tried]
    if fresh:
        a = fresh[0]
        return a, "" if a == lead else (f"{name_of(a)} instead of {name_of(lead)}: equivalent "
                                        f"({len(eq)} within the search's confidence), not tried on this deal")
    a = max(eq, key=lambda a: tried[fold(name_of(a))])
    return a, "" if a == lead else (f"{name_of(a)} instead of {name_of(lead)}: equivalent, its tries on this "
                                    f"deal went best ({tried[fold(name_of(a))]:,.0f})")
