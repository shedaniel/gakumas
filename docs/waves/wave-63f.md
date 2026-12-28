# Wave 63F — Fix Stale Pre-Preview `delete_pick` Grid Hard-Stop After `select_delete` (Run #23 W17)

## 1. Goal

Fix Live Run #23 (`20261228-202431-初-legend-葛城リーリヤ_Agitato_`) W17 `相談` `delete_pick` Step 150 `stop_unverified_delete: Unexpected deletion confirmation` immediately after Step 149 tapped `存在感` (`preview ranked shop deletion 存在感`), while preserving all fail-closed deletion guards and verifying clean `resume_campaign` recovery on `/tmp/run23_agitato_complete_scene.json`.

## 2. Commit SHA

- Branch: `t3/wave-63f-delete-pick-confirm` (pure Python, zero Rust changes, zero hardcoded card names/coordinates)
- Commit: recorded locally on branch (not pushed)

## 3. Root Cause & Key Changes

- **Root cause:** On Step 149 (`ts=1798490180.57`), `plan_delete()` tapped `存在感` (`action="select_delete"`), setting `state.pending_delete = ("存在感", "preview", action_ts)` with `SETTLE_FAST_S` (`0.12 s`). Step 150 (`ts=1798490181.58`, `1.01 s` later) observed a stale pre-preview `delete_pick` frame before the preview panel finished opening (`confirm_enabled=False`), so `plan_delete()` did not emit `action="confirm_delete"` (`preview=False`). In `_scout_live_scene()`, `previous` was non-empty (`phase="preview"`) while `preview` and `modal` were both `False`, hitting `if (payment and not modal) or (previous and not (preview or modal)):` (`server/gk/agent/produce.py`), which wiped `state.pending_delete` and hard-stopped with `stop_unverified_delete: Unexpected deletion confirmation`.
- **Key changes (`server/gk/agent/produce.py`):**
  - Extracted shared `_delete_settle_ok` guard in `_scout_live_scene()` (reused by both `wait_delete_modal` and the new `wait_delete_preview`): requires active `previous`, `not payment`, `not modal`, `not v.dialog`, `0 < v.ts - previous[2] <= 5.0`, matching `consult_delete_request["target"]` when present, and no `スキルカード削除` modal header.
  - Added symmetric `wait_delete_preview` branch when `_delete_settle_ok and previous[1] == "preview" and report["screen"] == "delete_pick" and not preview`, requiring `not confirm_enabled`, `not is_confirm_modal`, `rec.get("action") in (None, "select_delete", "wait_delete")`, and matching planned card key: preserves `state.pending_delete = previous` and emits `wait_delete_preview` (`planned_tap=None`).
  - Registered `"wait_delete_preview"` in `produce_play()`'s `settling` action tuple alongside `"wait_delete_modal"`.
- **Unit tests (`server/tests/agent/test_produce.py`):**
  - Added `test_stale_delete_pick_grid_after_select_delete_waits_for_preview_and_resumes` covering: (1) stale pre-preview `delete_pick` grid `1.01 s` after `select_delete` waiting with `wait_delete_preview` then confirming the inlined Run #23 `存在感` `削除 P 125` preview (`ProduceGuard.check_tap == "allow"`); (2) fail-closed negatives (expired `> 5.0 s` window, unexpected confirmation modal during `preview` or with `pending_delete=None`, partial `スキルカード削除` header, unverified preview with `pending_delete=None`, and wrong price `P 200`); and (3) `produce_play(resume_campaign=...)` recovery on the parked Run #23 `delete_pick` preview.

## 4. Verification Results

- **Isolated Run #23 5-run lineage replay (`/tmp/run23_agitato_complete_scene.json`):** `produce_play(resume_campaign="20261228-202431-初-legend-葛城リーリヤ_Agitato_", dry_run="0", max_steps="1")` cleanly recovers via `_recover_paid_delete_pick` and taps `削除` (`confirm selected deletion preview 存在感`) with `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest:** `server/tests/agent/test_produce.py -k "delete" -v` → `14 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`; `git diff --check` → clean.

## 5. Next Steps

- Resume Live Run #23 via `resume_campaign="20261228-202431-初-legend-葛城リーリヤ_Agitato_"` from the parked W17 `相談` `delete_pick` preview (`存在感`, `削除 P 125`).
