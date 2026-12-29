# Wave 66D — Order-Independent Fail-Closed Matching in Road `選択` Choice Row

## Goal

Fix Idol Road Stage 24 (`葛城リーリヤ`) Turn 6 `選択` copy-overlay stall (`choice row does not match the expected hand`) in pure Python (`server/gk/agent/battle_targets.py` + tests + docs, zero Rust changes, zero hardcoded card names or coordinates) while preserving all fail-closed safety guards.

## Commit SHA

- `pending` (local commit on branch `t3/wave-66d-choice-bg-hand-row-and-plus`; Rust modified: **No**)

## Root Cause

On Turn 6 of Idol Road Stage 24 after playing `エキサイト+`, `/tmp/road24_lilja_paused2.jpg` and `/tmp/road24_lilja_paused2_scene.json` showed:
- Blurred background battle cards (`深呼吸` at `[0.2167, 0.6906, 0.2667, 0.1698]`, `エキサイト` at `[0.3667, 0.4729, 0.2704, 0.1792]`, `シュプレヒコール` at `[0.5185, 0.6917, 0.2667, 0.1688]`) were already excluded by `_is_oversized_battle_card_tile()`, and `_choice_tile_matches_expected()` already accepted art-only `シュプレヒコール` (`ref.id=126`) for `"シュプレヒコール+"`.
- The actual failure was **tile ordering**: the battle hand at the bottom was `[深呼吸, シュプレヒコール+]` (left-to-right), so `road.pick_choice()` passed `expected_names=["深呼吸", "シュプレヒコール+"]` with `index=1`, whereas the game's `選択` overlay displayed the two selectable tiles in `[シュプレヒコール, 深呼吸]` order (`[0.113, 0.3104, 0.1648, 0.0938]` and `[0.3167, 0.3104, 0.1667, 0.0938]`). Because `battle_targets.choice_button()` zipped `choices` positionally with `expected_names`, the valid reordered row failed closed.

## Key Changes

- **`server/gk/agent/battle_targets.py`** (pure Python):
  - Added `_has_perfect_matching()` and `_resolve_expected_choice_tile()` to verify a 1-to-1 full-row bijection between visible choice tiles and `expected_names` regardless of overlay sort order, and return the target tile only when `expected_names[index]` resolves unambiguously (failing closed when distinct canonical cards — such as unlabelled base vs `+` copies of the same card — can share candidate tiles, or when no perfect matching exists, or when the resolved tile is `disabled`/`dim`).
  - Wired `_resolve_expected_choice_tile()` into `choice_button()`.
- **`server/tests/agent/test_battle_targets.py`**:
  - Added saved-scene replay test for `/tmp/road24_lilja_paused2_scene.json` (plus inline fixture) covering both battle-hand order (`["深呼吸", "シュプレヒコール+"]`, `index=1` and `index=0`), overlay order (`["シュプレヒコール+", "深呼吸"]`, `index=0`), and end-to-end `road.pick_choice()` replay.
  - Added negative fail-closed tests for mismatched multisets, ambiguous unlabelled base vs `+` pairs, disambiguated `+`-labelled pairs, reordered identical duplicates, and disabled matched targets.

## Verification

- Saved scene replays:
  - `/tmp/road24_lilja_paused_scene.json` (T2 `["無自覚チャーム+"]`, `index=0`) -> `無自覚チャーム` at `[0.113, 0.3115, 0.1648, 0.0927]`
  - `/tmp/road24_lilja_paused2_scene.json` (T6 `["深呼吸", "シュプレヒコール+"]`, `index=1` and `["シュプレヒコール+", "深呼吸"]`, `index=0`) -> `シュプレヒコール` at `[0.113, 0.3104, 0.1648, 0.0938]`
- `pytest server/tests/agent/test_battle_targets.py server/tests/agent/test_road.py -k "choice or battle_targets or statuses" -q`: `19 passed`
- `pytest server/tests/agent/test_battle_targets.py -q`: `13 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

Deploy Wave 66D to `gk-actions.service` and resume Idol Road Stage 24 (`葛城リーリヤ`).
