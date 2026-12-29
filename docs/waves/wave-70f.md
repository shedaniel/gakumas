# Wave 70F — Fix P-Item Reveal Popup Shadowed as `week_schedule` (Run #28)

## Goal

Unblock Live Run #28 (`20261229-190140-初-legend-氷渡香名江_メタモルフォーゼ_`, W8 step 192), which stopped safely with `screen=week_schedule had no planned tap 10 times` (`wait_schedule_ocr: merged schedule OCR box; reread`), with a clean, fail-closed pure-Python fix (zero Rust changes, zero hardcoded pixel coordinates or idol/item names).

## Commit SHA

- `pending` (branch `t3/wave-70f-merged-schedule-ocr`)

## Root Cause

- After confirming `相談` on W8 `week_schedule` (steps 178–179) and passing loading transitions (steps 181–182), the support P-item acquisition reveal popup for `お嬢様おでかけセット` appeared (steps 183–192, `/tmp/run28_meta_paused5.jpg` + `/tmp/run28_meta_paused5_scene.json`).
- Because the canonical P-item name `お嬢様おでかけセット` is rendered in a wide primary banner button (`box=[0.1056, 0.6594, 0.7889, 0.0448]`) containing the substring `"おでかけ"`, Rust `gk_produce::inspect_produce_screen` added it to `week_action_els`, suppressing `has_pitem_reveal_context` (`pitem_popup`) and classifying the screen as `week_schedule` (`cues=('remaining_weeks', 'おでかけ')`).
- `parse_week_status()` then saw that single `0.7889`-wide box exceed `_MAX_SINGLE_SCHEDULE_OPTION_WIDTH` (`0.36`), flagged `has_merged_option = True`, and looped `wait_schedule_ocr: merged schedule OCR box; reread` 10× until safe stop.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Extracted DRY helpers `_find_pitem_reveal_banners(v)` and `_has_bottom_picker_action_button(v)` shared by both the existing `card_pick` (`スキルカードチェンジ`) shadow and the new `week_schedule` shadow in `inspect_produce_screen()`.
  - Added strictly fail-closed `_is_shadowed_week_schedule_pitem_popup(v)`: reclassifies `week_schedule` to `popup_reward` (`cues=("pitem_popup",)`, `acquired_item=pitem_name`) only when `v.dialog is None`, there are zero card/drink tiles, zero bottom picker/confirm buttons (`y >= 0.78`), exactly one wide (`w >= 0.40`) mid-lower (`0.50 <= cy <= 0.80`) primary banner resolving via `resolve.rules_canonical("item", ...)`, effect description text directly below the banner, zero schedule prompts (`行動を選択`/`おすすめ`/`早送り`), and zero other buttons or standalone/merged schedule-option text in the lower half (`y >= 0.55`).
  - Genuine merged `week_schedule` OCR boxes remain `week_schedule` -> `wait_schedule_ocr` (fail-closed).
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave70f_pitem_popup_with_schedule_keyword_name_classifies_and_dismisses` (Run #28 W8 step 192 replay asserting `popup_reward`, `pitem_popup`, `st.items` update, anchored tap, and `ProduceGuard.check_tap == "allow"`) and `test_wave70f_shadowed_week_schedule_pitem_popup_fail_closed_negatives` (5 fail-closed negative cases).

## Verification / Replay Results

- **Isolated Run #28 saved-frame replay** (`/tmp/run28_meta_paused5_scene.json` + `20261229-190140-初-legend-氷渡香名江_メタモルフォーゼ_.json` copied into `TemporaryDirectory`):
  - `inspect_produce_screen` → `popup_reward`, `cues=('pitem_popup',)`, `acquired_item='お嬢様おでかけセット'`.
  - `scout_scene` → `screen='popup_reward'`, `parsed={'item': 'お嬢様おでかけセット'}`, `planned_tap={'label': 'お嬢様おでかけセット', 'point': [0.50005, 0.6818], 'reason': 'dismiss reward popup (pitem_popup)'}`, `_anchored_tap == True`, `ProduceGuard.check_tap == "allow"`, and `'お嬢様おでかけセット'` recorded in `st.items`.
- **Unit tests & lint:** targeted pytest (`test_produce.py -k "wave70f or merged_schedule or pitem_popup"`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Resume Live Run #28 via the guarded controller and run full test suite + Critic review before pushing.
