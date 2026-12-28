# Wave 62B-2 — LCB Gating (`delta - 0.5 * se > 0`) for Live `特別指導`

## Goal

Prevent low-SNR noise burns in live `特別指導` (such as Run #21 W9 step 62 `演出計画+ 元気追加` (`70 P`) flipping from `-1,698 ± 1,003 SE` to `+285.6 ± 739.9 SE`, `0.39σ`, only to be swapped away in W15 `change_pick`) by adding the same LCB gating (`delta - 0.5 * se > 0`) as Wave 60A's inner simulator (`SHOP_TRAINING_LCB_Z = 0.5` in `crates/gk-produce/src/sim.rs`).

## Commit SHA

- Branch: `t3/wave-62b2-training-lcb` (local commit; not pushed)
- Rust modified: **No**

## Key Changes

- **`server/gk/agent/training.py`**:
  - Added `TRAINING_LCB_Z = 0.5` (`POLICY[DESKTOP-05]`) and shared helper `training_lcb_score(delta, se=None)` returning `delta - TRAINING_LCB_Z * se` when `se` is finite and `> 0`, and falling back to `delta` when `se` is unavailable/zero/non-finite (matching `SimState::shop_training_lcb_score` in `crates/gk-produce/src/sim.rs`).
  - Updated `_reuse_grid_history_eval()` to rank by `(training_lcb_score(delta, se), -cost)` and gate purchases on `training_lcb_score(top_delta, top.get("se")) > 0`, while still returning raw `top_delta` for `delta_vs_base` reporting.
- **`server/gk/agent/produce.py`**:
  - Updated `_rank_training()` (both `terminal_version > 0` and legacy `rank_customs` branches) to rank and gate candidates via `training.training_lcb_score(r.delta_vs_base, r.se) > 0` (respecting `eliminated` flags in terminal reports when present).
  - Updated `_plan_tokubetsu_shido()` (both batched terminal and non-batched grid branches, across customize and upgrade actions) to rank and gate via `training.training_lcb_score()`, sorting final `actions` by LCB score then cost while keeping the `recommendation["best"]` / `options` payload schema unchanged.
- **`docs/decision-policy.md`**:
  - Updated `POLICY[DESKTOP-05]` to document `TRAINING_LCB_Z = 0.5` and `training_lcb_score` parity with `SHOP_TRAINING_LCB_Z = 0.5` (`POLICY[SHOP-05]`).
- **`server/tests/agent/test_training.py`**:
  - Added 13 unit tests covering `training_lcb_score` (clear positive gain `+2023.4 ± 538.1 SE`, Run #21 W9 noise `+285.6 ± 739.9 SE`, boundary `LCB == 0`, negative gain, zero/missing/non-finite/negative `se`), `_reuse_grid_history_eval`, `_rank_training` (terminal + legacy + LCB-over-noisy-mean ranking), and `_plan_tokubetsu_shido` batch terminal grid gating.

## Verification

- `tests/agent/test_training.py`: `58 passed` (including 13 new LCB unit tests and updated Run #3 seq=315 `+36.56 ± 192.49 SE` cache-invalidation test)
- Full training regression suite (`tests/agent/test_training*.py` + `tests/agent/test_wave10e_visit_batch.py`): all `tests/agent/test_training*.py` passed (`274 passed` total across the batch; 1 pre-existing unrelated `test_wave10e_visit_batch.py::test_terminal_scout_shop_visit_cache_and_changed_balance_guard` mock missing `rust_strip_icon_glyphs`)
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Integrate with Wave 62A-1 / 62B-1 and observe live W9/W17 `特別指導` spend discipline on the next Produce run.
