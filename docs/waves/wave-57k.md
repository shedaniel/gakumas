# Wave 57K: Fix W17 `特別指導` Mid-Clause Card-Type Badge OCR & `prior_history` Eval Reuse (`軌道修正+`, Run #16)

## Goal

Fix the Live Run #16 W17 `特別指導` customization preview safe pause at step 13 (`{"kind": "wait_training_grid", "reason": "training original level changed"}`) on `軌道修正+` (`集中+3 → 集中+4`, `40P`, `450P`) using a pure-Python fix with zero hardcoded card/idol names or pixel coordinates while preserving all fail-closed training preview invariants.

## Commit SHA

`pending`

## Root Cause

1. **Mid-clause circular card-type badge merged into effect text (`_verified_current` / `_preview_matches` / `strip_inline_stat_icons`)**:
   On `/tmp/run16_agitato_w17_scene.json`, PP-OCR merged the black circular `(T)` trouble-card badge mid-clause inside the third effect line of both previews (`軌道修正+` current and preview), emitting `"除外以外にあるＴトラブルカードが"` (NFKC-normalized to `"除外以外にあるTトラブルカードが"`). `training.strip_inline_stat_icons()` only stripped leading icons at the start of a string or immediately after `、`, leaving the mid-clause `T` intact; `supply.effect_matches()` strictly rejects extra uppercase ASCII letters, so `_verified_current()` (and `_changed_preview()`) returned `False` (`training original level changed`).
2. **Post-restore `prior_history` omission in `_reuse_grid_history_eval()`**:
   After `campaign_state.restore()`, prior-segment events move from `st.history` to `st.prior_history`. Unlike every other history lookup in `training.py`, `_reuse_grid_history_eval()` only scanned `st.history`, missing the verified W17 grid evaluation (`集中+ Lv1`, `40P`, `+551.81`) and forcing a fresh 3-option terminal re-rank on resume.

## Key Changes

- **`server/gk/agent/training.py`**:
  - Added pure-Python `_strip_mid_clause_card_type_badges()` and wired it into `strip_inline_stat_icons()` (shared by both `training._preview_matches()` and `training_debit.receipt_lines()`). Strips a single mid-clause uppercase badge letter (`A` before `アクティブ`, `M` before `メンタル`, `T` before `トラブル`, folded via `ocr_norm.fold_jp_ocr`) ONLY when immediately preceded by a Japanese character other than `非`, leaving doubled badges (`TT`/`MM`/`AA`), mismatched letters (`Aトラブル`), digits, signs, currency (`P`), and `非` prefixes untouched (`0/543` false positives across `card_db` + `master_customs`, `0/11,474` across `master/*.json`).
  - Updated `_reuse_grid_history_eval()` to scan `(*getattr(st, "prior_history", ()), *getattr(st, "history", ()))` so post-restore resumes losslessly reuse the verified same-week/same-budget/same-deck grid evaluation.
- **`server/tests/agent/test_training.py`**:
  - Added self-contained positive + fail-closed negative regression test `test_w17_run16_preview_mid_clause_card_type_badge_and_prior_history_reuse` covering unit badge stripping, live-in-session + post-restore (`prior_history`) replays, `ProduceGuard.check_tap == "allow"`, and 9 fail-closed negative mutations (wrong card, wrong original level, wrong condition digits, mismatched/doubled mid-clause badge, wrong preview effect, wrong debit).
- **Rust modified**: No (`crates/` untouched).

## Verification

- **Read-only Run #16 W17 replay** (`/tmp/run16_agitato_w17_scene.json` + `/tmp/run16_agitato_w17_end.jpg`, `20261226-222536-初-legend-葛城リーリヤ_Agitato_`):
  - Post-`campaign_state.restore` + `_scout_live_scene`: plans `実行する` (`tap_customize_confirm`, `"review 軌道修正+ 集中+ for 40P"`, `40P`, `+551.81`) and passes `ProduceGuard.check_tap == "allow"`.
  - Live-in-session + `_scout_live_scene`: plans `実行する` (`tap_customize_confirm`, `"review 軌道修正+ 集中+ for 40P"`, `40P`, `+551.81`) and passes `ProduceGuard.check_tap == "allow"`.
- **Masterdata false-positive audit**: `0/543` `card_db` + `master_customs` lines changed; `0/11,474` `master/*.json` strings changed.
- **Targeted & full training pytests**: `tests/agent/test_training.py` + `tests/agent/test_training_debit.py` (`113` existing + `test_w17_run16_preview_mid_clause_card_type_badge_and_prior_history_reuse` = `114 passed`).
- **Policy tags & diff check**: `python3 tools/check_policy_tags.py` (`81 policy IDs match`) and `git diff --check` clean.

## Next Steps

Resume Live Run #16 W17 through the guarded controller so `軌道修正+` → `集中+` (`40P`) executes and proceeds to W18 Final.
