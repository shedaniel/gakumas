# Wave 65D — Fix W9 `特別指導` `カスタマイズ実行確認` settle retry & short-option `fee_currency` `P` guard (Run #25)

## 1. Goal

Fix the Live Run #25 (`20261229-003957-初-legend-葛城リーリヤ_Agitato_`) W9 `特別指導` Step 395–398 pause (`stopped safely: screen=consult had no planned tap 4 times`, `wait_training_grid`, `reason="fresh training receipt required"`) on the open `カスタマイズ実行確認` modal for `静かな意志+` `好調+` (`40P`, `310 -> 270`, second customization `[1,0,0] -> [1,1,0]`) while keeping all price/balance/debit/ambiguity fail-closed guards intact.

## 2. Commit SHA

`pending` (branch `t3/wave-65d-training-receipt-kouchou`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Transient first-frame modal pop-in permanently burned `tokubetsu_pending_confirm` (`server/gk/agent/training_debit.py`):**
   - On Step 394 (`1798506408.766`), `tap_customize_confirm` tapped `実行する` (`review 静かな意志+ 好調+ for 40P`) and set `state.tokubetsu_pending_confirm = ("tap_customize_confirm", action_ts, 310)`.
   - On Step 395 (`1798506412.573`, 3.8s later), `continue_review()` popped `state.tokubetsu_pending_confirm = None` on entry. `_incomplete_debit()` only checked `{PROMPT, "実行後"}`, balance row, and blurred HUD balance (not `"実行する"`), and when `first` failed `verify()` or button-stability during Unity modal pop-in animation (fade-in `tile_evidence`, dropped transient OCR token, or shifted confirm coordinates) while `later` was already settled and valid, `authorize_async()` raised `ValueError("unverified training debit or effect")` and `continue_review()` caught it and returned `first` without retrying or restoring `proof`.
   - Steps 396–398 then saw `tokubetsu_pending_confirm == None` and `training_authorization == None`, immediately emitting `fresh training receipt required` 4 times in 1.1s even though the settled modal (`/tmp/run25_agitato_paused_scene.json` + `.jpg`) is valid.
2. **Rust `training_receipt::verified()` rejected the in-pill `P` coin for short option labels (`crates/gk-produce-ui/src/training_receipt.rs`):**
   - `fee_currency` checked `(opt_x0..=opt_x1).contains(&p.centre()[0])`. For short option labels like `好調+` (`opt_x0 = 0.4444`, `opt_x1 = 0.5537`), the centered fixed-width option pill places the `P` coin (`box=[0.413, 0.3219, 0.0259, 0.0156]`, `cx = 0.426`) slightly left of `opt_x0`, causing raw Rust `guard_check_training` to reject the raw modal (`unverified training payment or wrong confirmation`).

### Changes
- **`server/gk/agent/training_debit.py`**:
  - Added `"実行する"` to `_incomplete_debit()`'s required static modal labels so a partially rendered modal before the confirm button appears preserves `proof`.
  - In `continue_review()`, when `authorize_async(first, later)` raises `ValueError` due to a transient/animating `first` capture while `verify(later, state, step, later_frame)` succeeds, perform one bounded settle retry using `(later, third)` within the original `proof[1] + 30` window (still requiring two fresh independent verified captures with stable `実行する` coordinates; failing closed and consuming `proof` if `later` or `third` fails `verify()`).
- **`crates/gk-produce-ui/src/training_receipt.rs`**:
  - Relaxed `fee_currency`'s horizontal bound from `(opt_x0..=opt_x1)` to `(opt_x0 - 0.10..=opt_x1)` while preserving all existing checks (`aligned(fee, p)`, `p.centre()[0] < fee.centre()[0]`, `(0.0..=0.10).contains(&gap)`, `pw < 0.10`, `ph < 0.08`, and duplicate-`P` rejection). **Rust modified — rebuild `libgk_py.so`.**
- **Tests**:
  - Added `short_option_fee_currency_p_glyph_and_fail_closed` in `crates/gk-produce-ui/src/training_receipt.rs`.
  - Added `test_w9_shizukana_ishi_kouchou_modal_and_continue_review_settle_retry` in `server/tests/agent/test_training_debit.py`.

## 4. Verification Results

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **192 passed, 0 failed** (`25` unit + `57` guard + `85` screen + `25` training_receipt).
- `cargo build -p gk-py`: succeeded (`target/debug/libgk_py.so`).
- Isolated `tmp_path` replay of `produce_play(resume_campaign="20261229-003957-初-legend-葛城リーリヤ_Agitato_", dry_run=0)` against `/tmp/run25_agitato_paused_scene.json` + `/tmp/run25_agitato_paused.jpg` with debug `libgk_py.so`: cleanly verified modal, `ProduceGuard.check_training` returned `decision="allow"`, and tapped `実行する` at `(0.6972, 0.90625)` (`confirm verified training at 40P 静かな意志+ 好調+ 1,1,0`).
- Targeted pytest (`server/tests/agent/test_training.py` + `server/tests/agent/test_training_debit.py`): **140 passed, 0 failed** (139 existing + new Run #25 positive/negative test).
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## 5. Next Steps

- Rebuild release `libgk_py.so` (`cargo build --release -p gk-py`) before resuming Live Run #25 via the guarded controller.
