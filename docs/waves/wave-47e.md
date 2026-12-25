# Wave 47E: Fix `class_card_receipt` `acquired_card = None` on Empty `tile.text`

## 1. Goal

Fix the Run #13 W2 `授業` card receipt stop where `inspect_produce_screen` left `acquired_card = None` on a `class_card_receipt` popup when the single card tile had `tile.text == ""` (because the OCR label sat `0.0011` below the tile bottom) even though both centered titles below the tile (`upper` `text` and `lower` `secondary` `button`) agreed on the exact same catalog card name (`思い出し笑い+`).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-47e.md` (committed on branch `t3/fix-class-card-receipt`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - In `crates/gk-produce-ui/src/screen.rs` (`class_card_receipt` handling), setting `info.acquired_card = Some(name)` unconditionally required `!tile.text.is_empty() && base_card_name(&name) == clean_text(&tile.text)`.
  - On Run #13 W2 (`/tmp/run13_ume_resumed_scene.json`), the OCR label `"思い出し笑い+"` fell just outside the detected card tile box, leaving `tile.text == ""` while both centered titles below the tile resolved to `"思い出し笑い+"`. Because `acquired_card` remained `None`, `produce.py` (`_class_card_receipt_match`) stopped safely with `no planned tap 4 times`.
- **[crates/gk-produce-ui/src/screen.rs](../../crates/gk-produce-ui/src/screen.rs):**
  - Updated the `class_card_receipt` tile check to `let tile_matches = tile.text.is_empty() || base_card_name(&name) == clean_text(&tile.text);`.
  - Non-empty `tile.text` retains the exact fail-closed mismatch check; empty `tile.text` sets `acquired_card = Some(name)` only when both `upper` and `lower` centered catalog-matched titles below the single card tile exist, `clean_text(&upper.text) == name`, and `upper.centre()[1] < lower.centre()[1]`.
- **[crates/gk-produce-ui/tests/screen_tests.rs](../../crates/gk-produce-ui/tests/screen_tests.rs):**
  - Added `class_card_receipt_accepts_empty_tile_text_when_centered_titles_agree` covering:
    - Positive replay of `/tmp/run13_ume_resumed_scene.json` (`tile.text == ""` with matching `upper` + `lower` `"思い出し笑い+"`) → `ScreenKind::PopupReward`, `cues` contains `"class_card_receipt"`, `acquired_card == Some("思い出し笑い+")`.
    - Negative fail-closed guard when `tile.text` is non-empty and mismatches `upper`/`lower` → `acquired_card == None`.
    - Negative fail-closed guards when `tile.text == ""` and `upper != lower` or one centered title is missing → `acquired_card == None`.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce-ui`:
  - `src/lib.rs`: `18 passed; 0 failed`
  - `tests/guard_tests.rs`: `52 passed; 0 failed`
  - `tests/screen_tests.rs`: `80 passed; 0 failed` (including `class_card_receipt_accepts_empty_tile_text_when_centered_titles_agree`)
  - `tests/training_receipt.rs`: `24 passed; 0 failed`
  - Total: `174 passed; 0 failed`
- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: built cleanly (`target/dev-release/libgk_py.so`).
- Read-only live-scene replay (`/tmp/run13_ume_resumed_scene.json` + Run #13 state `20261225-125428-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene` with `GK_PY_SO=target/dev-release/libgk_py.so`):
  - `inspect_produce_screen`: `popup_reward`, `cues=('class_card_receipt',)`, `acquired_card='思い出し笑い+'`
  - `screen`: `popup_reward`
  - `recommendation`: `{'action': 'dismiss_popup', 'receipt_only': True, 'acquired_card': '思い出し笑い+'}`
  - `planned_tap`: `{'label': '思い出し笑い+', 'point': [0.50005, 0.6818], 'reason': 'advance confirmed class card receipt'}`
  - `ProduceGuard.check_tap`: `decision='allow'`, `category=None`, `block_reason=None`
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/fix-class-card-receipt`, rebuilds `gk-py` on the live checkout, and resumes Run #13 through the guarded controller.
