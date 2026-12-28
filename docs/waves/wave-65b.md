# Wave 65B — Fix `Pドリンク所持上限` (`select_overflow_drink`) post-tap settle & frame gate (Run #24 W12)

## 1. Goal

Fix the Live Run #24 (`20261228-231900-初-legend-葛城リーリヤ_Agitato_`) W12 `drink_pick` (`Pドリンク所持上限`) Steps 152–155 1-step oscillation loop (`Repeated plan for 「初星スペシャル青汁」`) in pure Python (no Rust edits, no `gk-perception.service` restart required).

## 2. Commit SHA

- Branch: `t3/wave-65b-drink-overflow-toggle-state` (local commit — see git log)
- Rust modified: `No`
- `gk-perception.service` restart required: `No` (only `gk-actions.service` needs restart)

## 3. Root Cause

Evidence frames `scene-240.jpg` → `scene-243.jpg` and `events.jsonl` (seqs 1979–1997) proved:

1. **`select_overflow_drink` used `SETTLE_FAST_S = 0.12s`:** `"select_overflow_drink"` was missing from `_MODERATE_SETTLE_ACTIONS` in `server/gk/agent/produce.py`, so `_post_tap_settle_s()` returned `SETTLE_FAST_S = 0.12s` (`<= actions.MIN_SETTLE_AFTER_TAP`). `Run._scene()` skipped its local frame-change wait and immediately sent `request_read(settled_locally=True)`.
2. **Pre-toggle capture mid-sparkle caused off→on→off oscillation:** `gk-perception` grabbed `scene-241.jpg` (`+0.184s`), `scene-242.jpg` (`+0.223s`), and `scene-243.jpg` (`+0.195s`) while the white tap-burst sparkle was still centered on row 1's checkbox (`[0.8749, 0.5797]`, thumbnail diff vs `scene-240.jpg` only `0.130`), before the game flipped row 1 to unchecked and updated `あと0個選択` → `あと1個選択` (`残す` primary → dim, thumbnail diff `1.438`). Because a checkbox tap is non-idempotent, Steps 152–154 toggled `初星スペシャル青汁` off → on → off and tripped the 1-step loop guard on Step 155; the final uncheck completed right after Step 155 stopped (`/tmp/run24_agitato_paused5.jpg`), while `/tmp/run24_agitato_paused5_scene.json` still held `scene-243.jpg` under `ACTIVE_PASSIVE_GRACE` (`10.0s`) / `CHANGED` (`2.5`).

## 4. Key Changes

- `server/gk/agent/produce.py`:
  - Added `"select_overflow_drink"` to `_MODERATE_SETTLE_ACTIONS` so non-idempotent overflow checkbox toggles enforce `SETTLE_MODERATE_S = 0.45s` (matching `confirm_overflow` and `select_rental_card`).
  - Extracted pure helper `_wants_post_tap_frame_gate(screen, rec, *, dry_run=False, drag_to=None)` and enabled post-tap `_wait_frame_change_or_settle(..., max_wait_s=FRAME_GATE_POST_TAP_MAX_S, post_tap=True)` for `drink_pick` / `select_overflow_drink`: mid-sparkle frames (`diff = 0.130 < 0.5`) keep polling until the toggled row (`diff = 1.438 >= 0.5`) appears and settles before requesting OCR.
  - Zero hardcoded coordinates or drink names; all fail-closed `remaining_select` and `ProduceGuard` checks preserved.
- `server/tests/agent/test_produce.py`:
  - Added `test_wave65b_overflow_toggle_settle_and_frame_gate` and `test_wave65b_overflow_remaining_select_fail_closed_and_resume_select`.

## 5. Verification Results

- **Isolated `tmp_path` Run #24 `resume_campaign` replay** (`20261228-231900-初-legend-葛城リーリヤ_Agitato_` on `/tmp/run24_agitato_paused5.jpg` with fresh `あと1個選択` / dim `残す` scene and simulated pre-toggle post-tap poll):
  - `TAP 1: ('パワフル漢方ドリンク', (0.8748859999999998, 0.40625), 'toggle P-drink overflow row for ranked inventory')`
  - Post-tap frame gate polled past the pre-toggle frame (`POST_TAP1_POLLS: 4`).
  - `TAP 2: ('残す', (0.5009, 0.90625), 'confirm P-drink overflow (残す)')`
- **Targeted pytest:** `server/tests/agent/test_produce.py -k "drink_pick or overflow or action_aware_settle" -q` — `16 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 6. Next Steps

- Restart `gk-actions.service` (no Rust rebuild, no `gk-perception.service` restart needed) and resume Run #24 via `resume_campaign="20261228-231900-初-legend-葛城リーリヤ_Agitato_"`.
