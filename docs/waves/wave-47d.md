# Wave 47D — Exact / Near-Exact Expectimax Endgame Solver (`crates/gk-exam/src/endgame.rs`)

1. **Goal**
   Implement a standalone, zero-hardcoding, strictly non-clairvoyant exact / near-exact expectimax endgame solver (`crates/gk-exam/src/endgame.rs`) for the final 1–3 turns of exams (`rem_turns <= 2..3`), verify it with unit tests, and benchmark the `rem_turns <= 2` vs `rem_turns <= 3` score-vs-latency Pareto frontier across Sense (`Agitato`), Logic `好印象` (`葛城リーリヤ【白線】`), and Logic `やる気` (`花海佑芽【The Rolling Riceball】`) Final Exams.

2. **Commit SHA**
   Recorded in git history on branch `t3/exact-endgame-solver`.

3. **Key Changes**
   - **`crates/gk-exam/src/endgame.rs` & `crates/gk-exam/src/lib.rs`**:
     - Added `EndgameConfig` (`POLICY[BATTLE-20]`), `can_use_endgame(s, max_rem_turns)`, and `endgame_evaluate(s, cfg) -> SearchResult` (exact same return shape as `evaluate` and `nested2_evaluate`; zero edits to `search.rs`).
     - **Strict non-clairvoyance:** `canonicalize_hidden_deck` sorts the hidden portion of `s.deck` at entry and after every draw so hidden deck order can never leak into decisions. `TrackingRng` wraps `ExamRng` to distinguish 100% deterministic transitions from stochastic draws / RNG effects.
     - **Exact final turn (`rem_turns == 1`):** Exact DFS over all legal actions (`Action::Play`, `Action::Drink`, `Action::Rest`, choice-point `variants`, `ExtraPlay`, `RepeatNext`, `ExtraTurn` continuing into the extra turn), respecting `BattleUtility` (`score_curve`, `hp_weight`, `drink_weight`, `drink_values`, `clear_bonus`, `lesson_eval`). Deduplicates identical hand cards / identical-value drink slots and memoizes intra-turn states with a 128-bit state fingerprint.
     - **Exact small-deck & CRN expectimax (`rem_turns == 2..3`):** Exact enumeration for 1-card intra-turn draws from `<=4` hidden cards and turn-boundary draws when `deck.len() <= 5` (no reshuffle, at most `C(5,3)=10` hands); CRN-paired worlds (`worlds_t2`, `worlds_t3`, `worlds_t2_nested`, `intra_draw_worlds`) otherwise, with optional `top_k_t3` screening and hard `node_limit` / `max_depth` fail-safes.
     - Added 8 unit tests covering optimal multi-card + drink finisher order, 2-turn setup-to-finisher planning, 3-turn setup-buff-finisher planning, strict non-clairvoyance (`to_bits()` invariance + exact 4-card draw expectation), `ExtraTurn` continuation, `BattleUtility` drink/HP conservation, `node_limit` fail-safe, and `workers=1` vs `workers=2` bit-exact determinism.
   - **`crates/gk-exam/tests/endgame_bench.rs`**:
     - Added 50-deal matched-CRN Final Exam benchmark across all 3 archetypes (`Agitato`, `白線`, `Ume`) with 3 SSR Final Exam drinks each, forking Baseline, `+ endgame<=2 (W32)`, and `+ endgame<=3 (W8×4, k=4)` from the exact same `rem_turns == 3` snapshot.
   - **Docs**:
     - Added `POLICY[BATTLE-20]` to `docs/decision-policy.md`, saved this report, and updated `docs/waves/README.md`.

