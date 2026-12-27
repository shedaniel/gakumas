# Wave 58Q — Fix `特別指導` Merged Top-Left Blurred `"P"` Button Guard Block (Run #18 W9)

## 1. Goal

Diagnose and fix Live Run #18 (`20261227-062230-初-legend-葛城リーリヤ_白線_`) W9 `特別指導` `カスタマイズ実行確認` modal for `ファンシーチャーム+` (`好印象+`, `40P`, `290 → 250`, `[1, 0, 0]` → `[1, 0, 1]`) passing `training_debit.verify()` (`confirm verified training at 40P ファンシーチャーム+ 好印象+ 1,0,1`) and then being blocked by `ProduceGuard` with `GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation`. Pure-Python fix in `server/gk/agent/training_debit.py` (zero Rust changes, zero hardcoded card/idol names or pixel coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-training-receipt-guard`).

## 3. Root Cause & Key Changes

- **Root cause:** Inspecting Run #18's `guard_audit` (`screen_summary: "P | カスタマイズ実行確認 | 好印象+ | 40 | 290"`, `in_consult_shop: False`, `category: "blind_confirm"`) alongside `/tmp/run18_hakusen_w9b_scene.json` and `/tmp/run18_hakusen_w9b_end.jpg` pinpointed the exact failing predicate in Rust `guard_check_training` (`crates/gk-produce-ui/src/training_receipt.rs::verified`, lines 578–599):
  - Under Unity's modal backdrop blur, the white top-left `特別指導` card, the white `-40` debit pill, and the yellow `P` coin merge into a single bright secondary button blob (`box=[0.0556, 0.025, 0.3963, 0.099]`, `cy=0.0745`) strictly above `カスタマイズ実行確認` (`y=0.1417`) and immediately left of the top-center HUD balance `"290"` (`box=[0.5056, 0.0844, 0.1019, 0.0312]`, `cy=0.1000`).
  - On the saved post-pause scene (`/tmp/run18_hakusen_w9b_scene.json`, `ts=1798352582.48`), OCR read that blob as `"*40 P"`, which Rust matched as `projection = Some(item)` (`blurred_debit_p`) and allowed.
  - On the live blocked frame (`ts=1798352574.66`), OCR dropped the blurred `-40`/`*40` digits inside that blob and emitted only `"P"`.
  - `training_debit.verify()` passed because `projections` was empty (`valid_projection = True`) and `_above_header_balance_cands` skips `"P"`.
  - `training_debit.receipt_lines()` kept the `"P"` secondary button because `_is_above_header_bg_chrome` explicitly excludes `t.upper() == "P"`.
  - Rust `verified()` then classified the tall merged `"P"` button as `currency = Some(p)` with `hud_opt = Some("290")` and `projection = None`, and rejected it because:
    - `aligned(hud, p)` was `|0.1000 - 0.0745| = 0.0255 < 0.0312 / 2 = 0.0156` → **`false`** (the merged `特別指導` card pulled `p.cy` upward), and
    - the fallback branch requires `projection.is_some_and(...)` and `w < hud.w` → **`false`** (`projection` is `None`, `0.3963 >= 0.1019`).
    - (And if `hud_opt` were also dropped by 1x OCR, the `else` branch requires `0.28 <= p.cx <= 0.72 && w < 0.10 && h < 0.08`, which also fails for the merged blob.)
- **`server/gk/agent/training_debit.py`:**
  - In `receipt_lines(view)` inside `if header_el is not None:`: when there is **exactly one** above-header `"P"` (`e.box[1] + e.box[3] < header_el.box[1]`) and **no** above-header signed/blurred debit projection (`-N`/`−N`/`*N`/`*NP`), and that sole `"P"` is a `button` with `state == "secondary"`, drop it **only** when either:
    1. a single top-center text HUD balance (`0.28 <= hud.cx <= 0.72`) is present and `p_el` sits immediately left of it (`px + pw < hud.x0`, `0 <= hud.x0 - (px + pw) <= 0.15`), vertically overlaps `hud.cy`, is taller than `hud`, and is vertically misaligned with `hud` (`|hud.cy - p.cy| >= hud.h / 2`), OR
    2. no above-header HUD balance candidate is present and `p_el` is a tall/wide merged top-left blob strictly left of `prompt_el.cx` (`px + pw < prompt_el.cx`, `pw >= 0.10`, `ph >= 0.08`).
  - Because Rust `verified()` accepts `currency == None` while still strictly verifying all unblurred foreground modal fields (`header`, `prompt`, `option`, `fee == cost`, `実行後`, `tile`, `title`, effect lines, flags, `from == balance`, `to == balance - cost`, `キャンセル`, `実行する`), all fail-closed invariants remain intact. Right-side, duplicate, primary, text-kind, detached, non-overlapping, and non-`"P"` buttons are never dropped.
- **`server/tests/agent/test_training_debit.py`:**
  - Added `test_run18_w9_merged_top_left_p_button_allows_and_fails_closed` covering positive cases (`el0="P"` with HUD, `el0="*40 P"` with HUD, `el0="P"` without HUD) and 13 fail-closed negative cases (duplicate `"P"`, right-side `"P"`, primary `"P"`, misaligned text `"P"`, detached `"P"`, non-overlapping-Y `"P"`, wrong debit `"*80 P"`, wrong card/option/fee/balance/effect-digit/card-type).

## 4. Verification Results

- **Read-only Run #18 W9 replay** (`/tmp/run18_hakusen_w9b_scene.json` + `/tmp/run18_hakusen_w9b_end.jpg`, zero game taps):
  - **Before fix (`el0="P"`):** `training_debit.verify()` returned `実行する`, while `guard_check_training` reproduced the exact live block (`decision="block"`, `category="blind_confirm"`, `block_reason="unverified training payment or wrong confirmation"`, `screen_summary="P | カスタマイズ実行確認 | 好印象+ | 40 | 290"`).
  - **After fix (both post-`campaign_state.restore("20261227-062230-初-legend-葛城リーリヤ_白線_")` + `_restore_training_menu` + `authorize_async` + `_scout_live_scene` + `ProduceGuard.check_training` AND live-in-session):** all 3 variants (`*40 P`, live-blocked `el0="P"`, and `el0="P"` with HUD dropped) pass with `decision == "allow"` on `実行する` (`confirm verified training at 40P ファンシーチャーム+ 好印象+ 1,0,1`).
- **Tests & checks:**
  - `cd server && GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_training_debit.py tests/agent/test_training_guard.py -q`: **108 passed**.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate branch `t3/fix-training-receipt-guard` into `main`, restart `gk-gateway` (pure Python; no Rust rebuild needed), and resume Live Run #18 from W9 `特別指導` `カスタマイズ実行確認`.
