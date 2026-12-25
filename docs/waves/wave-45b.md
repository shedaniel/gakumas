# Wave 45B — True Non-Clairvoyant Nested Root 2-Ply Expectimax (`W1=16, R2=4`) for Live Logic Exams

1. **Goal**
   Implement true non-clairvoyant nested root 2-ply expectimax (`nested2_evaluate`, `W1=16, R2=4`) in `crates/gk-exam/src/search.rs`, expose it via `gk-py` and `server/gk/exam/search.py` (`solver="nested2:worlds=16,rollouts=4"`), and route live **Logic (`ロジック`)** Midterm & Final produce exams to it in `server/gk/agent/road.py` under `balanced`/`semifast` while keeping Sense/Anomaly exams on `race r=256`, lessons on `r=16`, and offline `produce_sim` untouched.

2. **Commit SHA**
   Recorded in git history on branch `t3/nested2-logic-exam-search`.

3. **Key Changes**
   - **`crates/gk-exam/src/search.rs` & `crates/gk-exam/src/lib.rs`**:
     - Added `Nested2Config` (`worlds = 16`, `leaf_rollouts = 4`, `objective`, `target`, `expand`, `only`, `workers`, `seed`, `weights`, `collect_traces`, `rollout_depth`) and `nested2_evaluate(s, cfg) -> SearchResult` (`POLICY[BATTLE-19]`).
     - Fast-paths `legal_actions.len() <= 1` (`total_rollouts = 0`) and terminal ply-1 states.
     - For each root candidate `c1` across `W1` CRN-coupled root world seeds (parallelized deterministically across `cfg.workers` via `std::thread::scope`, yielding bit-identical results across worker counts), steps `c1` (advancing `end_turn_with_pool` across `turn_over`), then at ply 2 evaluates every legal follow-up action `a2` with `R2` freshly re-shuffled Heuristic rollouts (`shuffle_pile` + `playout_with_policy_with_pool(..., RolloutPolicy::Heuristic)`), taking `max_{a2}` and averaging across `W1` CRN worlds with zero clairvoyance.
     - Respects `BattleUtility` (`score_to_eval`, `drink_weight`, `drink_values`, `hp_weight`, `ScoreCurve::Piecewise`) identically to `evaluate` (`race`).
     - Added 4 Rust unit tests covering determinism & worker-count invariance, `BattleUtility` respect, single-action & terminal-turn edge cases, and non-clairvoyant ply-2 deck re-shuffling.
   - **`crates/gk-py/src/lib.rs` & `server/gk/exam/search.py`**:
     - Exposed `PyExam.nested2_evaluate(...)` and wired `solver="nested2:worlds=16,rollouts=4"` (plus `leaf_rollouts=` alias) into `search.SOLVERS`, `parse_solver`, `evaluate`, and `evaluate_spread`.
   - **`server/gk/agent/road.py`**:
     - Added `LOGIC_EXAM_SOLVER = "nested2:worlds=16,rollouts=4"` and `battle_search_solver(...)`: routes live Logic (`ロジック`) Midterm & Final produce exams under `effort in ("semifast", "balanced")` (when neither `r.args["solver"]` nor `r.args["max_rollouts"]` is explicitly overridden) to `nested2:worlds=16,rollouts=4`, while keeping Sense/Anomaly exams on `race r=256`, lessons on `r=16`, and `lossless`/unset/Idol Road on default `race`.
     - Wired `_solver_for` into `play_battle`'s `Ahead` and fallback `search.evaluate` calls (preserving `GK_KNOWN_SOLVER` precedence) and logged `config["search_solver"]`.
   - **Tests & Docs**:
     - Added Python tests in `server/tests/exam/test_rust_search.py` and `server/tests/agent/test_road.py`.
     - Updated `docs/decision-policy.md` (`POLICY[BATTLE-19]`), `docs/architecture.md`, `docs/setup.md`, `about/search-and-ml.md`, and `docs/waves/README.md`.

4. **Verification / CRN Results**
   - **Matched 16-deal non-clairvoyant Final Exam CRN benchmark (`workers=4`, motivation):**
     - Logic `好印象` (`白線`): **`+20,500 ± 8,476 Pt`** (`+8.1%`, `t=+2.42`, `11W–5L`, `4.84 s/battle`, `160 ms/dec`) vs `race r=64`.
     - Logic `やる気` (`Ume`): **`+32,142 ± 13,178 Pt`** (`+48.5%`, `t=+2.44`, `12W–4L`, `3.83 s/battle`, `140 ms/dec`) vs `race r=64` (~2× the gain of `race r=256`).
     - Sense (`Agitato`): `race r=256` (`+58,102 Pt`, `12W–4L`, `1.24 s/battle`) beat 2-ply (`+8,771 Pt`), so Sense stays on `race r=256`.
   - **Tests & Checks:**
     - `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam` — `108 passed, 0 failed, 3 ignored` (`17` lib unit tests including 4 new `nested2_evaluate` tests + `4` `impression_card_mod` + `5` `intra_turn` + `2` `logic_split_bench` + `46` `parity` + `33` `search_tests` + `1` `signature`).
     - `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib` — succeeded cleanly.
     - `PYTHONPATH=server GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/dev-release/libgk_py.so" pytest server/tests/exam/test_rust_search.py server/tests/agent/test_road.py -k "nested2 or rollout or exam or search"` — `48 passed, 136 deselected` (1 pre-existing unrelated failure `test_real_stage_snapshots_value_and_search` comparing Wave 17A deck-calculated `exam.heuristic_value()` against static `search.value(s, 'ロジック')`; all 16 `test_road.py` tests and `test_nested2_solver_through_gk_py_and_search_evaluate` passed).
     - `python3 tools/check_policy_tags.py` — `80 policy IDs match the decision policy`.
     - `git diff --check` — clean.

5. **Next Steps**
   - Integrate into `main` and observe live Logic Midterm/Final Exam timing and scores under `GK_TERMINAL_EFFORT=balanced`.
