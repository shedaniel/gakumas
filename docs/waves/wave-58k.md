# Wave 58K — Fix `_restore_training_menu` Missing `0` P-Point Frame Reread on Initial `特別指導` Grid (Run #17 W9)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-023105-初-legend-葛城リーリヤ_Agitato_`) W9 `特別指導` (`p_points=0`) stopping safely during resume verification with `training menu verification failed (unmatched training selection)` when full-frame OCR drops the `0` P-point badge on the initial card-selection grid (`カスタマイズするスキルカードを1つ選んでください`).

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-training-points-reread`)

## 3. Root Cause & Key Changes

### Root Cause
- **Two-part resume gap on the initial `特別指導` card grid:**
  1. In `produce_play` (`server/gk/agent/produce.py`), `needs_menu_frame` only captured `(first_frame, later_frame)` when `"カスタマイズメニュー"` or `training_debit.present(...)` was visible — NOT on the initial unselected `特別指導` grid (`カスタマイズするスキルカードを1つ選んでください`), so `_restore_training_menu` received `frames=(None, None)`.
  2. In `_restore_training_menu`, the initial-grid verification branch checked raw `parse_consult_screen(view).p_points` (`None` on Run #17 W9 because full-frame PP-OCR dropped the `0` P-point badge) without re-reading P-points from the captured `(first_frame, later_frame)` via the stamina-anchored crop helper (`_reread_week_p_points` already reads `0` cleanly on both `w8` and `w9`, including `37145` stamina OCR).

### Key Changes (Pure Python — Zero Rust Changes, Zero Hardcoded Names/Coords)
- **`server/gk/agent/produce.py`:**
  - Extracted shared stamina-anchored crop planning and parsing helpers (`_week_p_points_crop_plan`, `_apply_reread_p_points`, `_reread_crop_text_sync`, `_reread_week_p_points_from_frame`) reused by both async `_reread_week_p_points` and sync `_restore_training_menu`.
  - Updated `_restore_training_menu(..., frames=None, reader=None)` to check the structural initial-grid invariants first and, when `obs_pp` is `None` or disagrees with `state.p_points` while both `frames` are present, corroborate P-points from `(first_frame, later_frame)` via `_reread_week_p_points_from_frame(..., force_on_mismatch=True)`. Preserves strict fail-closed safety: missing/blank frames, frame-to-frame disagreement, or re-read P-points still disagreeing with `state.p_points` continue to raise `ValueError("unmatched training selection")`.
  - Updated `produce_play`'s training-menu resume branch (`needs_training_frame`) to capture `(first_frame, later_frame)` whenever `parse_consult_screen(vw).is_tokubetsu_shido` is true (including the initial grid) and forward `reader=service_reader` to `_restore_training_menu`.
- **Tests (`server/tests/agent/test_training.py`):**
  - Added `test_restore_training_menu_rereads_missing_zero_p_points_from_frames_and_fails_closed` covering positive `p_points=None` + frame reread `"0"` (with both `37145` and `37/45` stamina HUD) and five fail-closed negative cases (`frames=None`, partial `(frame, None)`, blank/unreadable frames, mismatch `120 != 0`, and cross-frame disagreement `0` vs `120`), all raising `ValueError("unmatched training selection")`.

## 4. Verification Results

- **Read-only Run #17 W9 replay (`/tmp/run17_agitato_w9_scene.json` + `/tmp/run17_agitato_w9_end.jpg` and `/tmp/run17_agitato_w8_scene.json` + `/tmp/run17_agitato_w8_end.jpg`):**
  - `campaign_state.restore("20261227-023105-初-legend-葛城リーリヤ_Agitato_")` + `_restore_training_menu(..., views=(v1, v2), frames=(f1, f2))` succeeded on both `w9` and `w8` (`week=9`, `p_points=0`, `tokubetsu_customize_count=0`).
  - Subsequent `scout_scene` exited `特別指導` via `×終了` (`{"kind": "exit", "reason": "all verified training prices exceed balance", "scored": False}`) with `ProduceGuard.check_tap == "allow"`.
  - Both `frames=None` and blank frames failed closed with `ValueError("unmatched training selection")` on both `w9` and `w8`.
- **Unit tests & checks:**
  - `tests/agent/test_training.py` + `tests/agent/test_training_guard.py` — `73 passed` (`42` in `test_training.py`, `31` in `test_training_guard.py`).
  - `tests/agent/test_produce.py -k "reread_week_p_points or truncat or 5P"` — `3 passed`.
  - `python3 tools/check_policy_tags.py` — passed (`81 policy IDs match the decision policy`).
  - `git diff --check` — clean.

## 5. Next Steps

- Integrate `t3/fix-training-points-reread`, restart `gk-actions`, and resume Run #17 W9 via guarded `resume_campaign="20261227-023105-初-legend-葛城リーリヤ_Agitato_"`.
