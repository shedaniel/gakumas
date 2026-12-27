# Wave 60H: Verified Live Battle Pile-Picker for `_pile_drink` (`初星黒酢` / `ほっと緑茶`)

## Goal
Support live battle execution of pile-picker P-drinks (`hand_pick` / `hold_pick` from `山札`/`捨札`, i.e. `初星黒酢` and `ほっと緑茶`) in `server/gk/agent/battle_targets.py`, `server/gk/agent/road.py`, and `server/gk/agent/final_retry.py` with zero hardcoded coordinates/names, zero DRY violations, and strict fail-closed card-identity verification, unblocking Live Run #19 W14 `Viレッスン` T1 (`初星黒酢` slot 1 → `('祝福', (0, 0, 0, 0))`).

## Commit SHA
`pending` (local commit on `t3/implement-pile-drink-picker`, not pushed)

## Key Changes
1. **Battle pile-picker modal helpers (`server/gk/agent/battle_targets.py`)**:
   - Added pure, anchor-derived helpers with zero hardcoded coordinates:
     - `pile_picker_modal(view)` — requires unique `決定` button, `選択` prompt or `山札`/`捨札` zone header above `決定`, no `dialog`, no `SKIP`, and returns selectable card tiles in row-major order.
     - `pile_picker_candidates(view, target_name, *, target_mods)` — matches tiles by canonical card name (preferring exact OCR label matches with `+` upgrade parity, rejecting `ref` custom-level/mod mismatches and label mismatches, and flagging art-only tile matches as `label_exact=False`).
     - `pile_picker_selection_matches(view, target_name, *, target_mods, label_exact)` — post-tap pre-`決定` verification requiring primary enabled `決定`, absence of `選択されていません`, exact card name + `+` parity in the preview (or `label_exact=True` when no preview text exists), and zero `ref` custom-level/mod contradictions.
     - `pile_picker_scroll_anchor(view, size)` — derives wheel-scroll coordinates from the detected tile grid bounds and `決定` button.
2. **Fail-closed pile-drink execution & reconciliation (`server/gk/agent/road.py`)**:
   - Extracted shared `_comparison_card(s, card)` helper (reused by both `_playable_card_x` and `_check_pile_drink_target`).
   - Added `_supported_pile_drink()` / `_unsupported_pile_drink()` (`hand_pick` / `hold_pick`, `n == 1`) and `_check_pile_drink_target()` to reject unsupported targets or ambiguous mixed-mod / mixed-custom copies in `deck + discard` **before** tapping the drink.
   - Added `_pick_pile_drink_card()` with bounded scrolling (reusing `_wait_scroll_frame`), candidate skipping on upgrade-preview mismatch (never tapping `決定` on an unverified card), and structured scene-element logging on failure.
   - Extended `use_drink()` to accept `pile_target` and execute `_pick_pile_drink_card()` after `使う`, while keeping non-pile drink confirmation unchanged and rejecting missing `pile_target`.
   - Extended `reconcile_drink()` to verify hand growth (`Counter` match of picked card in hand, non-partial) for `hand_pick` drinks alongside consumed drink bar and `traces.STATUS` (`消費体力増加` `double_cost`).
3. **Final Exam retry support (`server/gk/agent/final_retry.py`)**:
   - Updated `capture()` to block only `road._unsupported_pile_drink(drink)` so `初星黒酢` and `ほっと緑茶` are allowed in W18 Final Exam retry evaluation.
4. **Tests (`server/tests/agent/test_road_drink_targets.py`, `server/tests/agent/test_final_retry.py`)**:
   - Replaced the old unconditional-block test with positive end-to-end tests (`初星黒酢` and `ほっと緑茶` exact match + reconciliation, off-screen scroll, skipping `祝福+` to confirm `祝福`) and fail-closed negative tests (`custom_mismatch`, `missing_confirm`, `dim_confirm`, `wrong_card`, `unverified_plus`, `scroll_exhausted`, mixed modified copies pre-tap).
   - Updated `test_final_retry.py` to assert `初星黒酢` and `ほっと緑茶` are accepted with `restriction is None`.

## Verification / CRN Results
- **Rust modified**: No (pure Python).
- **Read-only `resume_lesson` check**: `produce._resume_stopped_lesson(Path("/media/gakumas/data"), state, "20261227-201231-初-legend-葛城リーリヤ_Agitato_")` returned `True` (`week=14`, `deck len=26`, `resume_lesson={'kind': 'lesson', 'stat': 'vi', 'label': 'Viレッスン', 'lesson_limit_up': 90, ...}`).
- **Targeted pytest**: `tests/agent/test_road_drink_targets.py tests/agent/test_road*.py tests/agent/test_battle_targets.py tests/agent/test_final_retry.py -q` → **273 passed, 2 skipped** (33.55 s).
- **Policy tags & whitespace**: `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`; `git diff --check` → clean.

## Next Steps
- Resume Live Run #19 (`resume_lesson="20261227-201231-初-legend-葛城リーリヤ_Agitato_"`) through the guarded controller on W14 `Viレッスン` T1 and confirm live `初星黒酢` pile-picker execution.
