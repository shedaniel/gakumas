# Wave 58H — Fix Stale Pre-Modal `delete_pick` Preview Hard-Stop After `confirm_delete` (Run #17 W5)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-014056-初-legend-葛城リーリヤ_Agitato_`) W5 step 45 `stop_unverified_delete` (`Unverified card deletion target or debit`) on the `相談` paid skill card deletion flow (`軌道修正+`, `330 → 230`, `100` P-points), and verify read-only that both live-in-session progression and post-`campaign_state.restore` resume cleanly verify `軌道修正+` & `330 → 230` (`100P`), plan `削除`, and pass `ProduceGuard.check_tap == "allow"`.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-paid-delete-resume-guard`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Stale pre-modal `delete_pick` preview treated as unverified preview (`server/gk/agent/produce.py` `_scout_live_scene`):**
   - At W5 step 44 (`1798335999.412`), the controller tapped `削除` (`action="confirm_delete"`, `delete="軌道修正+"`) on `delete_pick` and set `state.pending_delete = ("軌道修正+", "modal", step44_ts)`.
   - At step 45 (`1798336001.309`, `1.90 s` later), the captured scene was still the pre-modal `delete_pick` preview (`軌道修正+` selected, `削除` enabled, no `スキルカードを削除しますか` prompt yet) before the `スキルカード削除` modal finished opening (`screen="delete_pick"`, `action="confirm_delete"` → `preview=True`, `modal=False`, `payment=False`).
   - `_scout_live_scene` immediately cleared `state.pending_delete = None` and evaluated `expected = "preview" if preview else "modal"` (`"preview"`), failing `previous[1] == expected` (`"modal" != "preview"`) and hard-stopping with `stop_unverified_delete` (`Unverified card deletion target or debit`) instead of waiting for the confirmation modal to open (unlike `upgrade_receipt.py`, which waits on `phase == "payment"`).
2. **Post-`campaign_state.restore` resume already verified:** Read-only replay of `campaign_state.restore("20261227-014056-初-legend-葛城リーリヤ_Agitato_")` + `_recover_paid_delete_payment` + `_scout_live_scene` against `/tmp/run17_agitato_w4_scene.json` + `/tmp/run17_agitato_w4_end.jpg` confirmed that resume already recovers `consult_delete_request` (`軌道修正+`, `100P`), verifies `_verified_delete_receipt == 100` (`330 → 230`), plans `削除`, and passes `ProduceGuard.check_tap == "allow"`.

### Key Changes (Pure Python — Zero Rust Changes, Zero Hardcoded Names/Coords)
- **`server/gk/agent/produce.py`:**
  - In `_scout_live_scene`: when `previous` is `(target, "modal", ts)` and the frame within `0 < v.ts - ts <= 5.0` is still the matching pre-modal `delete_pick` preview (`preview=True`, `payment=False`, `modal=False`, `not v.dialog`, no `スキルカード削除` header, selected card matches `previous[0]` with corroborating text, and `previous[0] == consult_delete_request["target"]` when present), restore `state.pending_delete = previous` (preserving the original `ts` so the 5 s window never resets) and emit `wait_delete_modal` (`planned_tap=None`).
  - Added `"wait_delete_modal"` to `settling` in `produce_play` so the bounded wait does not consume `no_tap_streak`.
  - All fail-closed guards remain intact: mismatched preview card, expired `> 5.0 s` window, partial `スキルカード削除` header, wrong modal card name, wrong `+` suffix, wrong/missing P-point debit, missing confirmation prompt, or danger/jewel cues still fail closed (`stop_unverified_delete` / `GuardBlocked`).
- **Tests (`server/tests/agent/test_produce.py`):**
  - Added `test_stale_delete_pick_preview_after_confirm_delete_waits_for_modal_and_resumes` covering live-in-session stale preview → `wait_delete_modal` → confirmed `スキルカード削除` modal (`100P`, `ProduceGuard` `allow`), fail-closed negatives (wrong preview card, expired 5 s window, partial modal header, wrong modal card/`+`/debit/arrow/prompt, jewel danger cue), and post-`campaign_state.restore` resume.

## 4. Verification Results

- **Read-only Run #17 W5 replay (`/tmp/run17_agitato_w4_scene.json` + `/tmp/run17_agitato_w4_end.jpg`):**
  - Live-in-session (`pending_delete=("軌道修正+", "modal", ts)` + `consult_delete_request={"kind": "delete", "target": "軌道修正+", "price": 100}`): stale pre-modal preview → `wait_delete_modal` preserving `pending_delete`; subsequent `/tmp/run17_agitato_w4_scene.json` → `screen="setup_modal"`, `action="confirm_delete_payment"`, `delete="軌道修正+"`, `delete_cost=100`, `planned_tap.label="削除"`, `ProduceGuard.check_tap == "allow"`.
  - Post-`campaign_state.restore("20261227-014056-初-legend-葛城リーリヤ_Agitato_")`: `_recover_paid_delete_payment` + `_scout_live_scene` + isolated `produce_play(..., resume_campaign=..., dry_run="0", max_steps="1")` → verifies `軌道修正+` & `330 → 230` (`100P`), taps `削除`, `ProduceGuard.check_tap == "allow"`.
- **Targeted pytests:** `test_controller_recovery_chain.py`, `test_shop_journey.py`, `test_change_receipt.py`, `test_produce.py -k "delete"` — `18 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` clean; `git diff --check` clean.

## 5. Next Steps

- Integrate `t3/fix-paid-delete-resume-guard`, restart `gk-actions`, and resume Run #17 W5 via guarded `resume_campaign="20261227-014056-初-legend-葛城リーリヤ_Agitato_"`.
