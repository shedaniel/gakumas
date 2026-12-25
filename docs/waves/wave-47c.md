# Wave 47C: Fix P-Item Reveal Misclassification on `スキルカードチェンジ時` Trigger Clause

## 1. Goal

Fix the Run #13 W1 stop where a P-item acquisition reveal overlay whose effect description begins with `スキルカードチェンジ時、ビジュアルが400以上の場合、...` was misclassified as `card_pick` in `crates/gk-produce-ui/src/screen.rs` (producing `recommendation=null` / `planned_tap=null` 4 consecutive times), while preserving real `スキルカードチェンジ` / `card_pick` / `change_pick` / `consult` screen classification.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-47c.md` (committed on branch `t3/fix-pitem-popup-classification`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - `contains_acquire_header` in `crates/gk-produce-ui/src/screen.rs` only rejected passive trigger-clause occurrences immediately followed by `'時'` when `needle.ends_with("獲得")` (e.g. `Pアイテム獲得時`).
  - As a result, a P-item reveal overlay containing `"スキルカードチェンジ時、ビジュアルが400以上"` matched `"スキルカードチェンジ"` in both `has_consult_or_picker_chrome` (suppressing `has_pitem_reveal_context` / `pitem_popup`) and `CARD_PICK_WORDS` (classifying the overlay as `CardPick` with zero card candidates).
- **[crates/gk-produce-ui/src/screen.rs](../../crates/gk-produce-ui/src/screen.rs):**
  - Generalized `contains_acquire_header` to reject passive trigger-clause occurrences immediately followed by `'時'` for all picker action-header suffixes (`獲得`, `強化`, `削除`, `チェンジ`, `交換`, `選択`, `購入`).
  - Switched raw `joined.contains(...)` picker-header checks in `has_consult_or_picker_chrome`, `PICK_CONTROL_WORDS`, `has_upgrade_picker_body`/`has_change_picker_body`, and consult `flag_upgrade`/`flag_delete`/`flag_exchange`/`flag_drink_buy`/`flag_card_buy` to `contains_acquire_header`.
  - Added `"スキルカードチェンジ時"` to `PITEM_POPUP_TRIGGER_PHRASES` so P-item reveal overlays with this trigger clause still classify as `PopupReward` (`pitem_popup`) even if the P-item title OCR is garbled.
- **[crates/gk-produce-ui/tests/screen_tests.rs](../../crates/gk-produce-ui/tests/screen_tests.rs):**
  - Added `test_w1_pitem_reveal_with_card_change_trigger_classifies_as_popup_reward` replaying the exact parked live Run #13 W1 scene (with both populated and empty catalogs) plus a negative guard ensuring real `スキルカードチェンジ` deck pickers remain `ChangePick`.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce-ui`:
  - `src/lib.rs`: `18 passed; 0 failed`
  - `tests/guard_tests.rs`: `52 passed; 0 failed`
  - `tests/screen_tests.rs`: `79 passed; 0 failed` (including `test_w1_pitem_reveal_with_card_change_trigger_classifies_as_popup_reward`)
  - `tests/training_receipt.rs`: `24 passed; 0 failed`
  - Total: `173 passed; 0 failed`
- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: built cleanly.
- Read-only live-scene replay (`produce._scout_live_scene` with `GK_PY_SO=target/dev-release/libgk_py.so`):
  - `screen`: `popup_reward`
  - `recommendation`: `{'action': 'dismiss_popup', 'cues': ['pitem_popup'], 'item': '素敵なお仕事'}`
  - `planned_tap`: `{'label': '素敵なお仕事', 'point': [0.50005, 0.6818], 'reason': 'dismiss reward popup (pitem_popup)'}`
  - `ProduceGuard.check_tap`: `decision='allow'`, `category=None`, `block_reason=None`
- `python3 tools/check_policy_tags.py`: `80 policy IDs match the decision policy`
- `git diff --check`: clean

## 5. Next Steps

- Orchestrator integrates `t3/fix-pitem-popup-classification`, rebuilds `gk-py` on the live checkout, and resumes Run #13 through the guarded controller.
