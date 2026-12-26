# Wave 55A — Fix `training_receipt::verified` False Block on W9 `カスタマイズ実行確認` (Live Run #15)

## Goal

Diagnose and fix the `ProduceGuard` `blind_confirm` false block (`unverified training payment or wrong confirmation`) on W9 `特別指導` `カスタマイズ実行確認` in Live Run #15 (`20261226-103052-初-legend-花海佑芽_The_Rolling_Riceball_`, `ゆるふわおしゃべり+` → `元気分パラメータ+`, `40P`, `510 → 470`), and verify read-only resume from `status=="guard_blocked"`.

## Commit SHA

Pending commit on `t3/fix-training-receipt-wrapped-sign` (recorded in `docs/waves/README.md` after commit).

## Root Cause

Inspecting `/tmp/run15_ume_scene.json` (`seq=178355`) and `/tmp/run15_ume_end.jpg` through `training_debit.receipt_lines(view)` and `crates/gk-produce-ui/src/training_receipt.rs::verified(...)`:

1. **Primary live block (in-tile customization-count icon):** On `実行後`, the card tile (`ゆるふわおしゃべり+`, `[0.0778, 0.4031, 0.2, 0.1125]`) renders a green circular customization-count badge showing the post-customization total (`0 + 2 + 1 = 3`). Perception emitted `{"kind":"icon","box":[0.1185,0.4344,0.0778,0.0594],"text":"3","badge":true}`. `training_debit.receipt_lines(view)` already merged the wrapped `"元気分パラメータ"` + `"+"` option fragments and dropped the fee `"P"`, and `fold_blurred_hud_digits("S10")` already folded the blurred HUD balance to `510`, but `training_receipt::verified(...)` only accepted `kind == "icon"` elements with non-alphanumeric text, so `("icon", "3")` hit `_ => return false`.
2. **Raw Rust scene gap (dual `"P"` currency glyphs):** When `training_receipt::verified(...)` is called directly on raw 1x OCR scenes (without Python `receipt_lines`), only a single `currency: Option<&SceneItem>` slot existed for `"P"`. Because the top HUD already populated `currency`, the option-pill fee `"P"` (`text`, `[0.4074, 0.3198, 0.0352, 0.0187]`) fell into `effects` → `opt_frags`, turning the joined option text into `"元気分パラメータ+P"`.

## Key Changes

- **`crates/gk-produce-ui/src/training_receipt.rs`**:
  - Added bounded, fail-closed `tile_custom_count_icon: Option<&SceneItem>` matching at most one stateless `kind == "icon"` whose text strictly equals `quote.next.iter().sum::<usize>().to_string()` (e.g. `"3"` for `[0, 2, 1]`), strictly inside the card tile bounds (`ix >= tx`, `ix + iw <= tx + tw`, `iy >= ty`, `iy + ih <= ty + th`, `iw < 0.65 * tw`, `ih < 0.70 * th`). Wrong counts, duplicates, stateful icons, or icons outside the tile reject.
  - Partitioned `"P"` currency glyphs (`p_glyphs`, max 2) into at most one top-HUD `currency` strictly above `header` (unchanged HUD check) and at most one stateless `text` `fee_currency` in `(payment.cy..result.cy)` aligned immediately left of `fee` inside `[opt_x0, opt_x1]` (`0.0 <= gap <= 0.10`, `pw < 0.10`, `ph < 0.08`). Any stray or duplicate `"P"` rejects.
- **`crates/gk-produce-ui/tests/training_receipt.rs`**:
  - Added `run15_w9_yurufuwa_oshaberi_wrapped_sign_and_in_tile_custom_count_icon` covering both the exact raw Run #15 W9 scene and the post-`receipt_lines` scene, plus negative fail-closed tests (wrong sign `-`, wrong custom counts `0/1/2/4/30/-3/3P`, moved/oversized/duplicate/stateful icon, wrong cost/balance, missing `→`, stray fee `"P"`, unrelated modal header).
- **`server/tests/agent/test_training_debit.py`**:
  - Added `test_run15_w9_yurufuwa_wrapped_sign_and_custom_count_icon` verifying `training_debit.verify` + `ProduceGuard.check_training` allow and fail-closed rejection on tampered variants.
- **`server/gk/agent/campaign_state.py`**:
  - No changes needed: `campaign_state.restore` + `produce._restore_training_menu` already cleanly restore W9 from `status=="guard_blocked"` parked on `カスタマイズ実行確認`.

## Verification

- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce-ui`: **178 passed, 0 failed, 0 warnings** (`21` unit + `52` guard + `80` screen + `25` training_receipt).
- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: succeeded with `0 warnings`.
- Read-only Live Run #15 resume check (`_restore_training_menu` → `campaign_state.restore("20261226-103052-初-legend-花海佑芽_The_Rolling_Riceball_")` + `_scout_live_scene` + `ProduceGuard.check_training` on `/tmp/run15_ume_scene.json` + `/tmp/run15_ume_end.jpg`, zero game taps): cleanly restored W9 `ゆるふわおしゃべり+` → `元気分パラメータ+` (`40P`, `[0, 2, 1]`), planned `実行する`, and returned `decision == "allow"` (`in_consult_shop: True`).
- Targeted pytests (`GK_PY_SO=<worktree>/target/dev-release/libgk_py.so`): `test_training_guard.py`, `test_produce_guard.py`, and `test_training_debit.py` (including `test_run15_w9_yurufuwa_wrapped_sign_and_custom_count_icon` and `test_w9_hitokokyu` — `150` passed; 2 unrelated `actions.py` tests skipped/errored under bare system python3 without `websockets`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Merge `t3/fix-training-receipt-wrapped-sign`, rebuild `gk-py` in the live runtime checkout, and resume Live Run #15 through the guarded controller.
