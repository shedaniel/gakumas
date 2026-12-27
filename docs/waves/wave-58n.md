# Wave 58N — Settle `4.開始確認` Challenge P-Item Panel Transition Race (`step4_confirm`)

## 1. Goal

Fix the ~0.84s transition-frame race on `4.開始確認` (`step4_confirm`) in `server/gk/agent/produce.py` where `slot20.step4_empty_challenge_slots(...)` returning `None` on the first frame after `3.メモリー選択`'s loading overlay immediately hard-stopped with `stop_challenge_items_missing` instead of waiting a bounded number of settling frames for the Challenge P-item panel (`④合計 +90`) to render. Pure-Python only (zero Rust changes, zero hardcoded item/idol names or coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/settle-step4-challenge-panel`).

## 3. Root Cause & Key Changes

- **Root cause:** On `step4_confirm`, `scout_scene()` treated `empty_challenge is None` (panel not yet rendered/OCR'd on a transition frame) identically to `empty_challenge > 0` (explicitly observed `未設定` / `+0` slots), immediately returning `stop_challenge_items_missing` on frame 1.
- **`server/gk/agent/produce.py`:**
  - Added `STEP4_CHALLENGE_PANEL_MAX_WAITS = 4` and in-memory per-session counter `ProduceState._step4_challenge_panel_waits` (resets to `0` on any non-`setup_wizard` screen, any non-`step4_confirm` wizard step, insufficient AP, non-`legend` difficulty, or any non-`None` `empty_challenge` reading).
  - On `step4_confirm` (`difficulty == "legend"`): when `empty_challenge is None` and `_step4_challenge_panel_waits < STEP4_CHALLENGE_PANEL_MAX_WAITS`, increment the counter and emit `wait_step4_challenge_panel` (`planned_tap=None`); after 4 consecutive waits, fail closed with `stop_challenge_items_missing`.
  - Kept immediate fail-closed `stop_challenge_items_missing` when `empty_challenge is not None and empty_challenge > 0`.
  - Added `"wait_step4_challenge_panel"` to `settling` and `UNKNOWN_RETRY_SLEEP_S` nap handling in `produce_play()`.
- **`server/tests/agent/test_slot20.py` & `server/tests/agent/test_produce.py`:**
  - Added positive (`None` → settled `0` proceeds to `プロデュース開始` with `ProduceGuard` `allow`) and fail-closed negative (persistent `None` stops safely after 4 waits; `empty > 0` stops immediately with 0 waits; leaving `step4_confirm` resets the wait counter; end-to-end `produce_play` settle + fail-closed stop) regression unit tests.

## 4. Verification Results

- **Targeted pytests:**
  - `tests/agent/test_slot20*.py tests/agent/test_produce.py -k "step4 or challenge" -q`: **41 passed, 343 deselected**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate into `main` so live Legend produce runs ride through transient `3.メモリー選択` → `4.開始確認` transition frames without false `stop_challenge_items_missing` stops.
