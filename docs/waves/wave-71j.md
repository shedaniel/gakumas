# Wave 71J — Fix `step4_confirm` (`4.開始確認`) Anchored `"プロデュース開始 82→62"` Button (Run #30)

## Goal
Fix Live Run #30 Step 29 (`20261230-035554-初-legend-藤田ことね_ガラクタロード_`, `/tmp/run30_kotone_paused8.{jpg,json}`) where `4.開始確認` (`step4_confirm`) emitted `recommendation={"action": "start_produce", "step": "step4_confirm", "challenge_empty_slots": 0, ...}` with `planned_tap: null` 4 consecutive times and stopped with `stopped safely: screen=setup_wizard had no planned tap 4 times`. Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or idol/card names, `ProduceGuard` untouched).

## Commit SHA
`pending` (branch `t3/wave-71j-step4-start-button`)

## Root Cause
1. **Hardcoded `planned_tap["label"]` failed `_anchored_tap()`:** On DW-Proton X11, the enabled primary `4.開始確認` start button OCRs as a single merged label `"プロデュース開始 82→62"` (`[0.3241, 0.8208, 0.3537, 0.0625]`, `state="primary"`). In `server/gk/agent/produce.py` (`step4_confirm`), `scout_scene()` hardcoded `planned_tap["label"] = "プロデュース開始"` instead of using `start_el.text`. When `_scout_live_scene()` ran `_anchored_tap(v, tap)`, `_clean("プロデュース開始 82→62")` (`"プロデュース開始82→62"`) did not equal `"プロデュース開始"`, so `_scout_live_scene()` nulled `report["planned_tap"] = None` (`target_unreadable=True`) while keeping `recommendation["action"] == "start_produce"`. After 4 consecutive frames, `produce_play` stopped safely with `had no planned tap 4 times`.
2. **Loose `step4_confirm` button lookup:** `step4_confirm` used `_find_any(v, ("プロデュース開始",), ("button", "text"))`, which fell back to fuzzy `SequenceMatcher` matching (`v.find`) and did not restrict `button` elements to enabled `primary` controls with strict `プロデュース開始` (+ optional `NN→NN` AP transition) syntax.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added strictly fail-closed `_is_step4_start_label(text)` (matching exact `プロデュース開始` or `プロデュース開始` followed strictly by `_AP_TRANSITION_RE`) and `_find_step4_start_control(v)` (rejecting open dialogs, dimmed/disabled/secondary buttons, ambiguous duplicates, and `AP回復`/jewel/non-AP text; only falling back to an exact non-dim `text` `"プロデュース開始"` when no matching `button` exists on screen).
  - Updated `step4_confirm` in `scout_scene()` to use `_find_step4_start_control(v)` and set `planned_tap["label"] = start_el.text` so `_anchored_tap(v, tap)` and `_el_for_planned_tap(v, planned)` bind directly to the live OCR button element (`"プロデュース開始 82→62"`).
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave71j_step4_confirm_anchored_start_button_and_fresh_play` replaying the saved Run #30 Step 29 `4.開始確認` scene (`/tmp/run30_kotone_paused8_scene.json`) through `scout_scene()`, `_anchored_tap()`, `ProduceGuard.check_tap()`, and a fresh `produce_play()` entry (no `resume_campaign`) into Week 1 (`tmp_path`).
  - Added `test_wave71j_step4_confirm_fail_closed_on_dimmed_or_ap_refill` verifying dimmed/disabled/secondary `"プロデュース開始 82→62"`, `AP回復` / jewel spend cues, and `"プロデュース開始時から所持"` all fail closed without tapping.
- **`server/tests/agent/test_slot20.py`**:
  - Updated `test_wave58f_step4_challenge_panel_and_start_produce_with_icon_glyphs` and `test_wave58n_step4_transient_missing_challenge_panel_waits_then_starts` to assert the anchored `"プロデュース開始 100→80"` label and `_anchored_tap(...) is True`.

## Verification
- Disk replay of `/tmp/run30_kotone_paused8_scene.json`: `action="start_produce"`, `label="プロデュース開始 82→62"`, `point=[0.50095, 0.85205]`, `_anchored_tap=True`, `ProduceGuard.check_tap="allow"`.
- `pytest server/tests/agent/test_produce.py -k "wave71j or step4 or start_produce or setup_wizard" -q`: **`8 passed`** (`362 deselected`).
- `pytest server/tests/agent/test_slot20.py -k "step4 or wave58" -q`: **`16 passed`** (`64 deselected`).
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Rust modified: **No**.

## Next Steps
- Integrate Wave 71J and launch fresh `produce-play` directly on the parked `4.開始確認` screen so Live Run #30 taps `"プロデュース開始 82→62"` and enters Week 1.
