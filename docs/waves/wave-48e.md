# Wave 48E: Deduplicate Legend Rating Curves Between `gk-exam` and `gk-produce`

## 1. Goal

Make `gk-exam` the single source of truth for the **定期公演『初』 レジェンド** Midterm & Final piecewise score-to-`評価値` curves, fail slope, and rank/stat bonus constants, and route `crates/gk-produce/src/rating.rs` through `gk-exam` with zero duplicated piecewise tables and exact numerical parity across all breakpoints.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-48e.md` (committed on branch `t3/dedupe-legend-rating-curves`).

## 3. Key Changes

- **[crates/gk-exam/src/state.rs](../../crates/gk-exam/src/state.rs)** & **[crates/gk-exam/src/lib.rs](../../crates/gk-exam/src/lib.rs):**
  - Exported `LEGEND_MIDTERM_BASE_SEGMENTS`, `LEGEND_MIDTERM_FAIL_SLOPE` (`0.22`), `LEGEND_FINAL_BASE_SEGMENTS`, `eval_segments_i64`, and added `eval_segments_slope_i64` (right-derivative slope evaluator for `score >= 0`, `0.0` for `score < 0`).
  - Exported rank bonus / stat bonus tables `LEGEND_MIDTERM_RANK_STAT_BONUSES` (`[80, 40, 20]`), `LEGEND_FINAL_RANK_STAT_BONUSES` (`[160, 80, 40]`), and `LEGEND_FINAL_RANK_BONUSES` (`[1700, 900, 500]`), deriving `LEGEND_FINAL_RANK{1,2,3}_EVAL` and `LEGEND_MIDTERM_RANK{1,2,3}_STAT_EVAL` directly from them via exact integer `const` expressions.
  - Replaced repeated `0.22` literals in `ScoreCurve::legend_midterm*` with `LEGEND_MIDTERM_FAIL_SLOPE`.
  - Re-exported all shared Legend curve constants and segment evaluators at the `gk_exam` crate root (`crates/gk-exam/src/lib.rs`).
- **[crates/gk-produce/src/rating.rs](../../crates/gk-produce/src/rating.rs):**
  - Removed all duplicated piecewise `if/else` tables from `midterm_eval_legend`, `final_eval_legend`, `marginal_midterm_eval`, and `marginal_final_eval`, routing them directly to `gk_exam::{LEGEND_MIDTERM_BASE_SEGMENTS, LEGEND_MIDTERM_FAIL_SLOPE, LEGEND_FINAL_BASE_SEGMENTS, eval_segments_i64, eval_segments_slope_i64}`.
  - Routed `midterm_rank_stat_bonus`, `final_rank_stat_bonus`, and `final_rank_bonus` through `gk_exam::{LEGEND_MIDTERM_RANK_STAT_BONUSES, LEGEND_FINAL_RANK_STAT_BONUSES, LEGEND_FINAL_RANK_BONUSES}`.
  - Net production `src/` change: **-21 LOC** (`+73 / -94`; `rating.rs` alone `-59 LOC`).
- **[crates/gk-produce/tests/rating_and_sim_tests.rs](../../crates/gk-produce/tests/rating_and_sim_tests.rs):**
  - Added `legend_rating_parity_with_gk_exam_score_curve` verifying exact numerical parity between `gk_exam::ScoreCurve::{legend_midterm_base, legend_final_base}` and `gk_produce::rating::{midterm_eval_legend, final_eval_legend, marginal_midterm_eval, marginal_final_eval}` across 42 test points covering all breakpoints (`-100`, `-1`, `0`, `10k`, `20k`, `30k`, `40k`, `50k`, `60k`, `80k`, `100k`, `200k`, `300k`, `400k`, `500k`, `600k`, `1M`, `2M`, `3M`, and `±1` around every knot), plus exact equality of `LEGEND_{MIDTERM,FINAL}_RANK*_EVAL` against `gk-produce` bonus functions.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce`:
  - **222 passed; 0 failed; 8 ignored** across all 18 test targets (including `tests/rating_and_sim_tests.rs`: `9 passed; 0 failed`).
- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam --lib --test parity --test search_tests --test intra_turn --test impression_card_mod --test signature --test logic_split_bench`:
  - **120 passed; 0 failed; 3 ignored** (`src/lib.rs`: 29, `parity`: 46, `search_tests`: 33, `intra_turn`: 5, `impression_card_mod`: 4, `logic_split_bench`: 2, `signature`: 1).
  - Note: Running `-p gk-exam` without target filters hits a pre-existing unrelated compile error in `crates/gk-exam/tests/endgame_bench.rs:573` (`nested2_evaluate(view, &cfg)` missing 3rd argument `Option<&DistillModel>`), left untouched as out of scope.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/dedupe-legend-rating-curves` alongside sibling Wave 48 DRY cleanup branches.
