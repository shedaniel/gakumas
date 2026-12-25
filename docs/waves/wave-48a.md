# Wave 48A: Structural DRY Refactor — Exhaustive `Effect` & `PctKind` Matchers

## 1. Goal

Eliminate silent `_ => {}` wildcard arms on `gk_rules::Effect` and `crate::state::PctKind` across downstream evaluators in `crates/gk-exam/src/search.rs` and `crates/gk-exam/src/distill.rs`, while preserving 100% of existing numerical behavior so every future AST `Effect` or `PctKind` variant becomes a compile error until explicitly handled.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-48a.md` (committed on branch `t3/exhaustive-effect-matchers`).

## 3. Key Changes

- **[crates/gk-exam/src/search.rs](../../crates/gk-exam/src/search.rs):**
  - Unified `eval_triggers_val`, `eval_if_then_reward`, and `eval_delayed_val` around a single exhaustive `eval_effect_value(s, effect, ctx)` helper backed by `EffectEvalCtx` / `EffectEvalMode::{Trigger, Delayed, DelayedIf, DelayedIfTrigger}` and `eval_delayed_if_cond`.
  - Explicitly matched all 30 `Effect` variants (plus exhaustive `Resource` and `ValueSource` inner matches), documenting every currently unpriced variant as `0.0` with a brief comment and zero `_ =>` wildcards on `Effect`.
  - Replaced the wildcard `PctKind` match in `value_timed` with an exhaustive match over every `PctKind` and `PctKind::Gain(Resource)` variant, preserving exact baseline heuristic outputs.
- **[crates/gk-exam/src/distill.rs](../../crates/gk-exam/src/distill.rs):**
  - Deduplicated the 3× copy-pasted `PctKind` feature-accumulation blocks (`encode_dense`, `encode_dense_from_slot`, `collect_dense_deltas_from_slot`) into shared `pct_feature_slot` + `accumulate_pct_features` helpers with exhaustive `PctKind` and `PctKind::Gain(Resource)` matching and bit-exact `q_v2.npz` feature indices (`57..77`).
- **[crates/gk-exam/tests/endgame_bench.rs](../../crates/gk-exam/tests/endgame_bench.rs):**
  - Fixed pre-existing 3rd-argument mismatch in `nested2_evaluate(view, &cfg, None)` introduced between Waves 47B and 47D so `cargo test -p gk-exam` compiles cleanly.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam -p gk-produce`:
  - `gk-exam`: `120 passed; 0 failed; 4 ignored` (unit tests `29`, `impression_card_mod` `4`, `intra_turn` `5`, `logic_split_bench` `2`, `parity` `46`, `search_tests` `33`, `signature` `1`).
  - `gk-produce`: `221 passed; 0 failed; 8 ignored` (including `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection`, `wave10b_memo`, `wave10c_inner`, and `wave10d_schedule` bit-exact golden checks).
  - Total: `341 passed; 0 failed; 12 ignored`.
- Wildcard audit (`grep -n '_ =>' crates/gk-exam/src/search.rs crates/gk-exam/src/distill.rs`):
  - Zero `Effect` or `PctKind` wildcard arms remain in `eval_effect_value`, `eval_triggers_val`, `eval_delayed_val`, `value_timed`, or `distill.rs`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Run dedicated Sense `PlanWeights` / SPSA auto-tuning CRN wave on top of these exhaustive evaluators to price Sense trigger/delayed/`PctKind` variants cleanly without regressing Logic `白線`.
