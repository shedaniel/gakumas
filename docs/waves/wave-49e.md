# Wave 49E: DRY Cleanup 2A — Deduplicate Rust `round4`, `normalize_plan`, and Shared Test Helpers (`tests/common/mod.rs`)

## 1. Goal

Consolidate duplicated pure utility functions (`round2`/`round3`/`round4`, `normalize_plan`/`normalize_battle_plan`) and copy-pasted integration-test fixtures across `crates/` (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`) into single sources of truth with 100% backward-compatible public APIs and zero behavioral change.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-49e.md` (committed on branch `t3/deduplicate-rust-helpers`).

## 3. Key Changes

- **`crates/gk-rules/src/util.rs` & `crates/gk-rules/src/lib.rs`** (`+100` LOC incl. unit tests):
  - Added single-source-of-truth `round2`, `round3`, `round4` (IEEE 754 round-half-to-even, matching Python `round(v, n)`), `normalize_plan` (`"センス" | "ロジック" | "アノマリー" | "フリー"`), and `normalize_battle_plan` (concrete battle plans only, excluding `"フリー"`), re-exported at the `gk_rules` crate root.
  - Replaced duplicated `round2`/`round3`/`round4` and plan-normalizer implementations in:
    - `crates/gk-produce/src/pick.rs` (`round2`, `round4`)
    - `crates/gk-produce/src/master.rs` (`round4`)
    - `crates/gk-produce/src/resolve.rs` (`round4`, `norm_plan`)
    - `crates/gk-produce/src/memory_eval.rs` (`normalize_plan` → `gk_rules::normalize_battle_plan`)
    - `crates/gk-produce-ui/src/screen.rs` (`round2`, `round3`, `round4`)
- **`crates/gk-exam/tests/common/mod.rs`** (`+497` LOC; `-967 / +57` across 6 test binaries = **`-413` net LOC**):
  - Consolidated `rules_dir`, `load_deck`, `load_item_effects`, `load_drink_list`, `standard_12_turn_types`, `mults_for_turns`, `build_hakusen_imp_state`, `build_agitato_sense_state`, `run_searched_battle`, `summarize`, `mk_card_full`, `score_eff`, `score_eff_focus`, and `gain_eff` across `endgame_bench.rs`, `logic_split_bench.rs`, `impression_card_mod.rs`, `intra_turn.rs`, `parity.rs`, and `search_tests.rs`.
- **`crates/gk-produce/tests/common/mod.rs`** (`+349` LOC; `-780 / +43` across 13 test binaries = **`-388` net LOC**):
  - Consolidated `repo_root`, `rules_dir`, `data_dir`, `find_master_dir`, `find_master_dir_with_supports`, `find_real_master_json`, `find_q_v2_npz`, `load_env`, `load_env_with_supports`, `load_model`, `first_idol_for_plan`, `assert_report_sig`, `assert_reports_bit_exact`, `w8_request`, `w13_shop_request`, `w17_visit_request`, and `w17_greedy_request` across `formation.rs`, `future_deck.rs`, `loadout_tests.rs`, `logic_fixes.rs`, `logic_specialty_tests.rs`, `produce_tests.rs`, `rating_and_sim_tests.rs`, `resolve_tests.rs`, `wave10b_memo.rs`, `wave10c_inner.rs`, `wave10d_schedule.rs`, `wave19c_event_change_terminal.rs`, and `wave9a_sim.rs`.
- **Untouched parallel-wave files:** `crates/gk-exam/src/search.rs` and `crates/gk-py/src/produce.rs` were not modified.
- **Net code change across `crates/`:** **`-741` LOC** (`+1,052 / -1,793`).

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release --workspace`: **526 passed, 0 failed, 12 ignored** (`0 warnings`, `0 errors`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Continue DRY Cleanup 2B+ (e.g., remaining `gk-exam/src/search.rs` plan lookup once parallel waves land).
