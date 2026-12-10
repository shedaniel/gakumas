"""Unit tests for tools/exam/reshuffle_study.py (E0-E4 reshuffle hypothesis analysis)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))

import reshuffle_study as rs  # noqa: E402


def _sim_fy(
    src: list[str], uniforms: list[float], backward: bool, rev_src: bool, draw_k: int, draw_front: bool = False
) -> list[str]:
    """Simulate a seeded Fisher-Yates shuffle driven by uniform draws `uniforms`."""
    arr = list(reversed(src)) if rev_src else list(src)
    n = len(arr)
    if backward and draw_front:
        for step in range(n - 1):
            i = n - 1 - step
            m = i + 1
            j = int(uniforms[step] * m)
            arr[i], arr[j] = arr[j], arr[i]
        return arr[:draw_k]
    out: list[str] = []
    if not backward:
        for i in range(min(draw_k, n)):
            m = n - i
            j = i + int(uniforms[i] * m) if m >= 2 else i
            arr[i], arr[j] = arr[j], arr[i]
            out.append(arr[i])
    else:
        for step in range(min(draw_k, n)):
            i = n - 1 - step
            m = i + 1
            j = int(uniforms[step] * m) if m >= 2 else 0
            arr[i], arr[j] = arr[j], arr[i]
            out.append(arr[i])
    return out


# ───────────────────────────── FY intervals & overlap_count ─────────────────────────────

def test_fy_intervals_and_overlap_match_same_uniform_stream_for_all_variants():
    src1 = [f"C{i}" for i in range(10)]
    src2 = [f"C{i}" for i in range(10) if i != 2]  # pile size 9 (e.g. once card removed)
    uniforms = [0.23, 0.71, 0.08, 0.55, 0.91, 0.37, 0.62, 0.14, 0.83, 0.40]

    for _, backward, rev_src, draw_front in rs.FY_VARIANTS:
        k1 = len(src1) if (backward and draw_front) else 6
        k2 = len(src2) if (backward and draw_front) else 6
        got1 = _sim_fy(src1, uniforms, backward, rev_src, draw_k=k1, draw_front=draw_front)
        got2 = _sim_fy(src2, uniforms, backward, rev_src, draw_k=k2, draw_front=draw_front)
        iv1 = rs.fy_intervals(src1, got1, backward, rev_src, draw_front=draw_front)
        iv2 = rs.fy_intervals(src2, got2, backward, rev_src, draw_front=draw_front)
        assert iv1 is not None and iv2 is not None
        want_k = 8 if (backward and draw_front) else 6
        hits, tot = rs.overlap_count(iv1, iv2)
        assert hits == tot == want_k


def test_fy_intervals_skips_trivial_last_step_and_rejects_invalid_got():
    src = ["A", "B", "C", "D"]
    iv = rs.fy_intervals(src, ["B", "D", "A", "C"], backward=False, rev_src=False)
    assert iv is not None and len(iv) == 3  # m=4, 3, 2 only (m=1 skipped)
    iv_b = rs.fy_intervals(src, ["B", "D", "A", "C"], backward=True, rev_src=False)
    assert iv_b is not None and len(iv_b) == 3
    assert rs.fy_intervals(src, ["A", "Z"], backward=False, rev_src=False) is None
    assert rs.fy_intervals(src, ["A", "B", "C", "D", "E"], backward=False, rev_src=False) is None


# ───────────────────────────── random_keys_consistent ─────────────────────────────

def test_random_keys_consistent_accepts_shared_keys_and_rejects_contradictions():
    src1 = [f"C{i}" for i in range(10)]
    src2 = [f"C{i}" for i in range(9)]
    keys = [0.51, 0.12, 0.88, 0.04, 0.63, 0.29, 0.95, 0.41, 0.77, 0.19]
    got1 = [src1[i] for i in sorted(range(len(src1)), key=lambda i: keys[i])[:6]]
    got2 = [src2[i] for i in sorted(range(len(src2)), key=lambda i: keys[i])[:6]]
    ok, checked = rs.random_keys_consistent(src1, got1, src2, got2)
    assert ok is True and checked > 0

    # Reversed relative order contradicts shared keys
    ok_rev, checked_rev = rs.random_keys_consistent(src1, got1, src2, list(reversed(got2)))
    assert ok_rev is False and checked_rev > 0

    # Partial-draw cutoff contradiction: idx 0 drawn only in 1, idx 1 drawn only in 2 (both < common_n)
    ok_cut, checked_cut = rs.random_keys_consistent(
        ["A", "B", "C", "D"], ["A", "C"],
        ["A", "B", "C"], ["B", "C"],
    )
    assert ok_cut is False and checked_cut > 0


# ───────────────────────────── classify_pair / compare_reshuffle / verdict ─────────────────────────────

def test_compare_and_verdict_e0_e1_e2_e3_e4():
    # E0 deterministic
    r_base = {"turn": 5, "src": ["A", "B", "C", "D", "E", "F"], "got": ["D", "A", "F", "B"]}
    r_same = {"turn": 5, "src": ["A", "B", "C", "D", "E", "F"], "got": ["D", "A", "F", "B"]}
    c0 = rs.compare_reshuffle(r_base, r_same)
    assert c0["kind"] == "E0_SAME_PILE" and c0["exact_got"] == (4, 4)

    # E1 reordered same multiset: position permutation (perm [3, 0, 5, 1] applied to ["B", "A", "C", "D", "E", "F"])
    r_reord_perm = {"turn": 5, "src": ["B", "A", "C", "D", "E", "F"], "got": ["D", "B", "F", "A"]}
    c1 = rs.compare_reshuffle(r_base, r_reord_perm)
    assert c1["kind"] == "E1_REORDERED" and c1["perm_pred"] == (4, 4) and c1["exact_got"] == (2, 4)

    # E1 contents-keyed (same output despite reordered discard)
    r_reord_same = {"turn": 5, "src": ["B", "A", "C", "D", "E", "F"], "got": ["D", "A", "F", "B"]}
    c1_ck = rs.compare_reshuffle(r_base, r_reord_same)
    assert c1_ck["kind"] == "E1_REORDERED" and c1_ck["exact_got"] == (4, 4)

    # E2 swapped card (same size, X replaces B at pos 1 -> perm [3, 0, 5, 1] gives ["D", "A", "F", "X"])
    r_swap = {"turn": 5, "src": ["A", "X", "C", "D", "E", "F"], "got": ["D", "A", "F", "X"]}
    c2 = rs.compare_reshuffle(r_base, r_swap)
    assert c2["kind"] == "E2_SWAPPED" and c2["perm_pred"] == (4, 4)

    # E3 smaller pile driven by same backward+asc FY uniform stream
    uniforms = [0.1, 0.7, 0.3, 0.9, 0.2, 0.5]
    s10 = [f"K{i}" for i in range(8)]
    s9 = [f"K{i}" for i in range(7)]
    r_e3_a = {"turn": 5, "src": s10, "got": _sim_fy(s10, uniforms, backward=True, rev_src=False, draw_k=5)}
    r_e3_b = {"turn": 5, "src": s9, "got": _sim_fy(s9, uniforms, backward=True, rev_src=False, draw_k=5)}
    deal = {
        "deck": s10,
        "order": s10,
        "tries": [
            {"trace": "t0.jsonl", "draws": s10, "plays": [[1, "SKIP"]], "reshuffles": [r_e3_a, {"turn": 9, "src": s10, "got": s10[:4]}]},
            {"trace": "t1.jsonl", "draws": s10, "plays": [[1, "SKIP"]], "reshuffles": [r_e3_a]},
            {"trace": "t2.jsonl", "draws": s10, "plays": [[1, "K7"]], "reshuffles": [r_e3_b]},
        ],
    }
    an = rs.analyze_deal(deal)
    assert an["opening"]["consistent"] is True
    assert an["verdict"]["E0"].startswith("SUPPORTED")
    assert an["verdict"]["E3"].startswith("FY-SUPPORTED")
    assert "back_end+asc" in an["verdict"]["E3"]
    assert "cross-reshuffle" in an["verdict"]["E4"]

    rep = rs.format_report("テスト", 1, "set:M#0", deal, an)
    assert "Reshuffle R1 pairwise comparisons" in rep
    assert "Cross-reshuffle E4" in rep
    assert "Verdict" in rep


def test_load_deals_from_explicit_trace_files(tmp_path):
    deck = ["A", "B", "C", "D", "E", "F"]
    cfg = {"idol": "テスト", "stage": 2, "deck": deck}
    for idx, got in enumerate((["D", "A", "F"], ["D", "A", "F"])):
        p = tmp_path / f"テスト-2-{100 + idx}.jsonl"
        rows = [
            {"t": 1, "turn": 1, "turns_left": 6, "hud": {"hp": 30}, "hand": deck[:3], "play": "SKIP"},
            {"t": 2, "turn": 2, "turns_left": 5, "hud": {"hp": 30}, "hand": deck[3:6], "play": "SKIP"},
            {"t": 3, "turn": 3, "turns_left": 4, "hud": {"hp": 30}, "hand": got, "play": None, "retired": True},
            {"kind": "final", "t": 4, "turn": 3, "result": "retire"},
        ]
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        (tmp_path / f"テスト-2-{100 + idx}.config.json").write_text(json.dumps(cfg))

    recs = rs.load_deals([tmp_path], tmp_path)
    assert len(recs) == 1
    d = next(iter(recs[0]["deals"].values()))
    an = rs.analyze_deal(d)
    assert len(an["tries"]) == 2
    assert an["verdict"]["E0"].startswith("SUPPORTED (3/3")


def test_turn_set_match_and_multi_battle_segment_splitting(tmp_path):
    # Unordered cards drawn in the same turn batch count as a match
    a = ["C0", "C1", "C2", "C3", "C4"]
    b = ["C0", "C1", "C2", "C4", "C3"]
    assert rs.turn_set_match(a, b, [1, 2, 2]) == (5, 5)
    assert rs.turn_set_match(a, b, [3, 1, 1]) == (3, 5)

    # Multi-battle appended trace file (two battles separated by a final mark) splits cleanly
    deck = ["A", "B", "C", "D", "E", "F"]
    cfg = {"idol": "テスト", "stage": 3, "deck": deck}
    p = tmp_path / "テスト-3-200.jsonl"
    lines = [
        {"t": 1, "turn": 1, "turns_left": 6, "hud": {"hp": 30}, "hand": deck[:3], "play": "SKIP"},
        {"t": 2, "turn": 2, "turns_left": 5, "hud": {"hp": 30}, "hand": deck[3:6], "play": "SKIP"},
        {"t": 3, "turn": 3, "turns_left": 4, "hud": {"hp": 30}, "hand": ["D", "A", "F"], "play": None, "retired": True},
        {"kind": "final", "t": 4, "turn": 3, "result": "retire"},
        {"t": 10, "turn": 1, "turns_left": 6, "hud": {"hp": 30}, "hand": deck[:3], "play": "SKIP"},
        {"t": 11, "turn": 2, "turns_left": 5, "hud": {"hp": 30}, "hand": deck[3:6], "play": "SKIP"},
        {"t": 12, "turn": 3, "turns_left": 4, "hud": {"hp": 30}, "hand": ["D", "F", "A"], "play": None, "retired": True},
        {"kind": "final", "t": 13, "turn": 3, "result": "retire"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in lines) + "\n")
    (tmp_path / "テスト-3-200.config.json").write_text(json.dumps(cfg))

    segs = rs.read_trace_segments(p)
    assert len(segs) == 2
    assert segs[0][0].endswith("#1") and segs[1][0].endswith("#2")
    assert [r["turn"] for r in segs[0][1]] == [1, 2, 3]
    assert [r["turn"] for r in segs[1][1]] == [1, 2, 3]

    recs = rs.load_deals([p], tmp_path)
    d = next(iter(recs[0]["deals"].values()))
    an = rs.analyze_deal(d)
    assert len(an["tries"]) == 2
    assert an["verdict"]["E0"].startswith("SUPPORTED (3/3")
