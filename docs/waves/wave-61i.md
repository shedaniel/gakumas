# Wave 61I — Fix W15 `change_pick` `missing matching change preview` after long simulation (Run #21)

## Goal
Fix Run #21 (`20261228-125118-初-legend-葛城リーリヤ_Agitato_`) W15 steps 2–5 safe stop (`screen=change_pick had no planned tap 4 times`, `wait_change: missing matching change preview`) immediately after Step 1 tapped `演出計画` (`re-select preselected 演出計画+ before confirm`).

## Commit SHA
`pending` (branch `t3/wave-61i-change-preview-match`)

## Key Changes
- **Root cause:** On Step 1 (`21:51:24.4`), `produce_play` captured `v1` (`v1.ts`), ran `terminal.deck_actions` campaign simulation for ~62s (`21:51:24` → `21:52:26.1`), then tapped `演出計画` (`r.tapped_at = action_ts = 21:52:26.144`). While every other post-tap recorder in `server/gk/agent/produce.py` (`activity_schedule.sent`, `week_confirm_pending`, `setup_next_pending`, `pending_reroll`, `tokubetsu_pending_confirm`, `consult_*`, `upgrade_receipt.record`, `pending_delete`) recorded `action_ts = _post_tap_ts(v.ts, tap_ts)`, `card_change.remember(state, v, rec)` recorded the stale pre-simulation `v.ts`. On Step 2 (`21:52:28.666`, 2.5s after the tap), `view.ts - pending[2]` was `64.2s > 60s`, causing `card_change._source()` to return `None`, `card_change.confirmation()` to return `False`, and `reselect_for_resume()` to skip because `state.pending_change` was non-`None` — deadlocking Steps 2–5 on `wait_change: missing matching change preview`.
- **`server/gk/agent/card_change.py`:**
  - Extended `remember(state, view, rec, *, ts: float | None = None)` to accept an explicit post-tap anchor timestamp `ts` (defaulting to `float(view.ts)` for backwards compatibility), keeping `_source()`'s fail-closed `0 < view.ts - pending[2] <= 60` invariant intact.
- **`server/gk/agent/produce.py`:**
  - Passed `ts=action_ts` in `card_change.remember(state, v, rec, ts=action_ts)` on `screen == "change_pick"`.
- **`server/tests/agent/test_change_receipt.py`:**
  - Added `test_w15_run21_long_simulation_anchors_pending_change_to_action_ts` reproducing the 62s simulation delay between `v1.ts` and `action_ts` through Step 1 `re-select` → `record_picker_tap` / `card_change.remember(..., ts=action_ts)` → Step 2 `confirm_change` (`ProduceGuard.check_tap == "allow"`), plus negative fail-closed tests for stale pre-tap frames (`v.ts <= action_ts`) and genuinely expired frames (`v.ts > action_ts + 60`).
- Pure Python only; zero Rust changes, zero hardcoded coordinates or card names.

## Verification / CRN Results
- **Saved-scene replay (`/tmp/run21_agitato_final_scene.json` + `/tmp/run21_agitato_final_end.jpg`, run state `20261228-125118-初-legend-葛城リーリヤ_Agitato_.json`):**
  - Pre-fix (`ts=None`, recording `v1.ts` 62s before tap): Step 2 reproduced `{'action': 'wait_change', 'reason': 'missing matching change preview'}`, `planned_tap=None`.
  - Fixed (`ts=action_ts = _post_tap_ts(v1.ts, tap_ts)`): Step 1 `select_change` `演出計画+` → tap `演出計画` `[0.1935, 0.81515]`; Step 2 `confirm_change` `演出計画+` → tap `チェンジ` `[0.50185, 0.90625]`, `ProduceGuard.check_tap == "allow"` (`in_consult_shop=False`).
- **Tests & Checks:**
  - `pytest server/tests/agent/test_change_receipt.py server/tests/agent/test_dec16_produce_fixes.py -q`: `33 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps
- Restart `gk-actions` (pure Python change; `gk-perception` and Rust `libgk_py.so` unchanged) and resume Run #21.
