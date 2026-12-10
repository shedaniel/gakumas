#!/usr/bin/env python3
"""Analyse reshuffles from controlled E0-E4 trials (docs/architecture.md, Fixed deals).

    server/.venv/bin/python tools/exam/reshuffle_study.py [TRACE.jsonl ...]
    server/.venv/bin/python tools/exam/reshuffle_study.py [--data DIR] [--idol IDOL] [--stage N] [--deal SUBSTR]

Reads explicit trace files (with sibling .config.json snapshots) or filters traces from
`$GK_DATA/road/traces`, groups them by deal, extracts each battle's opening draw order,
discard pile contents/order at each reshuffle, and post-reshuffle draw order, and tests:

  - E0 (same discard pile & order): determinism across repeated identical runs.
  - E1 (same multiset, reordered discard): contents-keyed vs position-permutation vs stream-shifted.
  - E2 (same pile size, swapped card): fixed per-size position permutation vs stream/content sensitivity.
  - E3 (different pile size, e.g. via a `once` card): Fisher-Yates uniform-interval consistency
    for all 4 variants (forward/backward x ascending/reversed discard), plus sort-by-random-keys check.
  - E4 (cross-turn / multi-reshuffle): comparison across reshuffles (R2+, R1 vs R2) and turn offsets.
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
from gk.exam.traces import read_file, snapshot_path  # noqa: E402

FY_VARIANTS = (
    ("fwd+asc", False, False),
    ("fwd+rev", False, True),
    ("back+asc", True, False),
    ("back+rev", True, True),
)


def lcs(a: list[str], b: list[str]) -> int:
    """Longest common subsequence length of two card sequences."""
    dp = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b):
            prev, dp[j + 1] = dp[j + 1], prev + 1 if x == y else max(dp[j + 1], dp[j])
    return dp[-1]


def fy_intervals(src: list[str], got: list[str], backward: bool, rev_src: bool) -> list[tuple[float, float]] | None:
    """Infer [lo, hi) uniform draw intervals for each random swap (m >= 2) of Fisher-Yates turning
    `src` into `got`. Returns None if `got` is not a prefix of a permutation of `src`."""
    arr = list(reversed(src)) if rev_src else list(src)
    n = len(arr)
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
        # Backward FY builds the output from the end; `got` is drawn from the top (end of deck).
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
    # Partial-draw cutoff check: for indices present in both piles (< common_n),
    # a drawn in 1 & undrawn in 2 implies k[a] < k[b] for any b undrawn in 1 & drawn in 2,
    # while pile 2 implies k[b] < k[a] — a contradiction.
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
    """Compare two reshuffle dicts `{turn, src, got}` across all E0-E4 metrics."""
    s1, g1 = list(r1["src"]), list(r1["got"])
    s2, g2 = list(r2["src"]), list(r2["got"])
    k = min(len(g1), len(g2))
    exact_hits = sum(x == y for x, y in zip(g1[:k], g2[:k]))
    lcs_hits = lcs(g1, g2)
    kind = classify_pair(s1, s2)
    perm_pred = None
    sorted_perm_pred = None
    if len(s1) == len(s2):
        p = deals.permutation(s1, g1)
        if p is not None:
            pred = [s2[idx] for idx in p if idx < len(s2)]
            n = min(len(pred), len(g2))
            perm_pred = (sum(x == y for x, y in zip(pred[:n], g2[:n])), n)
        sp = deals.permutation(sorted(s1), g1)
        if sp is not None:
            ss2 = sorted(s2)
            pred_s = [ss2[idx] for idx in sp if idx < len(ss2)]
            n = min(len(pred_s), len(g2))
            sorted_perm_pred = (sum(x == y for x, y in zip(pred_s[:n], g2[:n])), n)
    fy: dict[str, tuple[int, int]] = {}
    for name, back, rev in FY_VARIANTS:
        iv1 = fy_intervals(s1, g1, back, rev)
        iv2 = fy_intervals(s2, g2, back, rev)
        if iv1 is not None and iv2 is not None:
            fy[name] = overlap_count(iv1, iv2)
    rk = random_keys_consistent(s1, g1, s2, g2)
    return {
        "kind": kind,
        "turn1": r1["turn"],
        "turn2": r2["turn"],
        "same_turn": r1["turn"] == r2["turn"],
        "size1": len(s1),
        "size2": len(s2),
        "exact_got": (exact_hits, k),
        "lcs_got": (lcs_hits, k),
        "perm_pred": perm_pred,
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
    """Synthesize E0-E4 hypothesis verdicts from pairwise and cross-reshuffle comparisons."""
    all_same_k = [p["cmp"] for pairs in by_reshuffle.values() for p in pairs]
    e0 = [c for c in all_same_k if c["kind"] == "E0_SAME_PILE" and c["exact_got"][1] > 0]
    e1 = [c for c in all_same_k if c["kind"] == "E1_REORDERED" and c["exact_got"][1] > 0]
    e2 = [c for c in all_same_k if c["kind"] == "E2_SWAPPED" and c["exact_got"][1] > 0]
    e3 = [c for c in all_same_k if c["kind"] == "E3_DIFF_SIZE" and c["exact_got"][1] > 0]
    diff_turn = [c for c in all_same_k if not c["same_turn"] and c["exact_got"][1] > 0]

    # E0: determinism
    if not e0:
        v_e0 = "NO DATA (need >=2 tries with identical discard pile)"
    else:
        hits = sum(c["exact_got"][0] for c in e0)
        tot = sum(c["exact_got"][1] for c in e0)
        v_e0 = (f"SUPPORTED ({hits}/{tot} exact draws across {len(e0)} pair(s))"
                if hits == tot else
                f"REJECTED ({hits}/{tot} exact draws across {len(e0)} pair(s) — non-deterministic)")

    # E1: reordered same multiset
    if not e1:
        v_e1 = "NO DATA (need same-multiset reordered discard pair)"
    else:
        ex_h = sum(c["exact_got"][0] for c in e1)
        ex_t = sum(c["exact_got"][1] for c in e1)
        pm_h = sum(c["perm_pred"][0] for c in e1 if c["perm_pred"])
        pm_t = sum(c["perm_pred"][1] for c in e1 if c["perm_pred"])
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
        pm_h = sum(c["perm_pred"][0] for c in e2 if c["perm_pred"])
        pm_t = sum(c["perm_pred"][1] for c in e2 if c["perm_pred"])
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
        fy_totals: dict[str, list[int]] = {name: [0, 0] for name, _, _ in FY_VARIANTS}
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

    # E4: cross-turn / multi-reshuffle
    r2_plus = [p["cmp"] for k, pairs in by_reshuffle.items() if k >= 1 for p in pairs if p["cmp"]["exact_got"][1] > 0]
    if not diff_turn and not cross_reshuffle and not r2_plus:
        v_e4 = "NO DATA (need multi-reshuffle traces or reshuffles on different turns)"
    else:
        parts = []
        if r2_plus:
            h = sum(c["exact_got"][0] for c in r2_plus)
            t = sum(c["exact_got"][1] for c in r2_plus)
            parts.append(f"R2+ same-index exact={h}/{t} ({len(r2_plus)} pairs)")
        if diff_turn:
            h = sum(c["exact_got"][0] for c in diff_turn)
            t = sum(c["exact_got"][1] for c in diff_turn)
            parts.append(f"diff-turn exact={h}/{t} ({len(diff_turn)} pairs)")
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

    # Overall takeaway
    if v_e0.startswith("REJECTED"):
        overall = "Reshuffle is NON-DETERMINISTIC even on identical discard piles."
    elif v_e1.startswith("CONTENTS-KEYED"):
        overall = "Deterministic and contents-keyed (same multiset -> same order)."
    elif v_e1.startswith("POSITION-PERMUTATION") or v_e2.startswith("POSITION-PERMUTATION"):
        if v_e3.startswith("FY-SUPPORTED"):
            overall = "Deterministic seeded Fisher-Yates stream across pile sizes — seed recovery viable."
        else:
            overall = "Deterministic position permutation on same-size piles; check E3 for cross-size rule."
    elif v_e3.startswith("FY-SUPPORTED"):
        overall = "E3 fits a Fisher-Yates uniform stream; confirm E0/E1/E2."
    elif v_e0.startswith("SUPPORTED"):
        overall = "Deterministic on identical piles (E0 holds); run E1-E3 or inspect mismatches to pin mechanism."
    else:
        overall = "Insufficient paired reshuffle data — collect E0-E3 trials."

    return {"E0": v_e0, "E1": v_e1, "E2": v_e2, "E3": v_e3, "E4": v_e4, "overall": overall}


def analyze_deal(deal: dict, reshuffle_idx: int | None = None) -> dict:
    """Analyze all tries and reshuffles of a single deal dict from `deals.add_trace`."""
    tries = [t for t in deal.get("tries") or [] if t.get("reshuffles")]
    opening = opening_agreement(deal.get("tries") or [])
    max_r = max((len(t.get("reshuffles") or []) for t in tries), default=0)
    ks = [reshuffle_idx] if reshuffle_idx is not None else list(range(max_r))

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
                pairs.append({"i": i, "j": j, "cmp": compare_reshuffle(t1["reshuffles"][k], t2["reshuffles"][k])})
        if pairs:
            by_reshuffle[k] = pairs

    # E4: cross-reshuffle comparisons within each try (R1 vs R2, ...)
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
    return {
        "opening": opening,
        "tries": tries,
        "by_reshuffle": by_reshuffle,
        "cross_reshuffle": cross_reshuffle,
        "verdict": verdict,
    }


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
    """Load trace files into stage deal records via `deals.add_trace`."""
    recs: dict[tuple[str, str], dict] = {}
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
        rows, marks = read_file(p)
        key = (c_idol, str(c_stage))
        rec = recs.setdefault(key, {"idol": c_idol, "stage": c_stage, "deals": {}})
        deals.add_trace(rec, p.name, rows, marks, cfg)
    return [recs[k] for k in sorted(recs)]


def format_report(idol: str, stage, key: str, deal: dict, analysis: dict) -> str:
    """Format a human-readable summary table + E0-E4 verdict for one deal."""
    lines: list[str] = []
    tries = analysis["tries"]
    op = analysis["opening"]
    op_str = "SAME" if op["consistent"] else f"DIFFER ({op['differed']}/{op['agreed'] + op['differed']})"
    lines.append(f"=== {idol}-{stage} {key[:72]} ({len(tries)} tries with reshuffles; opening {op_str}) ===")
    if deal.get("order"):
        lines.append(f"  opening ({len(deal['order'])}/{len(deal.get('deck') or [])}): {' / '.join(deal['order'][:9])}"
                     + (" ..." if len(deal["order"]) > 9 else ""))
    lines.append("  idx  trace                          R1_turn  pile  plays_before_R1              got_R1")
    for i, t in enumerate(tries):
        r0 = t["reshuffles"][0]
        plays_before = [f"T{p[0]}:{p[1]}" for p in (t.get("plays") or []) if p[0] < r0["turn"]]
        pstr = ",".join(plays_before[:4]) + ("..." if len(plays_before) > 4 else "")
        gstr = ", ".join(r0["got"][:6])
        lines.append(f"  [{i:<2}] {t['trace']:<30} T{r0['turn']:<7} {len(r0['src']):<5} {pstr:<28} [{gstr}]")
        for k, rk in enumerate(t["reshuffles"][1:], start=2):
            lines.append(f"       └─ R{k}: T{rk['turn']} pile={len(rk['src'])} got=[{', '.join(rk['got'][:6])}]")

    for k, pairs in sorted(analysis["by_reshuffle"].items()):
        lines.append(f"\n  -- Reshuffle R{k + 1} pairwise comparisons ({len(pairs)} pairs) --")
        lines.append("  pair    class          turns    sizes    exact   lcs     perm    sorted  FY(best)          random_keys")
        for p in pairs:
            c = p["cmp"]
            ex = f"{c['exact_got'][0]}/{c['exact_got'][1]}"
            lc = f"{c['lcs_got'][0]}/{c['lcs_got'][1]}"
            pm = f"{c['perm_pred'][0]}/{c['perm_pred'][1]}" if c["perm_pred"] else "-"
            sp = f"{c['sorted_perm_pred'][0]}/{c['sorted_perm_pred'][1]}" if c["sorted_perm_pred"] else "-"
            if c["fy"]:
                best_fy = max(c["fy"].items(), key=lambda kv: (kv[1][0] / kv[1][1] if kv[1][1] else -1, kv[1][0]))
                fy_s = f"{best_fy[0]}:{best_fy[1][0]}/{best_fy[1][1]}"
            else:
                fy_s = "-"
            rk_ok, rk_n = c["random_keys"]
            rk_s = f"{'OK' if rk_ok else 'NO'}({rk_n})"
            lines.append(
                f"  ({p['i']},{p['j']})  {c['kind']:<14} T{c['turn1']}/T{c['turn2']:<4} "
                f"{c['size1']}v{c['size2']:<5} {ex:<7} {lc:<7} {pm:<7} {sp:<7} {fy_s:<17} {rk_s}"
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
