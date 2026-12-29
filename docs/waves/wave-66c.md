# Wave 66C — Filter Oversized Background Battle Cards in Road `選択` Choice Row

## Goal

Fix Idol Road Stage 24 (`葛城リーリヤ`) Turn 2 `選択` copy-overlay stall (`stage 24: choice row does not match the expected hand; resuming (1)` → `missing choice context or unverified choice layout`) in pure Python with strict fail-closed expected-hand verification and zero hardcoded card names or pixel coordinates.

## Commit SHA

- `pending` (local commit on branch `t3/wave-66c-road-choice-bg-card-filter`; Rust modified: **No**)

## Root Cause

On Turn 2 of Idol Road Stage 24 after playing `国民的アイドル+` → `エキサイト+`, the `選択` copy overlay (`スキルカードが選択されていません`) displayed:
- Actual choice-row tile: `無自覚チャーム` at `[0.113, 0.3115, 0.1648, 0.0927]` (`w=0.1648, h=0.0927`).
- Blurred played background card falsely detected as a tile: `エキサイト` at `[0.3667, 0.4729, 0.2685, 0.1698]` (`w=0.2685, h=0.1698`).

Two bugs combined:
1. `battle_targets.choice_button()` collected every `tile` between the `選択` prompt and `決定` without excluding oversized blurred background battle cards (or non-card tiles), so `len(choices) == 2 != count == 1` failed closed.
2. `road.pick_choice()` popped `r.road_choices[0]` *before* verifying `battle_targets.choice_button()`, so the outer `road-clear` resume retry (`open_idol()`) saw an empty `road_choices` list and raised `missing choice context or unverified choice layout`. Similarly, a fresh `road-clear` started while parked on an orphaned `選択` overlay had no in-memory `road_choices`/`road_pre`.

## Key Changes

- **`server/gk/agent/battle_targets.py`** (pure Python):
  - Added `_is_oversized_battle_card_tile()`, `_is_choice_tile()`, and `_choice_tile_matches_expected()`.
  - Updated `choice_button(view, index, count, expected_names=None)` to exclude non-card tiles and oversized blurred background battle cards (`w >= 0.23 and h >= 0.14`), reuse `_tile_rows()` + `_is_background_hand_row()` to drop any trailing larger background hand row, require a single aligned choice row of exact length `count`, and fail closed unless every tile matches `expected_names` when supplied.
- **`server/gk/agent/road.py`** (pure Python):
  - Updated `pick_choice()` to pass `expected_names=[sim.option_key(pre, i)[0] for i in options]` to `battle_targets.choice_button()` and peek `r.road_choices[0]` instead of popping before verification.
  - Updated `open_idol()` so a fresh `road-clear` parked on an orphaned `選択` overlay (with no in-memory `road_choices`/`road_pre`) safely dismisses it via `キャンセル` and verifies `選択されていません` clears (failing closed if still up), resuming the battle cleanly.
- **`server/tests/agent/test_battle_targets.py`**:
  - Added saved-scene replay test for `/tmp/road24_lilja_paused_scene.json` (plus inline fixture) verifying `エキサイト` is excluded and `無自覚チャーム+` is selected end-to-end through `choice_button()` and `pick_choice()`.
  - Added negative fail-closed tests for mismatched expected hand, background-only tile, ambiguous extra tile, unlabeled tile, preserved `road_choices` on failure, and `open_idol()` orphaned `選択` overlay dismissal / fail-closed stop.

## Verification

- `test_battle_targets.py` + `test_road.py -k choice`: `6 passed`
- `test_battle_targets.py` + `test_road_drink_targets.py`: all passing
- `python3 tools/check_policy_tags.py`: passing
- `git diff --check`: clean

## Next Steps

Deploy Wave 66C to `gk-actions.service` and re-enqueue `road-clear` for `葛城リーリヤ` Stage 24 (the updated `open_idol()` will cleanly dismiss the parked orphaned T2 `選択` overlay via `キャンセル` and resume Stage 24 Turn 2, or re-enter Stage 24 if retired).
