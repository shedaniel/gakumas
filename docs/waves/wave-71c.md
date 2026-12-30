# Wave 71C — Filter Idol Road Tower P-Items & Harden `result` Screen `TAPで次へ` OCR Jitter

## Goal

Fix two P0 regressions identified in Run #28–#29 reflections before Kotone live produce:
1. Prevent Idol Road tower / Contest stage-only P-items (such as `初星オブジェ（銀）`) from being merged into `ProduceState.items` or locking `state.battle_items_verified = True`.
2. Prevent PP-OCR single-character corruption of `TAPで次へ` (such as `TAP莓次へ` at Run #29 step 226) on `最終プロデュース評価` from falling through to `action="finish"` and prematurely ending the run before photo selection and `produce-memory`.

## Commit SHA

`pending` (branch `t3/wave-71c-tower-item-and-result-ocr`, pure Python, zero Rust changes)

## Root Cause

1. **Phantom Idol Road tower P-item in `_merge_battle_items()` (`server/gk/agent/produce.py`):**
   - In Run #29 W12 Lesson, battle P-item icon scanning misread an item as `初星オブジェ（銀）` (`pitem_01-0-001-0-000`), an Idol Road / Contest stage-only P-item that cannot exist in Produce.
   - `_merge_battle_items()` merged it unconditionally into `state.items`, and `_run_battle_handoff()` locked `state.battle_items_verified = True`, permanently poisoning W12–W18 forecasts and forcing a spurious W18 Final Retry (`468,679 → 457,267`, `-114` Eval).
   - Masterdata inspection of `$GK_DATA/master/items.json` (1,171 entries / 751 unique names) confirmed an exact, zero-overlap ID predicate with zero hardcoded item names: every Idol Road tower / Contest stage-only P-item has an ID matching `^(?:pitem_tower_|pitem_\d+-0-\d+-\d+-\d+$)` (11 unique names, 0 overlap with the 740 Produce-legal item names, while preserving Produce-legal `N`-rarity map items such as `きらめきリボン` / `きらめきイヤリング` / `きらめきブレス`).
2. **Premature `action="finish"` on `result` screen `TAP莓次へ` (`server/gk/agent/produce.py`):**
   - At Run #29 step 226 (`20261230-000155`), PP-OCR read `TAPで次へ` as `TAP莓次へ` on `最終プロデュース評価`.
   - `_is_result_advance_label()` only checked exact `_RESULT_ADVANCE_LABELS` and exact `_TAP_TO_NEXT_SUBSTRINGS` (`TAPで次`), returning `False`, so `info.kind == "result"` fell through to the unconditional `else: action = "finish"` branch and exited with `status="done"` before photo selection.

## Key Changes

- [`server/gk/exam/resolve.py`](../../server/gk/exam/resolve.py): Added masterdata-backed `is_produce_legal_item(name, *, plan=None)` using `_NON_PRODUCE_ITEM_ID_RE = re.compile(r"^(?:pitem_tower_|pitem_\d+-0-\d+-\d+-\d+$)")` against `resolve("item", ...)` (with cached `$GK_DATA/master/items.json` lookup and offline `rules/items.json` `rarity == "N" and domain != "map"` fallback; zero hardcoded item names).
- [`server/gk/agent/produce.py`](../../server/gk/agent/produce.py):
  - Updated `_merge_battle_items(..., rejected_out=None)` and `ProduceState.add_item()` to filter out non-produce stage/tower items via `resolve.is_produce_legal_item()`, log a warning, preserve existing items if all incoming items are illegal, and report rejected items via `rejected_out`.
  - Updated `_run_battle_handoff()` to record a step trace note and force `state.battle_items_verified = False` whenever any non-produce battle P-item is rejected.
  - Extracted DRY `_is_tap_to_next_text()` (matching `_TAP_TO_NEXT_SUBSTRINGS` or case-insensitive `re.compile(r"TAP.{0,2}次", re.IGNORECASE)` on whitespace-stripped cleaned text) and reused it across `_find_tap_to_next_el()`, `_is_result_advance_label()`, `popup_reward` cue detection, and benign repeat-label checks.
  - Updated `parse_result_screen()` to fall back to `_find_tap_to_next_el(v)` when `done_el is None` (covering truncated jitter like `TAP莓次`).
  - Hardened `info.kind == "result"` fail-closed: only verified terminal labels (`_is_result_terminal_label`: `完了`, `終了`, `プロデュース終了`, `ホームへ`, `プロデュースへ`) when not on a `最終プロデュース評価`/`評価値` screen with a visible `TAP...次` prompt may emit `action="finish"`; unrecognized labels fail closed to `action="wait_result"` with `planned_tap=None`, and `is_terminal_text` without a button never finishes on `最終プロデュース評価`/`評価値`.
- [`server/tests/agent/test_resolve_wiring.py`](../../server/tests/agent/test_resolve_wiring.py): Added `test_merge_battle_items_rejects_idol_road_tower_items` and `test_run_battle_does_not_lock_battle_items_verified_when_tower_item_rejected`.
- [`server/tests/agent/test_produce.py`](../../server/tests/agent/test_produce.py): Added `test_result_advance_label_tolerates_tap_to_next_ocr_jitter_and_fails_closed` (positive `TAPで次へ` / `TAP莓次へ` / `TAP莓次` + negative fail-closed checks).

## Verification

- **Targeted pytest:** `test_resolve_wiring.py`, `test_challenge_cap.py`, and targeted `test_produce.py` result/battle-handoff tests (`16 passed`), plus `test_produce_screen_rust.py` (`60 passed`).
- **Real masterdata verification:** Verified `resolve.is_produce_legal_item()` and `produce._merge_battle_items()` directly against `/media/gakumas/data/master/items.json`.
- **Policy tags & diff check:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` clean.

## Next Steps

Merge `t3/wave-71c-tower-item-and-result-ocr` after Critic review before starting Kotone live produce.
