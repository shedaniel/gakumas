#!/usr/bin/env python3
"""Analyse reshuffles from controlled E0-E4 trials (docs/architecture.md, Fixed deals).

    server/.venv/bin/python tools/exam/reshuffle_study.py [TRACE.jsonl ...]
    server/.venv/bin/python tools/exam/reshuffle_study.py [--data DIR] [--idol IDOL] [--stage N] [--deal SUBSTR]

Reads explicit trace files (with sibling .config.json snapshots) or filters traces from
`$GK_DATA/road/traces`, splits multi-battle appended trace files into independent segments,
groups them by deal, extracts each battle's opening draw order, discard pile contents/order
at each reshuffle, and post-reshuffle draw order (with per-turn draw batch groups), and tests:

  - E0 (same discard pile & order): determinism across repeated identical runs (exact & turn-grouped).
  - E1 (same multiset, reordered discard): contents-keyed vs position-permutation vs stream-shifted.
  - E2 (same pile size, swapped card): fixed per-size position permutation vs stream/content sensitivity.
  - E3 (different pile size, e.g. via a `once` card): Fisher-Yates uniform-interval consistency for
    backward+front-draw (`for i = n-1..1: swap(i, floor(u_k*(i+1))); draw arr[0..]`, the confirmed
    game algorithm), backward+end-draw, and forward variants x ascending/reversed discard, plus
    sort-by-random-keys check.
  - E4 (cross-turn / multi-reshuffle): continuous RNG stream verification across R1->R2+ and
    leave-one-out held-out prediction accuracy using `deals.infer_reshuffle_u`.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import deals  # noqa: E402
from gk.exam.traces import MARKS, game_turns, snapshot_path  # noqa: E402

# (name, backward, rev_src, draw_front)
FY_VARIANTS = (
    ("back_front+asc", True, False, True),
    ("back_front+rev", True, True, True),
    ("back_end+asc", True, False, False),
    ("back_end+rev", True, True, False),
    ("fwd+asc", False, False, True),
    ("fwd+rev", False, True, True),
)


def lcs(a: list[str], b: list[str]) -> int:
    """Longest common subsequence length of two card sequences."""
    dp = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b):
            prev, dp[j + 1] = dp[j + 1], prev + 1 if x == y else max(dp[j + 1], dp[j])
    return dp[-1]


def turn_set_match(a: list[str], b: list[str], groups: list[int] | None = None) -> tuple[int, int]:
    """Compare two draw sequences `a` and `b`, treating cards drawn together in the same turn batch
    (`groups`) as unordered multisets. Falls back to exact position comparison when `groups` is absent."""
    k = min(len(a), len(b))
    if not groups:
        return sum(x == y for x, y in zip(a[:k], b[:k])), k
    hits = 0
    pos = 0
    for g in groups:
        if pos >= k:
            break
        end = min(pos + g, k)
        ca = collections.Counter(a[pos:end])
        cb = collections.Counter(b[pos:end])
        hits += sum((ca & cb).values())
        pos = end
    if pos < k:
        hits += sum(x == y for x, y in zip(a[pos:k], b[pos:k]))
    return hits, k


def fy_intervals(
    src: list[str],
    got: list[str],
    backward: bool,
    rev_src: bool,
    draw_front: bool = False,
) -> list[tuple[float, float]] | None:
    """Infer `[lo, hi)` uniform draw intervals for each random swap (`m >= 2`) of Fisher-Yates
    turning `src` into `got`.

    When `backward=True, draw_front=True`, decomposes Gakuen Idolmaster's confirmed algorithm:
    `for i = n-1 down to 1: swap(arr[i], arr[floor(u_k * (i+1))])` with front-draw `got[t] = arr[t]`
    (accepting full `len(got) == n` or `n - 1` draws).
    Returns None if `got` is incompatible with `src`."""
    arr = list(reversed(src)) if rev_src else list(src)
    n = len(arr)
    if backward and draw_front:
        return deals.backward_fy_intervals(arr, got)

    intervals: list[tuple[float, float]] = []
    if not backward:
        for i, want in enumerate(got):
            if i >= n:
                return None
            try:
                j = next(k for k in range(i, n) if arr[k] == want)
            except StopIteration:
                return None
            m = n - i
            if m >= 2:
                idx = j - i
                intervals.append((idx / m, (idx + 1) / m))
            arr[i], arr[j] = arr[j], arr[i]
    else:
        # Backward FY with draw from the end of deck (`got[0] = arr[n-1]`).
        for step, want in enumerate(got):
            i = n - 1 - step
            if i < 0:
                return None
            try:
                j = next(k for k in range(i + 1) if arr[k] == want)
            except StopIteration:
                return None
            m = i + 1
            if m >= 2:
                intervals.append((j / m, (j + 1) / m))
            arr[i], arr[j] = arr[j], arr[i]
    return intervals


def overlap_count(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> tuple[int, int]:
    """Count overlapping half-open intervals across `zip(a, b)`, returning (hits, compared)."""
    k = min(len(a), len(b))
    hits = sum(1 for (l1, h1), (l2, h2) in zip(a[:k], b[:k]) if max(l1, l2) < min(h1, h2) - 1e-12)
    return hits, k


def _fy_got_variants(src: list[str], got: list[str], groups: list[int] | None, draw_front: bool) -> list[list[str]]:
    """Generate `got` plus (for backward front-draw) tail-pair swap when the last 2 cards came in the same turn."""
    out = [list(got)]
    if draw_front and len(got) == len(src) >= 2 and got[-1] != got[-2]:
        if not groups or groups[-1] >= 2:
            out.append(list(got[:-2]) + [got[-1], got[-2]])
    return out


def random_keys_consistent(src1: list[str], got1: list[str], src2: list[str], got2: list[str]) -> tuple[bool, int]:
    """Check if a single per-position key order k[0..n-1] can induce both `got1` from `src1` and
    `got2` from `src2` (first-occurrence positions). Checks both shared drawn pairs and cross-cutoff
    contradictions on partial draws. Returns (consistent, pairs_checked)."""
    p1 = deals.permutation(src1, got1)
    p2 = deals.permutation(src2, got2)
    if p1 is None or p2 is None:
        return False, 0
    pos1 = {idx: rank for rank, idx in enumerate(p1)}
    pos2 = {idx: rank for rank, idx in enumerate(p2)}
    shared = sorted(set(pos1) & set(pos2))
    checked = 0
    for i in range(len(shared)):
        for j in range(i + 1, len(shared)):
            a, b = shared[i], shared[j]
            checked += 1
            if (pos1[a] < pos1[b]) != (pos2[a] < pos2[b]):
                return False, checked
    common_n = min(len(src1), len(src2))
    only1 = [idx for idx in pos1 if idx < common_n and idx not in pos2]
    only2 = [idx for idx in pos2 if idx < common_n and idx not in pos1]
    for a in only1:
        for b in only2:
            checked += 1
            return False, checked
    return True, checked


def classify_pair(s1: list[str], s2: list[str]) -> str:
    """Classify two discard piles for E0-E3 testing."""
    if s1 == s2:
        return "E0_SAME_PILE"
    if collections.Counter(s1) == collections.Counter(s2):
        return "E1_REORDERED"
    if len(s1) == len(s2):
        return "E2_SWAPPED"
    return "E3_DIFF_SIZE"


def compare_reshuffle(r1: dict, r2: dict) -> dict:
    """Compare two reshuffle dicts `{turn, src, got, [got_groups]}` across all E0-E4 metrics."""
    s1, g1 = list(r1["src"]), list(r1["got"])
    s2, g2 = list(r2["src"]), list(r2["got"])
    grp1 = r1.get("got_groups")
    grp2 = r2.get("got_groups")
    k = min(len(g1), len(g2))
    exact_hits = sum(x == y for x, y in zip(g1[:k], g2[:k]))
    turn_hits, turn_tot = turn_set_match(g1, g2, grp2 or grp1)
    lcs_hits = lcs(g1, g2)
    kind = classify_pair(s1, s2)
    perm_pred = None
    perm_turn_pred = None
    sorted_perm_pred = None
    if len(s1) == len(s2):
        # Allow tail-pair swap on r1 if r1 itself had a same-turn swap on its last 2 cards
        best_pm = None
        best_pt = None
        for g1v in _fy_got_variants(s1, g1, grp1, draw_front=True):
            p = deals.permutation(s1, g1v)
            if p is None:
                continue
            pred = [s2[idx] for idx in p if idx < len(s2)]
            n = min(len(pred), len(g2))
            pm = (sum(x == y for x, y in zip(pred[:n], g2[:n])), n)
            pt = turn_set_match(pred, g2, grp2)
            if best_pm is None or pm[0] > best_pm[0]:
                best_pm = pm
            if best_pt is None or pt[0] > best_pt[0]:
                best_pt = pt
        perm_pred = best_pm
        perm_turn_pred = best_pt
        sp = deals.permutation(sorted(s1), g1)
        if sp is not None:
            ss2 = sorted(s2)
            pred_s = [ss2[idx] for idx in sp if idx < len(ss2)]
            n = min(len(pred_s), len(g2))
            sorted_perm_pred = (sum(x == y for x, y in zip(pred_s[:n], g2[:n])), n)
    fy: dict[str, tuple[int, int]] = {}
    for name, back, rev, df in FY_VARIANTS:
        best_ov = None
        for g1v in _fy_got_variants(s1, g1, grp1, draw_front=(back and df)):
            iv1 = fy_intervals(s1, g1v, back, rev, draw_front=df)
            if iv1 is None:
                continue
            for g2v in _fy_got_variants(s2, g2, grp2, draw_front=(back and df)):
                iv2 = fy_intervals(s2, g2v, back, rev, draw_front=df)
                if iv2 is None:
                    continue
                ov = overlap_count(iv1, iv2)
                if best_ov is None or ov[0] > best_ov[0]:
                    best_ov = ov
        if best_ov is not None:
            fy[name] = best_ov
    rk = random_keys_consistent(s1, g1, s2, g2)
    return {
        "kind": kind,
        "turn1": r1["turn"],
        "turn2": r2["turn"],
        "same_turn": r1["turn"] == r2["turn"],
        "size1": len(s1),
        "size2": len(s2),
        "exact_got": (exact_hits, k),
        "turn_got": (turn_hits, turn_tot),
        "lcs_got": (lcs_hits, k),
        "perm_pred": perm_pred,
        "perm_turn_pred": perm_turn_pred,
        "sorted_perm_pred": sorted_perm_pred,
        "fy": fy,
        "random_keys": rk,
    }


def opening_agreement(tries: list[dict]) -> dict:
    """Check whether all tries of a deal agree on the opening draw order (ignoring None misses)."""
    agreed = 0
    differed = 0
    for i in range(len(tries)):
        for j in range(i + 1, len(tries)):
            for a, b in zip(tries[i].get("draws") or [], tries[j].get("draws") or []):
                if a is not None and b is not None:
                    if a == b:
                        agreed += 1
                    else:
                        differed += 1
    return {"consistent": differed == 0, "agreed": agreed, "differed": differed}


def evaluate_verdict(by_reshuffle: dict[int, list[dict]], cross_reshuffle: list[dict]) -> dict[str, str]:
    """Synthesize E0-E4 hypothesis verdicts from pairwise and cross-reshuffle comparisons.
    E0-E3 aggregate pairs at the same continuous-stream offset (`same_pos`); R2+ pairs whose prior
    reshuffles consumed different RNG counts are reported under E4."""
    all_same_k = [p["cmp"] for pairs in by_reshuffle.values() for p in pairs]
    aligned = [p["cmp"] for pairs in by_reshuffle.values() for p in pairs if p.get("same_pos", True)]
    shifted = [p["cmp"] for pairs in by_reshuffle.values() for p in pairs if not p.get("same_pos", True)]
    e0 = [c for c in aligned if c["kind"] == "E0_SAME_PILE" and c["exact_got"][1] > 0]
    e1 = [c for c in aligned if c["kind"] == "E1_REORDERED" and c["exact_got"][1] > 0]
    e2 = [c for c in aligned if c["kind"] == "E2_SWAPPED" and c["exact_got"][1] > 0]
    e3 = [c for c in aligned if c["kind"] == "E3_DIFF_SIZE" and c["exact_got"][1] > 0]
    diff_turn = [c for c in all_same_k if not c["same_turn"] and c["exact_got"][1] > 0]

    # E0: determinism (allowing same-turn hand permutation via turn_got)
    if not e0:
        v_e0 = "NO DATA (need >=2 tries with identical discard pile)"
    else:
        ex_h = sum(c["exact_got"][0] for c in e0)
        ex_t = sum(c["exact_got"][1] for c in e0)
        tg_h = sum(c["turn_got"][0] for c in e0)
        tg_t = sum(c["turn_got"][1] for c in e0)
        if tg_h == tg_t:
            extra = f", exact {ex_h}/{ex_t}" if ex_h != tg_h else ""
            v_e0 = f"SUPPORTED ({tg_h}/{tg_t} draws across {len(e0)} pair(s){extra})"
        else:
            v_e0 = f"REJECTED ({tg_h}/{tg_t} turn-grouped, {ex_h}/{ex_t} exact across {len(e0)} pair(s))"

    # E1: reordered same multiset
    if not e1:
        v_e1 = "NO DATA (need same-multiset reordered discard pair)"
    else:
        ex_h = sum(c["turn_got"][0] for c in e1)
        ex_t = sum(c["turn_got"][1] for c in e1)
        pm_h = sum((c["perm_turn_pred"] or c["perm_pred"])[0] for c in e1 if (c["perm_turn_pred"] or c["perm_pred"]))
        pm_t = sum((c["perm_turn_pred"] or c["perm_pred"])[1] for c in e1 if (c["perm_turn_pred"] or c["perm_pred"]))
        if ex_h == ex_t:
            v_e1 = f"CONTENTS-KEYED (exact {ex_h}/{ex_t}: discard order does not affect shuffle)"
        elif pm_t and pm_h == pm_t:
            v_e1 = f"POSITION-PERMUTATION (perm_pred {pm_h}/{pm_t}, exact {ex_h}/{ex_t}: permutes discard positions)"
        else:
            v_e1 = f"STREAM-SHIFTED / REJECTED (exact {ex_h}/{ex_t}, perm_pred {pm_h}/{pm_t})"

    # E2: same size, swapped card
    if not e2:
        v_e2 = "NO DATA (need same-size swapped-card pair)"
    else:
        pm_h = sum((c["perm_turn_pred"] or c["perm_pred"])[0] for c in e2 if (c["perm_turn_pred"] or c["perm_pred"]))
        pm_t = sum((c["perm_turn_pred"] or c["perm_pred"])[1] for c in e2 if (c["perm_turn_pred"] or c["perm_pred"]))
        sp_h = sum(c["sorted_perm_pred"][0] for c in e2 if c["sorted_perm_pred"])
        sp_t = sum(c["sorted_perm_pred"][1] for c in e2 if c["sorted_perm_pred"])
        if pm_t and pm_h == pm_t:
            v_e2 = f"POSITION-PERMUTATION ({pm_h}/{pm_t} predicted across {len(e2)} pair(s))"
        elif sp_t and sp_h == sp_t:
            v_e2 = f"SORTED-PERMUTATION ({sp_h}/{sp_t} predicted across {len(e2)} pair(s))"
        else:
            v_e2 = f"REJECTED (perm_pred {pm_h}/{pm_t}, sorted_perm {sp_h}/{sp_t} across {len(e2)} pair(s))"

    # E3: different pile size (FY variants + random keys)
    if not e3:
        v_e3 = "NO DATA (need different-size discard pair, e.g. once card)"
    else:
        fy_totals: dict[str, list[int]] = {name: [0, 0] for name, _, _, _ in FY_VARIANTS}
        rk_ok = 0
        rk_checked = 0
        for c in e3:
            for name, (h, t) in c["fy"].items():
                fy_totals[name][0] += h
                fy_totals[name][1] += t
            ok, chk = c["random_keys"]
            rk_ok += int(ok)
            rk_checked += chk
        perfect_fy = [name for name, (h, t) in fy_totals.items() if t > 0 and h == t]
        fy_desc = ", ".join(f"{name}={h}/{t}" for name, (h, t) in fy_totals.items() if t > 0)
        rk_desc = f"random_keys={'CONSISTENT' if rk_ok == len(e3) else 'CONTRADICTED'}({rk_ok}/{len(e3)}, {rk_checked} pairs)"
        if perfect_fy:
            v_e3 = f"FY-SUPPORTED ({'/'.join(perfect_fy)}; {fy_desc}; {rk_desc})"
        elif rk_ok == len(e3) and rk_checked > 0:
            v_e3 = f"RANDOM-KEYS-CONSISTENT ({rk_desc}; {fy_desc})"
        else:
            v_e3 = f"REJECTED ({fy_desc}; {rk_desc})"

    # E4: cross-turn / multi-reshuffle / shifted-stream R2+
    r2_plus = [p["cmp"] for k, pairs in by_reshuffle.items() if k >= 1 for p in pairs if p["cmp"]["exact_got"][1] > 0]
    if not diff_turn and not cross_reshuffle and not r2_plus and not shifted:
        v_e4 = "NO DATA (need multi-reshuffle traces or reshuffles on different turns)"
    else:
        parts = []
        if r2_plus:
            h = sum(c["turn_got"][0] for c in r2_plus)
            t = sum(c["turn_got"][1] for c in r2_plus)
            parts.append(f"R2+ same-index={h}/{t} ({len(r2_plus)} pairs)")
        if shifted:
            h = sum(c["turn_got"][0] for c in shifted)
            t = sum(c["turn_got"][1] for c in shifted)
            parts.append(f"shifted-stream R2+={h}/{t} ({len(shifted)} pairs)")
        if diff_turn:
            h = sum(c["turn_got"][0] for c in diff_turn)
            t = sum(c["turn_got"][1] for c in diff_turn)
            parts.append(f"diff-turn={h}/{t} ({len(diff_turn)} pairs)")
        if cross_reshuffle:
            ex_h = sum(p["cmp"]["exact_got"][0] for p in cross_reshuffle)
            ex_t = sum(p["cmp"]["exact_got"][1] for p in cross_reshuffle)
            same_sz = [p["cmp"] for p in cross_reshuffle if p["cmp"]["perm_pred"]]
            if same_sz:
                pm_h = sum(c["perm_pred"][0] for c in same_sz)
                pm_t = sum(c["perm_pred"][1] for c in same_sz)
                parts.append(f"cross-reshuffle exact={ex_h}/{ex_t}, perm_pred={pm_h}/{pm_t} ({len(cross_reshuffle)} pairs)")
            else:
                parts.append(f"cross-reshuffle exact={ex_h}/{ex_t} ({len(cross_reshuffle)} pairs)")
        v_e4 = "; ".join(parts)

    if v_e0.startswith("REJECTED"):
        overall = "Reshuffle is NON-DETERMINISTIC even on identical discard piles."
    elif v_e1.startswith("CONTENTS-KEYED"):
        overall = "Deterministic and contents-keyed (same multiset -> same order)."
    elif v_e1.startswith("POSITION-PERMUTATION") or v_e2.startswith("POSITION-PERMUTATION"):
        if v_e3.startswith("FY-SUPPORTED"):
            overall = "Deterministic seeded backward Fisher-Yates stream across pile sizes — interval prediction active."
        else:
            overall = "Deterministic position permutation on same-size piles; check E3 for cross-size rule."
    elif v_e3.startswith("FY-SUPPORTED"):
        overall = "E3 fits a Fisher-Yates uniform stream; confirm E0/E1/E2."
    elif v_e0.startswith("SUPPORTED"):
        overall = "Deterministic on identical piles (E0 holds); run E1-E3 or inspect mismatches to pin mechanism."
    else:
        overall = "Insufficient paired reshuffle data — collect E0-E3 trials."

    return {"E0": v_e0, "E1": v_e1, "E2": v_e2, "E3": v_e3, "E4": v_e4, "overall": overall}


def heldout_fy_accuracy(tries: list[dict]) -> list[dict]:
    """Leave-one-out held-out backward-FY prediction accuracy: for each try, infer `reshuffle_u`
    from the other tries and predict each reshuffle along the continuous stream."""
    out: list[dict] = []
    if len(tries) < 2:
        return out
    for i, t in enumerate(tries):
        others = tries[:i] + tries[i + 1:]
        ru = deals.infer_reshuffle_u(others)
        if not ru:
            continue
        pos = 0
        for rk, r in enumerate(t.get("reshuffles") or ()):
            src, got = r["src"], r["got"]
            n = len(src)
            if n < 2 or not got:
                continue
            if pos + (n - 1) <= len(ru):
                pred = deals.sample_reshuffle_u(ru, src, pos=pos, rng=None)
                pinned, total = deals.reshuffle_pin_stats(ru, n, pos=pos)
                ex_h = sum(a == b for a, b in zip(pred, got))
                tg_h, tg_t = turn_set_match(pred, got, r.get("got_groups"))
                out.append({
                    "try": i,
                    "trace": t["trace"],
                    "reshuffle": rk + 1,
                    "pile": n,
                    "pos": pos,
                    "pinned": (pinned, total),
                    "exact": (ex_h, len(got)),
                    "turn_set": (tg_h, tg_t),
                    "lcs": (lcs(pred, got), len(got)),
                })
            pos += n - 1
    return out


def analyze_deal(deal: dict, reshuffle_idx: int | None = None) -> dict:
    """Analyze all tries and reshuffles of a single deal dict from `deals.add_trace`."""
    tries = [t for t in deal.get("tries") or [] if t.get("reshuffles")]
    opening = opening_agreement(deal.get("tries") or [])
    max_r = max((len(t.get("reshuffles") or []) for t in tries), default=0)
    ks = [reshuffle_idx] if reshuffle_idx is not None else list(range(max_r))

    def _stream_pos(tr: dict, idx: int) -> int:
        return sum(max(0, len(r["src"]) - 1) for r in (tr.get("reshuffles") or ())[:idx])

    by_reshuffle: dict[int, list[dict]] = {}
    for k in ks:
        if k < 0:
            continue
        elig = [(i, t) for i, t in enumerate(tries) if len(t.get("reshuffles") or []) > k]
        pairs: list[dict] = []
        for a in range(len(elig)):
            for b in range(a + 1, len(elig)):
                i, t1 = elig[a]
                j, t2 = elig[b]
                pairs.append({
                    "i": i,
                    "j": j,
                    "same_pos": _stream_pos(t1, k) == _stream_pos(t2, k),
                    "cmp": compare_reshuffle(t1["reshuffles"][k], t2["reshuffles"][k]),
                })
        if pairs:
            by_reshuffle[k] = pairs

    cross_reshuffle: list[dict] = []
    if reshuffle_idx is None:
        for i, t in enumerate(tries):
            rs = t.get("reshuffles") or []
            for k1 in range(len(rs)):
                for k2 in range(k1 + 1, len(rs)):
                    cross_reshuffle.append({
                        "try": i, "r1": k1 + 1, "r2": k2 + 1,
                        "cmp": compare_reshuffle(rs[k1], rs[k2]),
                    })

    verdict = evaluate_verdict(by_reshuffle, cross_reshuffle)
    reshuffle_u = deals.infer_reshuffle_u(tries)
    heldout = heldout_fy_accuracy(tries)
    return {
        "opening": opening,
        "tries": tries,
        "by_reshuffle": by_reshuffle,
        "cross_reshuffle": cross_reshuffle,
        "reshuffle_u": reshuffle_u,
        "heldout": heldout,
        "verdict": verdict,
    }


def read_trace_segments(p: Path) -> list[tuple[str, list[dict], list[dict]]]:
    """Read a trace `.jsonl` file and split it into independent battle segments whenever a `final`
    mark is followed by a new battle or a row restarts at `turn == 1` after `turn > 1`.
    Each segment has `traces.game_turns` applied independently."""
    raw_segments: list[tuple[list[dict], list[dict]]] = []
    cur_rows: list[dict] = []
    cur_marks: list[dict] = []
    saw_final = False

    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("kind") in MARKS:
            # A `resume` after a `final` mark may belong to the next segment; attach `final` to current
            if r.get("kind") == "final":
                cur_marks.append({**r, "at": len(cur_rows)})
                saw_final = True
            elif not saw_final:
                cur_marks.append({**r, "at": len(cur_rows)})
        elif isinstance(r.get("hud"), dict) and isinstance(r.get("turn"), int):
            restart = (saw_final and bool(cur_rows)) or (
                bool(cur_rows) and r["turn"] == 1 and cur_rows[-1]["turn"] > 1
            )
            if restart:
                raw_segments.append((cur_rows, cur_marks))
                cur_rows, cur_marks, saw_final = [], [], False
            cur_rows.append(r)

    if cur_rows:
        raw_segments.append((cur_rows, cur_marks))

    out: list[tuple[str, list[dict], list[dict]]] = []
    for idx, (rows, marks) in enumerate(raw_segments):
        seg_name = p.name if len(raw_segments) == 1 else f"{p.name}#{idx + 1}"
        out.append((seg_name, game_turns(rows), marks))
    return out


def load_trace_paths(paths: list[Path], data: Path, idol: str | None = None,
                     stage: str | None = None) -> list[Path]:
    """Resolve trace `.jsonl` files from explicit paths/dirs or `$GK_DATA/road/traces`."""
    found: list[Path] = []
    if paths:
        for p in paths:
            if p.is_dir():
                found.extend(sorted(p.glob("*.jsonl")))
            elif p.is_file():
                found.append(p)
    else:
        tdir = data / "road" / "traces"
        pat = f"{idol or '*'}-{stage or '*'}-*.jsonl"
        found = sorted(tdir.glob(pat))
    return found


def load_deals(paths: list[Path], data: Path, idol: str | None = None,
               stage: str | None = None) -> list[dict]:
    """Load trace files (splitting appended multi-battle files into segments) into stage deal records
    via `deals.add_trace`, attaching per-turn `got_groups` to each reshuffle for same-turn analysis."""
    recs: dict[tuple[str, str], dict] = {}
    seg_rows: dict[tuple[str, str, str, str], tuple[list[dict], dict]] = {}
    for p in load_trace_paths(paths, data, idol, stage):
        snap = snapshot_path(p)
        if not snap.is_file():
            continue
        cfg = json.loads(snap.read_text())
        c_idol = cfg.get("idol") or "unknown"
        c_stage = cfg.get("stage")
        if idol and c_idol != idol:
            continue
        if stage is not None and str(c_stage) != str(stage):
            continue
        key = (c_idol, str(c_stage))
        rec = recs.setdefault(key, {"idol": c_idol, "stage": c_stage, "deals": {}})
        for seg_name, rows, marks in read_trace_segments(p):
            dkey = deals.add_trace(rec, seg_name, rows, marks, cfg)
            if dkey:
                seg_rows[(c_idol, str(c_stage), dkey, seg_name)] = (rows, cfg)
    # Recompute reshuffles with final merged order and per-turn `got_groups`
    for (c_idol, c_stage), rec in recs.items():
        for dkey, d in rec["deals"].items():
            for tr in d["tries"]:
                saved = seg_rows.get((c_idol, c_stage, dkey, tr["trace"]))
                if saved is not None:
                    rows, cfg = saved
                    once = deals._once_cards(cfg)
                    tr["reshuffles"] = deals.reshuffles(rows, d["order"], once, include_groups=True)
            d["reshuffle_u"] = deals.infer_reshuffle_u(d["tries"])
    return [recs[k] for k in sorted(recs)]


def format_report(idol: str, stage, key: str, deal: dict, analysis: dict) -> str:
    """Format a human-readable summary table + E0-E4 verdict + held-out FY accuracy for one deal."""
    lines: list[str] = []
    tries = analysis["tries"]
    op = analysis["opening"]
    op_str = "SAME" if op["consistent"] else f"DIFFER ({op['differed']}/{op['agreed'] + op['differed']})"
    lines.append(f"=== {idol}-{stage} {key[:72]} ({len(tries)} tries with reshuffles; opening {op_str}) ===")
    if deal.get("order"):
        lines.append(f"  opening ({len(deal['order'])}/{len(deal.get('deck') or [])}): {' / '.join(deal['order'][:9])}"
                     + (" ..." if len(deal["order"]) > 9 else ""))
    lines.append("  idx  trace                            R1_turn  pile  plays_before_R1              got_R1")
    for i, t in enumerate(tries):
        r0 = t["reshuffles"][0]
        plays_before = [f"T{p[0]}:{p[1]}" for p in (t.get("plays") or []) if p[0] < r0["turn"]]
        pstr = ",".join(plays_before[:4]) + ("..." if len(plays_before) > 4 else "")
        gstr = ", ".join(r0["got"][:6])
        lines.append(f"  [{i:<2}] {t['trace']:<32} T{r0['turn']:<7} {len(r0['src']):<5} {pstr:<28} [{gstr}]")
        for k, rk in enumerate(t["reshuffles"][1:], start=2):
            lines.append(f"       └─ R{k}: T{rk['turn']} pile={len(rk['src'])} got=[{', '.join(rk['got'][:6])}]")

    for k, pairs in sorted(analysis["by_reshuffle"].items()):
        lines.append(f"\n  -- Reshuffle R{k + 1} pairwise comparisons ({len(pairs)} pairs) --")
        lines.append("  pair    class          turns    sizes    exact   turn    lcs     perm    FY(best)              random_keys")
        for p in pairs:
            c = p["cmp"]
            ex = f"{c['exact_got'][0]}/{c['exact_got'][1]}"
            tg = f"{c['turn_got'][0]}/{c['turn_got'][1]}"
            lc = f"{c['lcs_got'][0]}/{c['lcs_got'][1]}"
            pm_val = c.get("perm_turn_pred") or c["perm_pred"]
            pm = f"{pm_val[0]}/{pm_val[1]}" if pm_val else "-"
            if c["fy"]:
                best_fy = max(c["fy"].items(), key=lambda kv: (kv[1][0] / kv[1][1] if kv[1][1] else -1, kv[1][0]))
                fy_s = f"{best_fy[0]}:{best_fy[1][0]}/{best_fy[1][1]}"
            else:
                fy_s = "-"
            rk_ok, rk_n = c["random_keys"]
            rk_s = f"{'OK' if rk_ok else 'NO'}({rk_n})"
            lines.append(
                f"  ({p['i']},{p['j']})  {c['kind']:<14} T{c['turn1']}/T{c['turn2']:<4} "
                f"{c['size1']}v{c['size2']:<5} {ex:<7} {tg:<7} {lc:<7} {pm:<7} {fy_s:<21} {rk_s}"
            )
            if c["kind"] == "E3_DIFF_SIZE" and c["fy"]:
                detail = "  ".join(f"{name}={h}/{t}" for name, (h, t) in c["fy"].items())
                lines.append(f"         FY variants: {detail}")

    if analysis["cross_reshuffle"]:
        lines.append(f"\n  -- Cross-reshuffle E4 (within-try) ({len(analysis['cross_reshuffle'])} pairs) --")
        for p in analysis["cross_reshuffle"]:
            c = p["cmp"]
            ex = f"{c['exact_got'][0]}/{c['exact_got'][1]}"
            pm = f" perm={c['perm_pred'][0]}/{c['perm_pred'][1]}" if c["perm_pred"] else ""
            lines.append(f"  try[{p['try']}] R{p['r1']} (T{c['turn1']}, n={c['size1']}) vs "
                         f"R{p['r2']} (T{c['turn2']}, n={c['size2']}) {c['kind']}: exact={ex}{pm}")

    if analysis.get("reshuffle_u"):
        ru = analysis["reshuffle_u"]
        lines.append(f"\n  -- Inferred backward-FY stream ({len(ru)} steps) --")
        ivs = " ".join(f"u{idx}=[{lo:.3f},{hi:.3f})" for idx, (lo, hi) in enumerate(ru[:12]))
        lines.append(f"  {ivs}" + (" ..." if len(ru) > 12 else ""))

    if analysis.get("heldout"):
        lines.append("\n  -- Leave-one-out held-out backward-FY prediction --")
        for h in analysis["heldout"]:
            lines.append(
                f"  try[{h['try']}] R{h['reshuffle']} (n={h['pile']}, pos={h['pos']}, pinned={h['pinned'][0]}/{h['pinned'][1]}): "
                f"turn={h['turn_set'][0]}/{h['turn_set'][1]} exact={h['exact'][0]}/{h['exact'][1]} lcs={h['lcs'][0]}/{h['lcs'][1]}"
            )

    v = analysis["verdict"]
    lines.append("\n  -- Verdict --")
    for k in ("E0", "E1", "E2", "E3", "E4"):
        lines.append(f"  {k}: {v[k]}")
    lines.append(f"  => {v['overall']}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Analyze E0-E4 reshuffle determinism and RNG hypotheses.")
    ap.add_argument("traces", nargs="*", type=Path, help="Trace .jsonl files or directories (optional)")
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("GK_DATA", "data")))
    ap.add_argument("--idol", default=None, help="Filter by idol name")
    ap.add_argument("--stage", default=None, help="Filter by stage number")
    ap.add_argument("--deal", default="", help="Substring filter on deal key")
    ap.add_argument("--reshuffle", type=int, default=None, help="1-based reshuffle number to focus on")
    ap.add_argument("--json", action="store_true", help="Emit structured JSON summary")
    a = ap.parse_args()

    recs = load_deals(a.traces, a.data, a.idol, a.stage)
    if not recs:
        print("no matching traces with .config.json snapshots found")
        return
    r_idx = a.reshuffle - 1 if a.reshuffle is not None else None
    out_json: list[dict] = []
    printed = 0
    for rec in recs:
        for key, d in rec["deals"].items():
            if a.deal and a.deal not in key:
                continue
            analysis = analyze_deal(d, reshuffle_idx=r_idx)
            if not analysis["tries"]:
                continue
            printed += 1
            if a.json:
                out_json.append({
                    "idol": rec["idol"], "stage": rec["stage"], "deal": key,
                    "opening": analysis["opening"],
                    "tries": len(analysis["tries"]),
                    "reshuffle_u": analysis["reshuffle_u"],
                    "heldout": analysis["heldout"],
                    "verdict": analysis["verdict"],
                })
            else:
                print(format_report(rec["idol"], rec["stage"], key, d, analysis))
                print()
    if a.json:
        print(json.dumps(out_json, ensure_ascii=False, indent=2))
    elif not printed:
        print("no deals with reshuffles found")


if __name__ == "__main__":
    main()