4. **Verification / CRN Results**
   - **Matched 50-deal CRN Final Exam Benchmark (`GK_BENCH_DEALS=50`, 1 worker per exam, 3 SSR drinks equipped):**

     | Archetype | Baseline | Arm | Base Pt | Cand Pt | Paired Δ Pt ± SE | t-stat | W–L–T | Exam Mean ms (p99) | Tail-3 Mean ms (p99) |
     |---|---|---|---:|---:|---:|---:|---:|---:|---:|
     | **Sense `Agitato`** | `race r=256` | Baseline | 128,094 | 128,094 | `0 ± 0` | `0.00` | `0W–0L–50T` | 6,289.4 (10,020.7) | 81.5 (317.4) |
     | **Sense `Agitato`** | `race r=256` | `+ endgame<=2 (W32)` | 128,094 | 128,191 | **`+97 ± 106`** | `+0.91` | `3W–1L–46T` | 6,589.3 (10,563.6) | 381.4 (1,769.6) |
     | **Sense `Agitato`** | `race r=256` | `+ endgame<=3 (W8×4,k4)` | 128,094 | 129,909 | **`+1,815 ± 1,197`** | `+1.52` | `6W–3L–41T` | 9,407.8 (38,572.2) | 3,200.0 (33,717.5) |
     | **Logic `好印象` (`白線`)** | `race r=256` | Baseline | 149,464 | 149,464 | `0 ± 0` | `0.00` | `0W–0L–50T` | 3,083.4 (5,909.7) | 31.1 (183.9) |
     | **Logic `好印象` (`白線`)** | `race r=256` | `+ endgame<=2 (W32)` | 149,464 | 149,297 | `-167 ± 227` | `-0.73` | `2W–1L–47T` | 3,132.8 (5,868.7) | 80.5 (843.9) |
     | **Logic `好印象` (`白線`)** | `race r=256` | `+ endgame<=3 (W8×4,k4)` | 149,464 | 149,531 | `+67 ± 566` | `+0.12` | `7W–5L–38T` | 3,975.0 (16,757.8) | 922.7 (10,973.4) |
     | **Logic `好印象` (`白線`)** | `nested2 W16×R4` | Baseline | 156,927 | 156,927 | `0 ± 0` | `0.00` | `0W–0L–50T` | 28,473.8 (46,102.4) | 235.9 (916.4) |
     | **Logic `好印象` (`白線`)** | `nested2 W16×R4` | `+ endgame<=2 (W32)` | 156,927 | 157,460 | **`+533 ± 765`** | `+0.70` | `3W–1L–46T` | 28,546.1 (46,213.6) | 308.3 (2,364.8) |
     | **Logic `好印象` (`白線`)** | `nested2 W16×R4` | `+ endgame<=3 (W8×4,k4)` | 156,927 | 156,455 | `-473 ± 1,070` | `-0.44` | `7W–7L–36T` | 29,492.6 (46,154.7) | 1,254.8 (15,569.4) |
     | **Logic `やる気` (`Ume`)** | `race r=256` | Baseline | 68,962 | 68,962 | `0 ± 0` | `0.00` | `0W–0L–50T` | 1,251.1 (3,352.3) | 11.9 (92.6) |
     | **Logic `やる気` (`Ume`)** | `race r=256` | `+ endgame<=2 (W32)` | 68,962 | 68,961 | `-1 ± 1` | `-1.00` | `0W–1L–49T` | 1,278.4 (3,418.0) | 39.3 (512.8) |
     | **Logic `やる気` (`Ume`)** | `race r=256` | `+ endgame<=3 (W8×4,k4)` | 68,962 | 69,024 | `+62 ± 115` | `+0.54` | `5W–2L–43T` | 1,413.3 (3,635.3) | 174.1 (1,354.2) |
     | **Logic `やる気` (`Ume`)** | `nested2 W16×R4` | Baseline | 83,825 | 83,825 | `0 ± 0` | `0.00` | `0W–0L–50T` | 8,702.1 (11,374.0) | 65.3 (551.9) |
     | **Logic `やる気` (`Ume`)** | `nested2 W16×R4` | `+ endgame<=2 (W32)` | 83,825 | 83,893 | **`+68 ± 68`** | `+1.00` | `1W–0L–49T` | 8,729.2 (11,396.7) | 92.3 (495.3) |
     | **Logic `やる気` (`Ume`)** | `nested2 W16×R4` | `+ endgame<=3 (W8×4,k4)` | 83,825 | 83,799 | `-26 ± 150` | `-0.17` | `3W–2L–45T` | 8,857.5 (11,681.8) | 220.6 (2,403.7) |

   - **Tests & Checks:**
     - `CARGO_BUILD_JOBS=4 cargo test --profile dev-release -p gk-exam` — all tests pass cleanly.
     - `python3 tools/check_policy_tags.py` — `81 policy IDs match the decision policy`.
     - `git diff --check` — clean.

5. **Next Steps**
   - **Ready to wire `endgame<=2 (W32)` into live exams** via `gk-py` / `search.py` / `road.py` (strictly non-clairvoyant, `7W–2L–141T` pooled over live baselines at only `+27–300 ms`/exam single-threaded, faster with `workers=4`).
   - Keep `endgame<=3` opt-in for now: while Sense saw `+1,815 ± 1,197 Pt` (`t=+1.52`, `6W–3L`), its `p99` tail (`33.7 s`) needs a per-decision wall-time / tighter `node_limit` budget before live activation, and Logic `rem_turns == 3` is better served by `nested2 W16×R4` until `W3 >= 16` is affordable.
