# Wave 69I (Part 1) — Per-Loadout `plan_weights` & `battle_policy` Schema and End-to-End Threading

## 1. Goal

Enable every saved loadout JSON (`loadout_<idol>.json`, `SavedLoadoutFile`, `SearchReport`, `terminal_setup`) to carry optional per-loadout `plan_weights` (`PlanWeights`) and `battle_policy` (`"auto" | "heuristic" | "distilled"`) overrides, threaded cleanly end-to-end across `gk-exam`, `gk-produce`, `gk-py`, `produce_sim`, and Python Live Ops (`terminal.py`, `produce.py`, `final_retry.py`, `road.py`, `search.py`) with zero global per-idol hardcoding and strict fail-closed validation.

## 2. Commit SHA

Pending local commit on `t3/wave-69i-per-loadout-plan-weights`.

## 3. Key Changes

- **`crates/gk-exam/src/{search.rs,endgame.rs,lib.rs}`:**
  - Switched `PlanWeights` to struct-level `#[serde(default, deny_unknown_fields)]` so partial or full JSON objects deserialize cleanly against `PlanWeights::default()` while rejecting unknown fields fail-closed.
  - Added `BattlePolicyMode` (`Auto`, `Heuristic`, `Distilled`, `#[serde(rename_all = "snake_case")]`) and DRY `resolve_use_heuristic(mode, default_heuristic)`.
  - Extracted DRY `weights_for_with_base(s, base)` (called by `weights_for(s)`) so Logic deck-profile scaling (`imp_rate`/`motivation`/`genki`) and Sense `good_excess` gating apply cleanly to custom base weights, and wired it into `evaluate_inner`, `evaluate_spread`, `beam_evaluate`, `nested2_evaluate`, `endgame_evaluate` (forwarding raw `cfg.weights` in `fallback_race_config` to avoid double-scaling), and new `rollout_decks_with_weights` (preserving backwards-compatible `rollout_decks` and `rollout_decks_with_utility`).
- **`crates/gk-produce/src/`:**
  - Added `#[serde(default, skip_serializing_if = "Option::is_none")]` `plan_weights: Option<PlanWeights>` and `battle_policy: Option<BattlePolicyMode>` to `SavedLoadoutFile` (`loadout.rs`), `SearchReport` (`loadout_search.rs`), `ProduceSimConfig` (`sim.rs`), `Setup` (`formation.rs`, copied onto `config` in `restore_setup_with_inventory`), and `ProduceStageSpec` / `NormalizedStage` (`pick.rs`).
  - Threaded both fields through `sim.rs` (`SimState`, `eval_stage_spec_for`, battle dispatch, `play_greedy_battle`, `play_with_probe`, `play_searched_battle`), `future_deck.rs` (`play`), `pick.rs` (`rollout_decks_coupled_resolved`, `rollout_drinks_coupled`, calibration search), `shop_replay.rs` (`eval_drink_loadouts`), `retry.rs` (`evaluate_final_retry`, preserving fail-closed `model.is_none()` when distilled is selected), and `bin/produce_sim.rs` (via backwards-compatible `load_saved_loadout_file`).
- **`crates/gk-py/src/{lib.rs,produce.rs}`:**
  - Added DRY `extract_plan_weights` accepting `None`, `str` (`PlanWeights::for_plan`), or `dict` (`json.dumps(..., allow_nan=False)` -> `PlanWeights` serde, failing closed with `PyValueError` on unknown keys/non-finite floats/bad types) and wired it into `PyExam::{playout, evaluate, beam_evaluate, nested2_evaluate, endgame_evaluate, evaluate_spread, evaluate_choices, play_game}`.
  - Added `plan_weights` and `battle_policy` to `FlexibleProduceStageJson` (`parse_produce_stage_json`) and verified `terminal_shared_cache_key` hashes both fields via `ProduceSimConfig`.
- **Python Live Ops (`server/gk/agent/` & `server/gk/exam/`):**
  - `terminal.py`: preserved non-`None` `plan_weights` and `battle_policy` in `_normalize_setup` (stripped when `None`).
  - `produce.py` & `final_retry.py`: attached `plan_weights` and `battle_policy` from `state.terminal_setup` via shared `_attach_loadout_battle_policy` onto `battle_spec`, `ProduceState.to_state_cfg()`, and `final_retry` `cfg`.
  - `road.py` & `search.py`: added fail-closed `_validate_battle_policy` (validated before endgame dispatch) and `_validate_plan_weights`, wired `battle_policy` into `_resolve_search_model` (resolving `"distilled"` unconditionally via `all_plans=True` and failing closed if unavailable), and threaded `plan_weights` and `battle_policy` from `battle_spec` through `search.evaluate`, `search.evaluate_choices`, `search.evaluate_spread`, `road.start_choice`, and `road.decide_choice`.
- **Docs:** Updated [docs/architecture.md](../architecture.md) and [docs/waves/README.md](README.md).

## 4. Verification / CRN Results

- `cargo check --workspace` — **PASS** (`0` errors, `0` warnings)
- `cargo check --target wasm32-unknown-unknown -p gk-produce -p gk-wasm` — **PASS** (`0` errors, `0` warnings)
- `GK_DATA=/media/gakumas/data cargo test -p gk-exam -p gk-produce --lib` — **PASS** (`gk-exam`: `36 passed, 1 ignored`; `gk-produce`: `155 passed, 3 ignored`)
- `cargo build -p gk-py && cargo test -p gk-py --lib terminal_shared_cache_tests` — **PASS** (`2 passed`)
- Targeted Python pytest against worktree `target/debug/libgk_py.so`:
  - `server/tests/exam/test_search.py` — **PASS** (`25 passed`, including dict `plan_weights` + fail-closed unknown-field test and `battle_policy` routing)
  - `server/tests/agent/test_terminal.py` (targeted) — **PASS** (`5 passed`)
  - `server/tests/agent/test_final_retry.py` (targeted) — **PASS** (`1 passed`)
- `python3 tools/check_policy_tags.py` — **PASS** (`81 policy IDs match the decision policy`)
- `git diff --check` — **PASS**

## 5. Next Steps

- Wave 69I (Part 2): Per-loadout SPSA weight tuning CLI / workflow writing tuned `plan_weights` & `battle_policy` into `loadout_<idol>.json` and CRN-gating candidates on held-out seeds.
