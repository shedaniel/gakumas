# Wave 44B — Bump Live Exam Search Rollouts to 256

1. **Goal**
   Increase live produce exam (`Midterm` & `Final`) search `max_rollouts` to **`256`** (`EXAM_ROLLOUTS = 256`) under `balanced`/`semifast` in `server/gk/agent/road.py`, while keeping produce lessons fast at `SEMIFAST_ROLLOUTS = 16`, leaving `lossless`/unset and non-produce Idol Road battles time-budgeted, and keeping offline `produce_sim` unchanged.

2. **Commit SHA**
   Recorded in git history on branch `t3/increase-live-exam-rollouts`.

3. **Key Changes**
   - **`server/gk/agent/road.py`**:
     - Added `EXAM_ROLLOUTS = 256` alongside `SEMIFAST_ROLLOUTS = 16` and `STANDARD_ROLLOUTS = 64`.
     - Updated `battle_search_rollouts()` so that under `effort in ("semifast", "balanced")` with `battle_spec is not None`, all non-lesson produce exams (Midterm and Final, excluding `is_lesson=True` and `kind in ("lesson", "oikomi")`) return `EXAM_ROLLOUTS` (`256`) instead of `16` (Midterm) / `64` (Final), while lessons remain at `SEMIFAST_ROLLOUTS` (`16`) and explicit `r.args["max_rollouts"]` overrides still take precedence.
     - Updated `play_battle()` step logging to report the exam bump (`r=256`).
     - Verified in `crates/gk-exam/src/search.rs` (`race_worker`) and `server/gk/exam/search.py` that when `max_rollouts` is set, it replaces the wall-time `budget_s` deadline rather than being truncated by it.
   - **`server/tests/agent/test_road.py`**:
     - Replaced `test_w18_final_exam_bumps_semifast_to_standard_rollouts` with `test_exam_battles_use_256_rollouts_while_lessons_stay_fast`, verifying Midterm & Final exams default to `256` under `semifast`/`balanced`, lessons stay at `16`, `lossless`/unset/Idol Road remain `None`, and explicit `r.args["max_rollouts"]` overrides work across all modes.
   - **Docs**:
     - Updated `docs/architecture.md`, `docs/setup.md`, `about/search-and-ml.md`, and `docs/waves/README.md`.

4. **Verification / CRN Results**
   - **Matched 16-deal Final Exam CRN benchmark (motivation):**
     - Sense (`Agitato`): `+58,102 Pt` (`12W–4L`)
     - Logic `やる気` (`Ume`): `+18,746 Pt` (`t=+2.42`, `13W–3L`)
     - Logic `好印象` (`白線`): `+4,739 Pt`
     - Wall-time cost: `~0.8–1.2 s` total per 12-turn exam (`~30–80 ms/decision` in Rust `dev-release`).
   - **Tests & Checks:**
     - `pytest server/tests/agent/test_road.py -k "rollout or budget or search or exam"` — `15 passed, 136 deselected in 14.87s`.
     - `python3 tools/check_policy_tags.py` — `79 policy IDs match the decision policy`.
     - `git diff --check` — clean.

5. **Next Steps**
   - Integrate into `main` and observe live Midterm/Final Exam timing and scores under `GK_TERMINAL_EFFORT=balanced`.
