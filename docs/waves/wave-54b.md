# Wave 54B — Fix `complete_drink_bar` outline-masked Sobel match after `使う` (Run #14 W14 `Da.レッスン` SP)

## 1. Goal

Fix the Live Run #14 W14 `Da.レッスン` (SP) Turn-1 stop where `road.reconcile_drink` raised `厳選初星マキアート: unresolved inventory after 使う` even though the drink was consumed in-game (slot 0 held `フレッシュビネガー`, slots 1–2 were empty cups, and the active drink buff was on the left HUD). Keep all fail-closed safety guards intact, use zero hardcoded pixel coordinates or drink/card names, and verify read-only resume of the paused W14 Turn-1 battle screen.

## 2. Commit

- Branch: `t3/fix-drink-use-inventory-check` (local commit; not pushed)
- Rust modified: **No** (`server/gk/agent/road.py` only)

## 3. Root Cause & Key Changes

- **Root Cause:** On W14 T1 (`20261226-092325-初-legend-葛城リーリヤ_Agitato_`, `hud-006.png`..`hud-008.png` captured after tapping `使う`), `read_battle_drinks(frame, held_row=True)` cleanly read `[(0, 'フレッシュビネガー', (46, 900))]`, and slot 2 (`x=174`) matched `empty-drink.png` strongly (`edge = 0.687–0.820`). However, the idol's bright white hoodie and dark diagonal sleeve seam passed directly behind the translucent white empty-cup outline at slot 1 (`x=110`). Because `empty-drink.png` is a sparse outline (~70% flat background), unmasked Sobel `TM_CCOEFF_NORMED` included the hoodie seam gradients in the denominator, dropping slot 1's `edge` score to `0.4488`, `0.4342`, `0.4391` — `0.0012–0.0158` below the `0.45` threshold (`raw = 0.170–0.352 < 0.66`). As a result `complete_drink_bar(frame, icons)` returned `False` on all 3 `reconcile_drink` retries (the same failure also occurred on pre-use `hud-001.png` slot 2 at `edge = 0.449`).
- **`server/gk/agent/road.py` (`complete_drink_bar`):**
  - Added outline-masked Sobel correlation `edge_masked` using `tmask = (np.hypot(tx, ty) > np.percentile(tmag, 70)).astype(np.uint8)` (top 30% cup-outline gradient pixels of `empty-drink.png`), sanitizing non-finite values to `-1.0`, and combined it into `scores = np.maximum(np.maximum(raw - 0.66, edge - 0.45), edge_masked - 0.52)`.
  - Preserves all fail-closed geometry checks (exact 3 slots, `abs(y - bag[1]) <= _DRINK_SEARCH_DY`, leftward compaction, uniform spacing).
  - Corpus separation: all 28 zukan drink icons max `edge_masked = 0.3430`; 100 recent live `hud-*.png` non-slot backgrounds max `0.4589` (`0` frames `>= 0.50`); Run #14 W14 failing empty cups score `0.578–0.666` (`hud-001`: `0.645`, `hud-006`: `0.632`, `hud-007`: `0.581`, `hud-008`: `0.578`, `/tmp/run14_agitato_w13_end.jpg`: `0.666`).
- **`server/tests/agent/test_drink_recovery.py`:**
  - Added `test_complete_drink_bar_masked_edge_handles_seam_and_stays_fail_closed` covering synthetic bright-hoodie + diagonal-seam empty cup, cupless seam rejection, unconsumed 2nd drink rejection, omitted slot-0 rejection, end-to-end `reconcile_drink` pass/fail-closed checks, and archived Run #14 W14 (`hud-001`, `hud-005`, `hud-006..008`) verification.

## 4. Verification

- **Read-only live resume verification** (`/tmp/run14_agitato_w13_scene.json` + `/media/gakumas/data`, zero game taps):
  - `inspect_produce_screen(view)` → `kind='lesson_or_exam'`, `lesson_clear_target=280.0`, `battle_turns_left=8`, `dangerous=False`; `_parse_battle_mode(view, state)` → `(True, 280.0, None)`.
  - `produce._resume_stopped_lesson(data_dir, state, "20261226-092325-初-legend-葛城リーリヤ_Agitato_")` → `True`: restores `week=14`, `drinks=[]` (`resume_evidence['drinks']='await_battle_read'`), `resume_lesson={'kind':'lesson','stat':'da','sp':True,'lesson_limit_up':90,'verified_intro':True}`.
  - Note: this is a lesson (`last_battle_spec['kind']=='lesson'`), so `resume_lesson="20261226-092325-初-legend-葛城リーリヤ_Agitato_"` is the proper resume path (`exam_resume` is exam-only); no `campaign_state` or `exam_resume` changes needed.
- **Unit tests:** `pytest server/tests/agent/test_drink_recovery.py server/tests/agent/test_road_drink_targets.py server/tests/agent/test_battle_inventory_live.py server/tests/agent/test_final_reconciliation.py` + `test_road.py -k drink` (all passing).
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` clean; `git diff --check` clean.

## 5. Next Steps

- Integrate `t3/fix-drink-use-inventory-check` and resume Live Run #14 W14 `Da.レッスン` (SP) via `resume_lesson="20261226-092325-初-legend-葛城リーリヤ_Agitato_"`.
