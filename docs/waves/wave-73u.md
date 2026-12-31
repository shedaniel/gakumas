# Wave 73U — Fix `change_pick` `icon`-kind preview title verification

## 1. Goal

Fix the Speedrun Idol #8 (`姫崎莉波【L.U.V】`, W3 `おでかけ`, `screen=change_pick`) safe pause (`stopped safely: screen=change_pick had no planned tap 4 times`, `recommendation: {"action": "wait_change", "reason": "missing matching change preview"}`, run `20261231-004249-初-legend-姫崎莉波_L_U_V_` steps 182–186, saved frame `/tmp/speedrun_paused46.{jpg,json}`).

## 2. Commit SHA

`pending` (branch `t3/wave-73u-change-pick-preview`, base `41ae05fd`)

## 3. Root Cause & Key Changes

- **Root cause:** Step 182 selected `笑顔の基本` (`terminal.best_index == 4`, i.e. `choices[4]`, with `delta_vs_base: +834.12`; `choices[0].index == 4` was merely deck index 4 `ファンサの基本`). On steps 183–186, `笑顔の基本` was highlighted in the grid and displayed in the top preview panel with the primary `チェンジ` button active, so `parse_change_pick()` resolved `selected_name="笑顔の基本"`. However, the scene classifier tagged the top preview title OCR box as `kind="icon"` (`box=[0.2611, 0.0208, 0.2204, 0.0927]`, `centre[1]=0.067`) instead of `kind="text"`. Both `card_change.confirmation()` and `card_change.reselect_for_resume()` filtered `titles` strictly to `e.kind == "text"`, yielding an empty title set and rejecting both live confirmation and resume re-selection with `wait_change: missing matching change preview`.
- **Changes:**
  - `server/gk/agent/card_change.py`: Extracted shared `_preview_titles(view)` used by both `confirmation()` and `reselect_for_resume()`. Accepts canonical card titles from non-`dim`/non-`disabled` `kind="text"` elements anywhere and `kind="icon"` OCR elements in the top preview band (`centre[1] < 0.30`), while strictly excluding `kind="tile"` icon-matcher guesses, grid-band `icon` elements (`centre[1] >= 0.30`), and `dim`/`disabled` elements.
  - `server/tests/agent/test_change_receipt.py`: Added live-confirm + 2-step resume replay regression test (`test_w3_change_pick_icon_kind_preview_title_live_confirm_and_resume_replay`), 5 parametrized fail-closed negative tests (`test_w3_change_pick_icon_preview_fail_closed_negatives`), and modal mismatch negative test (`test_change_confirm_modal_rejects_mismatched_top_icon_title`).
  - Pure Python, zero Rust changes, zero hardcoded card/idol names or pixel coordinates, zero weakened fail-closed guards.

## 4. Verification / CRN Results

- **Saved-frame replay (`/tmp/speedrun_paused46_scene.json` + `campaign_state.restore(..., expected_id="20261231-004249-初-legend-姫崎莉波_L_U_V_")`):**
  - Resume Step 1 (`pending_change=None`): `change_pick`, `select_change` → `笑顔の基本 @ [0.19445, 0.4719]`, `_anchored_tap=True`, `ProduceGuard.check_tap == "allow"`.
  - Resume Step 2 (after `card_change.remember`): `change_pick`, `confirm_change` → `チェンジ @ [0.50185, 0.90625]`, `_anchored_tap=True`, `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest:** `server/tests/agent/test_change_receipt.py` (all tests pass, including new Wave 73U live/resume + 6 fail-closed negative tests).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Resume Speedrun Idol #8 (`姫崎莉波【L.U.V】`) via the guarded controller after parent merges `t3/wave-73u-change-pick-preview`.
