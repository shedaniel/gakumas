# Wave 45C: Fix `real_money` Leading-Zero Yen OCR False Positive

## 1. Goal

Fix the `real_money` OCR gibberish false positive (`matched='￥080个0880080:00818'`) observed on Run #13 `1.アイドル選択` (bottom idol-thumbnail strip) in `crates/gk-produce-ui/src/guard.rs` while keeping all real JPY/USD price labels (`￥160`, `¥1,000`, `￥10,000`, `¥480`, `160円`, `$0.99`, etc.) strictly blocked.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-45c.md` (committed on branch `t3/fix-yen-ocr-false-positive`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - On Run #13 `1.アイドル選択`, RapidOCR read the bottom idol-thumbnail badge strip as `'￥080个0880080:00818'`.
  - Because the string contained `'个'`, `is_step1_idol_badge_yen_misread` returned `false`, and `matches_price_re` matched `￥080` as a positive JPY price (`value = 80.0`), even though real JPY prices never start with `0`.
- **[crates/gk-produce-ui/src/guard.rs](../../crates/gk-produce-ui/src/guard.rs):**
  - Tightened Branch 1 (`¥`/`￥` prefix) of `matches_price_re` to require a non-zero leading digit (`'1'..='9'`) after `¥`/`￥` and optional whitespace, rejecting leading-zero OCR gibberish (`￥080...`, `¥080`, `￥00160`) while leaving `$` (`$0.99`), `円` (`0円`, `160円`), and `JPY`/`USD` branches untouched.
- **[crates/gk-produce-ui/tests/guard_tests.rs](../../crates/gk-produce-ui/tests/guard_tests.rs):**
  - Added `yen_leading_zero_ocr_gibberish_ignored_while_real_prices_stay_blocked` verifying that `'￥080个0880080:00818'` on `1.アイドル選択` (and generic leading-zero yen / `0円` cases) is not flagged as `real_money`, while `'￥160'`, `'¥1,000'`, `'￥10,000'`, `'¥480'`, `'¥ 1,200'`, `'￥10000'`, `'160円'`, and `'$0.99'` remain strictly blocked as `real_money`.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce-ui`:
  - `src/lib.rs`: `18 passed; 0 failed`
  - `tests/guard_tests.rs`: `52 passed; 0 failed` (including `yen_leading_zero_ocr_gibberish_ignored_while_real_prices_stay_blocked`)
  - `tests/screen_tests.rs`: `78 passed; 0 failed`
  - `tests/training_receipt.rs`: `24 passed; 0 failed`
  - Total: `172 passed; 0 failed`
- `python3 tools/check_policy_tags.py`: `79 policy IDs match the decision policy`
- `git diff --check`: clean

## 5. Next Steps

- Orchestrator integrates `t3/fix-yen-ocr-false-positive` and rebuilds `gk-py` so the live controller picks up the tightened yen price matcher.
