# Wave 55E: Fix W17 `カスタマイズ実行確認` Secondary Option Pill & Mid-Clause Inline Icon (`Run #15`)

## Goal

Diagnose and fix Live Run #15 (`20261226-133518-初-legend-花海佑芽_The_Rolling_Riceball_`) W17 `カスタマイズ実行確認` modal pausing on steps 2–5 with `{"kind": "wait_training_grid", "reason": "fresh training receipt required"}` even though step 1 tapped `実行する` for `ワクワクが止まらない+` → `開始時手札に入る` (`70P`, `710 → 640`), and verify both live-step and post-`restore()` resume cleanly authorize and pass `ProduceGuard.check_training`.

## Commit SHA

`pending` (branch `t3/fix-w17-training-debit-receipt`)

## Root Cause

On `/tmp/run15_ume_w17_scene.json`, `training_debit.continue_review()` called `authorize()` → `verify()`, which returned `None` (raising `ValueError("unverified training debit or effect")` and leaving `training_authorization = None`, so `plan()` emitted `"fresh training receipt required"`). Two exact predicates failed:

1. **Secondary-styled merged option-cost pill rejected in `receipt_lines()` and `verify()`:** Perception emitted the pink/purple option+cost pill as `{"kind": "button", "state": "secondary", "text": "開始時手札に入る P 70"}` (`fill=[234, 189, 253]`). `training_debit.receipt_lines()`'s merged-pill splitter only matched `e.state == "primary"`, leaving the pill unsplit (`_only(cleaned, "開始時手札に入る")` returned `None` and no `"70"` fee element existed); `training_debit.verify()` likewise required `effect.state == "primary"` for `kind == "button"` option pills (whereas Rust `training_receipt::verified` already accepts any `kind == "button"` matching `option_matches(&text)`).
2. **Mid-clause inline card-type icon `(M)` not stripped inside a single fragment:** PP-OCR merged `以降、` + `(M)` + `メンタルスキルカード使` into one text box (`"以降、Mメンタルスキルカード使"`). `training.strip_leading_stat_icon()` only checked index `0` of a fragment, so neither `receipt_lines()` nor `training._preview_matches()` stripped the single-char `M` after `、` before `supply.effect_matches()`'s strict uppercase-ASCII check rejected `"以降、Mメンタルスキルカード使用時、やる気+1"` against `"以降、メンタルスキルカード使用時、やる気+1"`.

## Key Changes

- **`server/gk/agent/training.py`:**
  - Added `strip_inline_stat_icons(text)` applying `strip_leading_stat_icon` at the start of `text` and after each `、` clause boundary (preserving digits, signs, currency `P`, double icons, and all `_PROTECTED_STAT_PREFIXES` such as `非メンタル`, `非全力`, `非温存`, `絶好調`).
  - Wired `strip_inline_stat_icons` into `training._preview_matches` (`observed_clean` and `_line_matches_text`).
- **`server/gk/agent/training_debit.py`:**
  - Extended `receipt_lines()`'s merged option+cost pill splitter (strictly unique button in `(prompt_el, after_el)`, exact catalog option match + positive integer cost) to accept `e.state in ("primary", "secondary")`.
  - Extended `verify()` to accept `effect.kind == "button" and effect.state in ("primary", "secondary")` while keeping `execute` strictly `state == "primary"` and `cancel` strictly `state == "secondary"`.
  - Updated `receipt_lines()` single-fragment and wrapped-fragment icon cleaning to use `training.strip_inline_stat_icons`.
- **`crates/`:** No Rust changes required (`training_receipt::verified` already accepts `receipt_lines()`'s cleaned output).
- **`server/tests/agent/test_training_debit.py`:**
  - Added `test_run15_w17_wakuwaku_secondary_pill_and_mid_clause_icon_live_and_resume` covering `strip_inline_stat_icons`, live-step `continue_review` → `plan` → `ProduceGuard.check_training`, post-`restore()` (`_restore_training_menu` / `campaign_state.restore`) → `authorize_async` → `_scout_live_scene` → `ProduceGuard.check_training`, stale-authorization rejection (`"fresh training receipt required"`), and 11 fail-closed negative mutations (`wrong_cost`, `wrong_option`, `zero_cost`, `extra_digits`, `dim_pill`, `wrong_balance`, `wrong_debit_projection`, `wrong_effect_digit`, `double_inline_icon`, `p_inline_icon`, `wrong_card_type_effect`).

## Verification

- **Read-only Run #15 W17 resume verification** (`_restore_training_menu` / `campaign_state.restore("20261226-133518-初-legend-花海佑芽_The_Rolling_Riceball_")` + `training_debit.authorize_async` + `produce._scout_live_scene` + `ProduceGuard.check_training` on `/tmp/run15_ume_w17_scene.json` + `/tmp/run15_ume_w17_end.jpg`, zero game taps):
  - Authorized `(1798292165.5519416, (0.6972, 0.90625))`.
  - `_scout_live_scene` returned `kind="confirm_customize"`, `target="ワクワクが止まらない+"`, `option="開始時手札に入る"`, `cost=70`, `planned_tap={"label": "実行する", "point": [0.6972, 0.90625], "reason": "confirm verified training at 70P ワクワクが止まらない+ 開始時手札に入る 1,0,0"}`.
  - `ProduceGuard.check_training` returned `decision == "allow"`.
- Targeted pytests (`test_training_debit.py`, `test_training_guard.py`, `test_training.py`): **`139 passed`** (`137 passed` + `2 passed` with `websockets`/`python-xlib`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate branch `t3/fix-w17-training-debit-receipt`, restart `gk-gateway` (pure Python change; no Rust rebuild required), and resume Live Run #15 from W17 `カスタマイズ実行確認`.
