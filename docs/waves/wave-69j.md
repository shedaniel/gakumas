# Wave 69J — Plan-Generic Per-Loadout SPSA Weight Auto-Tuner

## 1. Goal

Add a plan-generic, `wasm32`-clean per-loadout SPSA weight auto-tuning core (`crates/gk-produce/src/weight_tune.rs`) and CLI binary (`crates/gk-produce/src/bin/tune_weights.rs`) on top of Wave 69I (`f750aa1a`) so any saved `loadout_<idol>.json` can tune and store its own CRN-verified `plan_weights` with zero global override mutexes and zero hardcoded idol or card names.

## 2. Commit SHA

Pending local commit on `t3/wave-69j-per-loadout-auto-tuner`.

## 3. Key Changes

- **`crates/gk-produce/src/weight_tune.rs`** (exported from `crates/gk-produce/src/lib.rs`, `wasm32`-clean):
  - Plan-generic parameter tables (`SENSE_PARAMS` 24 dims, `LOGIC_PARAMS` 16 dims, `ANOMALY_PARAMS` 8 dims) with fail-closed `canonical_plan`, `plan_params`, and `baseline_weights` (bypassing global override mutexes).
  - Log-space transforms (`to_vec` / `from_vec`), `round_weights`, and log-space geometric shrinkage (`shrink_log_space` with `alpha ∈ [0, 1]`).
  - `SpsaOptimizer` with warm-start from `saved.plan_weights`, box bounds (`max_log_shift`), per-iteration clipping (`max_step`), and Polyak-Ruppert averaging.
  - Strict held-out CRN promotion gate (`evaluate_crn_gate`, reusing `pick::paired_stats`, enforcing `mean_delta > 0 && mean_delta > min_se_ratio * se`), `validate_disjoint_seed_ranges`, and `merge_loadout_json` preserving all existing JSON keys.
- **`crates/gk-produce/src/bin/tune_weights.rs`**:
  - Supports `--mode race` (harvested W10/W18 battle snapshots), `--mode produce` (full 18-week produce CRN runs), and `--mode playout`, passing candidate `PlanWeights` directly via `ProduceSimConfig.plan_weights` and `SearchConfig.weights`.
  - Runs the disjoint held-out full-produce CRN promotion gate (`--val-seeds`, `--min-se-ratio`, default `1.0`) before atomically writing (`tmp` + `rename`) merged JSON to `--write-in-place` or `--out <PATH>` (or `--force-write` for offline experiments).
- **Docs:** Documented `weight_tune.rs` and `tune_weights` CLI usage in [docs/architecture.md](../architecture.md) and added Wave 69J row to [docs/waves/README.md](README.md).

## 4. Verification / CRN Results

- `cargo check --workspace` — **PASS** (`0` warnings, `0` errors)
- `cargo check --target wasm32-unknown-unknown -p gk-produce -p gk-wasm` — **PASS** (`0` warnings, `0` errors)
- `GK_DATA=/media/gakumas/data cargo test -p gk-produce --lib weight_tune` — **PASS** (`5 passed; 0 failed`)
- Release smoke test (`tune_weights --help` + 2-iter / 2-seed `--mode race --out /tmp/tune_weights_smoke.json --force-write`) — verified cleanly against read-only `loadout_metamorphose.json` with all original JSON keys preserved.
- `python3 tools/check_policy_tags.py` and `git diff --check` — **PASS**.

## 5. Next Steps

- Run full offline CRN-gated tuning passes per saved `loadout_<idol>.json` (`--iters 30+ --train-seeds 12+ --val-seeds 32+`) and promote only loadouts that clear the held-out CRN gate.
