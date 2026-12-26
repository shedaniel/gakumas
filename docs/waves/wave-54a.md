# Wave 54A — Retire `q_v2.npz` Default Routing on Sense (`POLICY[PICK-03]` / `POLICY[BATTLE-12]`)

## Goal

Retire Sense (`センス`) default `q_v2.npz` rollout routing across Rust produce/battle search and desktop Python search so Sense defaults to **Pure Heuristic** (`PlanWeights::sense()` + `race r=256 + endgame<=2`), matching Logic, following Wave 51B's (`1b71b233`) 50-run matched CRN result where SPSA-tuned Sense Pure Heuristic surpassed `q_v2.npz` on every primary metric (`19,888.1` vs `19,827.1` Mean Eval, `20,698` vs `19,830` p50, `412,536` vs `403,091` Final Pt, `100%` vs `96%` Final pass, `52%` vs `50%` `>=SSS`, `50/50` vs `48/50` Mid #1), while preserving explicit `--distill-model` / `distill_model` / `policy_path` / `GK_DISTILL_PLANS` opt-in capability and leaving Anomaly on `q_v2.npz`.

## Key Changes

- **Rust battle & produce routing (`POLICY[BATTLE-12]` / `POLICY[PICK-03]`):**
  - `crates/gk-exam/src/search.rs`: updated `should_use_heuristic_for_state` to return `matches!(plan_of(s), "ロジック" | "センス")` and updated unit test `should_use_heuristic_for_state_targets_logic_and_sense_decks`.
  - `crates/gk-produce/src/pick.rs`: updated `should_use_heuristic_for_deck` to return `matches!(plan, Some("ロジック" | "センス"))` (surgical edit only).
  - `crates/gk-produce/src/shop_replay.rs`: applied `crate::pick::should_use_heuristic_for_deck` inside batched shop drink pricing (`eval_drink_loadouts`) so Logic and Sense W13 shop drink pricing consistently uses Pure Heuristic instead of leaking `state.model`.
  - `crates/gk-py/src/lib.rs`: updated `PyExam::should_use_heuristic` docstring for Logic and Sense.
- **Desktop Python search routing:**
  - `server/gk/exam/_rust.py`: narrowed `_DEFAULT_HYBRID_PLANS` to `frozenset(("アノマリー",))` and updated docstrings.
  - `server/gk/exam/search.py`: extended `_prefer_heuristic` fast-path guard from `plan_of(s) != "ロジック"` to `plan_of(s) not in ("ロジック", "センス")` so `PyExam.should_use_heuristic()` is consulted for Sense across all budgets and rollout caps while `policy_path` and `GK_DISTILL_PLANS` overrides remain intact.
- **Tests & documentation:**
  - Updated `crates/gk-produce/tests/logic_specialty_tests.rs`, `crates/gk-produce/tests/wave10c_inner.rs`, `crates/gk-produce/tests/wave10d_schedule.rs`, `server/tests/exam/test_rust_search.py`, and `server/tests/exam/test_produce_pick.py`.
  - Updated `docs/decision-policy.md` (`POLICY[PICK-03]`, `POLICY[BATTLE-12]`), `docs/architecture.md`, `docs/setup.md`, `about/search-and-ml.md`, and `docs/waves/README.md`.

## Verification

- **`CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-exam -p gk-produce`:** all tests passed (`0` failures, `0` warnings; `gk-exam` unit + integration, `gk-produce` unit + integration including `wave10c_inner` and `wave10d_schedule` verifying bit-exact `Some(q_v2) == None` parity on Sense).
- **`CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py`:** built cleanly (`0` warnings).
- **Python exam & terminal pytests** (`GK_PY_SO=<worktree>/target/dev-release/libgk_py.so`):
  - `server/tests/exam/test_produce_pick.py` + `server/tests/exam/test_rust_search.py` (`-k "not test_real_stage_snapshots_value_and_search"`): `57 passed` (`0` failed; note `test_real_stage_snapshots_value_and_search` is a pre-existing Logic heuristic parity mismatch, and `test_emulator`/`test_live`/`test_traces` require optional `httpx2` not installed in the `--no-sync` env).
  - `server/tests/agent/test_terminal.py -k "distill or heuristic"`: `1 passed`.
- **`python3 tools/check_policy_tags.py`:** `81 policy IDs match the decision policy`.
- **`git diff --check`:** clean.

## Next Steps

- Integrate `t3/retire-sense-qv2-default` into `main` and rebuild `target/release/libgk_py.so` before the next live Sense run.
