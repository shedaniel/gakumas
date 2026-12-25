# Wave 48B — Wire Wave 47D Exact Endgame Solver (`rem_turns <= 2`) & Wave 47B 2-Stage Logic `nested2` into `gk-py`, `search.py`, and Live Exams (`road.py`)

1. **Goal**
   Promote two CRN-verified battle-search upgrades into live Midterm & Final produce exams under `balanced`/`semifast` without changing produce lessons (`r=16`) or offline `produce_sim`:
   - Wire Wave 47D's exact / near-exact expectimax endgame solver (`gk_exam::endgame_evaluate`, `rem_turns <= 2`, `worlds_t2 = 32`, `POLICY[BATTLE-20]`) into `gk-py`, `search.py`, and all live produce exams (Sense, Logic, Anomaly).
   - Upgrade live Logic (`ロジック`) Midterm & Final produce exams (`POLICY[BATTLE-19]`) from Wave 45B `nested2:worlds=16,rollouts=4` to Wave 47B's 2-stage `nested2:worlds=32,rollouts=4,stage1=64,topk=3`.

2. **Commit SHA**
   Recorded in git history on branch `t3/wire-endgame-nested2-routing`.

3. **Key Changes**
   - **`crates/gk-py/src/lib.rs`**:
     - Exposed `PyExam.can_use_endgame(max_turns=2)` wrapping `gk_exam::can_use_endgame`.
     - Exposed `PyExam.endgame_evaluate(...)` wrapping `gk_exam::endgame_evaluate` inside `py.allow_threads(...)`, accepting `max_turns=2`, `worlds_t2=32`, `node_limit=50_000`, `target`, `objective`, `workers`, `seed`, `expand`, `only`, `plan_weights`, and `battle_utility` identically to `evaluate` and `nested2_evaluate`.
     - Kept `PyExam.evaluate` and `PyExam.nested2_evaluate` 100% backward-compatible.
   - **`server/gk/exam/search.py`**:
     - Added `endgame`, `endgame_turns`, `endgame_worlds`, and `endgame_node_limit` solver options to `parse_solver` for `race`, `beam`, and `nested2`.
     - Added optional `endgame_turns: int = 0` parameter to `evaluate`, `evaluate_spread`, and `choose`: when `endgame_turns > 0` (or `endgame=K` in `solver`) and `exam.can_use_endgame(K)` is true, dispatches to `PyExam.endgame_evaluate(...)` (`POLICY[BATTLE-20]`), falling back automatically to the base solver when `can_use_endgame` is false. Default remains `0` so offline callers and existing tests are unchanged unless opted in.
   - **`server/gk/agent/road.py`**:
     - Added `EXAM_ENDGAME_TURNS = 2` and `EXAM_RACE_SOLVER = "race:endgame=2"` (`POLICY[BATTLE-20]`), and upgraded `LOGIC_EXAM_SOLVER` to `"nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2"` (`POLICY[BATTLE-19]`).
     - Updated `battle_search_solver(...)` so live Midterm & Final produce exams under `effort in ("semifast", "balanced")` (with no explicit `r.args["solver"]` or `r.args["max_rollouts"]` override) route Logic to `LOGIC_EXAM_SOLVER` and Sense/Anomaly to `EXAM_RACE_SOLVER` (staying on `race r=256` for turns `>2`), while lessons stay on `r=16` (`None`) and `lossless`/unset/Idol Road stay on default `race`.
   - **Tests & Docs**:
     - Added `test_endgame_solver_through_gk_py_and_search_evaluate` in `server/tests/exam/test_rust_search.py` covering `can_use_endgame`, `parse_solver`, `PyExam.endgame_evaluate` determinism across workers, `endgame=2` token vs `endgame_turns=2` dispatch, fallback on `rem_turns > 2`, `BattleUtility`, and `evaluate_spread`.
     - Updated `test_logic_exams_route_to_nested2_while_sense_and_lessons_stay_on_race` in `server/tests/agent/test_road.py` to assert 2-stage Logic `nested2 + endgame=2`, Sense/Anomaly `race:endgame=2` (`r=256`), and lessons unchanged at `r=16`.
     - Updated `docs/decision-policy.md` (`POLICY[BATTLE-19]` & `POLICY[BATTLE-20]`), `docs/architecture.md`, `docs/setup.md`, `about/search-and-ml.md`, and `docs/waves/README.md`.

4. **Verification / CRN Results**
   - Backed by passed CRN waves:
     - **Wave 47D (`30d370ba`):** `endgame<=2 (W32)` scored `7W–2L–141T` pooled over all 3 live-routed baselines (`Agitato +97`, `白線 +533`, `Ume +68`) at `+27–300 ms`/exam single-threaded (`<100 ms` with `4` workers).
     - **Wave 47B (`39f321d9`):** 2-stage `nested2:worlds=32,rollouts=4,stage1=64,topk=3` beat Wave 45B `W16×R4` on both Logic decks (`白線 +2,344 Pt` & `25.5%` faster `10.8s` vs `14.5s`; `Ume +15,502 Pt` `11W–5L`).
   - **Build & Tests:**
     - `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib` — clean build.
     - Targeted `pytest` (`server/tests/exam/test_rust_search.py` + `server/tests/agent/test_road.py` battle-search routing tests) — passed.
     - `python3 tools/check_policy_tags.py` — `81 policy IDs match the decision policy`.
     - `git diff --check` — clean.

5. **Next Steps**
   - Observe live Midterm & Final exam logs on the next Sense and Logic produce runs to confirm `solver=race:endgame=2 (r=256)` and `solver=nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2` timing and end-turn accuracy.
