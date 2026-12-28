# Wave 61D: Trim safe non-Think UI poll & settle latency in `produce.py`

## 1. Goal

Trim pure UI/poll wait latency (`Wait 10.0–11.9m` + `Scene 11.4–11.9m` in Run #19 & Run #20) in `server/gk/agent/produce.py` without touching any decision/Eval logic or weakening any wall-clock timeout budget, double-tap guard, or safety settle.

## 2. Commit SHA

`pending` (branch `t3/wave-61d-trim-ui-wait`, local commit — not pushed)

## 3. Key Changes

1. **Trimmed non-Think poll sleeps while preserving full wall-clock timeout budgets (`server/gk/agent/produce.py`):**
   - `UNKNOWN_LOADING_RETRY_SLEEP_S`: `0.55s` → **`0.25s`** (`-0.30s/poll`).
     - Proportionally scaled `UNKNOWN_LOADING_MAX_RETRIES`: `85` → **`188`** (`188 × 0.25s = 47.0s >= 45.0s` sleep-only budget; `~113s` live wall-clock at `~0.60s/poll`).
     - Proportionally scaled `UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES`: `240` → **`528`** (`528 × 0.25s = 132.0s >= 130.0s` sleep-only budget; `~317s` live wall-clock).
   - `UNKNOWN_RETRY_SLEEP_S`: `0.45s` → **`0.20s`** (`-0.25s/poll`).
     - Proportionally scaled `IN_PRODUCE_TRANSITION_MAX_RETRIES`: `24` → **`54`** (`54 × 0.20s = 10.8s` sleep-only exact parity with `24 × 0.45s`; `~30s` live wall-clock).
     - Proportionally scaled `UNKNOWN_POST_LOADING_MAX_RETRIES`: `12` → **`27`** (`27 × 0.20s = 5.40s` sleep-only exact parity with `12 × 0.45s`; preserves `UNKNOWN_POST_LOADING_MIN_ELAPSED_S = 8.0s`).
     - `UNKNOWN_STRICT_MAX_RETRIES = 4` unchanged; `wait_setup_transition` and `wait_step4_challenge_panel` keep `SETTLE_MODERATE_S = 0.45s` (`UNKNOWN_HUD_MAX_RETRIES × 0.45s = 4.5s >= SETUP_NEXT_TRANSITION_WAIT_S`, `STEP4_CHALLENGE_PANEL_MAX_WAITS × 0.45s = 1.8s`).
   - `ANIMATION_SKIP_SLEEP_S`: `0.40s` → **`0.25s`** (`-0.15s/tap`).
2. **Trimmed lightweight post-tap settles & fixed `popup_reward` false-moderate settle (`server/gk/agent/produce.py`):**
   - `SETTLE_DIALOGUE_S`: `0.15s` → **`0.12s`** (`-0.03s` on `event_choice` `advance`/`skip`/`fast_forward`; matches `actions.MIN_SETTLE_AFTER_TAP = 0.12s`).
   - `SETTLE_FAST_S`: `0.18s` → **`0.12s`** (`-0.06s` on `dismiss_popup`, `wait_reward_transition`, `advance_result`, and 1st-tap previews; matches `actions.MIN_SETTLE_AFTER_TAP = 0.12s`).
   - `SETTLE_MODERATE_S = 0.45s`, `SETTLE_SETUP_TRANSITION_S = 0.85s`, `BENIGN_REPEAT_SETTLE_S = 0.90s`, and all `consult`/`training`/`memory`/`confirm_*` guards left untouched.
   - Updated `_post_tap_settle_s()` so `screen == "popup_reward"` with `action == "dismiss_popup"` (excluding `_SUPPLY_GIFT_CUES`, which keep `SETTLE_MODERATE_S`) returns `SETTLE_FAST_S` instead of falling through to `_MODERATE_SETTLE_LABELS` (which previously matched `"獲得"` in `"獲得Pポイント"` and `"チェンジ"` in card-change receipts, adding `0.33s` per popup).
3. **Estimated savings per run (Run #19 & Run #20 evidence):**
   - **Direct sleep-time reduction:**
     - Run #19 (`370` loading × `0.30s` + `188` in-produce/post-loading × `0.25s` + `135` `popup_reward` × `0.06s` + `~12` `獲得`/receipt popups × `0.27s` + `~20` dialogue × `0.03s`): **`~169.9s` (`~2.83m`)**.
     - Run #20 (`316` loading × `0.30s` + `150` in-produce/post-loading × `0.25s` + `111` `popup_reward` × `0.06s` + `~10` `獲得`/receipt popups × `0.27s` + `17` dialogue × `0.03s`): **`~142.2s` (`~2.37m`)**.
   - **Conservative wall-clock floor (accounting for fixed-duration multi-frame animations where faster polling trims tail overshoot by `0.5 × Δsleep` on multi-frame episodes and `1.0 × Δsleep` on 1-frame episodes):** Run #20 had `15/74` 1-frame loading episodes, `36/53` 1-frame in-produce episodes, and `12/19` 1-frame post-loading episodes → guaranteed **`~0.65–0.80m`** (`~39–48s`) wall-clock floor up to **`~2.4–2.8m`** total sleep-time reduction per run, with zero Eval impact.
4. **Tests (`server/tests/agent/test_produce.py`, `server/tests/agent/test_produce_latency.py`):**
   - Verified `SETTLE_DIALOGUE_S`/`SETTLE_FAST_S >= actions.MIN_SETTLE_AFTER_TAP`, preserved wall-clock timeout budgets (`>= 45.0s` loading, `>= 130.0s` post-produce MV, `>= 10.8s` in-produce transition, `>= 5.4s` post-loading sleep parity, `UNKNOWN_HUD_MAX_RETRIES * SETTLE_MODERATE_S >= SETUP_NEXT_TRANSITION_WAIT_S`, `STEP4_CHALLENGE_PANEL_MAX_WAITS * SETTLE_MODERATE_S >= 1.8s`, `UNKNOWN_STRICT_MAX_RETRIES == 4`, `UNKNOWN_POST_LOADING_MIN_ELAPSED_S >= 8.0s`), `popup_reward` `獲得Pポイント`/`にチェンジ` fast settle vs `活動支給`/`差し入れ` moderate settle, and DRY `max_steps` derived from retry constants.

## 4. Verification / CRN Results

- `pytest server/tests/agent/test_produce.py -k "loading or download or transition or popup_reward or settle" -q`: **`36 passed`** (1 pre-existing unrelated failure: `test_card_pick_support_toast_waits_for_reward_transition`, where `scene_082` classifies as `popup_reward` vs `card_pick`).
- `pytest server/tests/agent/test_produce_latency.py -q`: **`17 passed`**.
- `pytest server/tests/agent/test_reward_transitions.py -k "passive" -q`: **`16 passed`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.

## 5. Next Steps

- Review and integrate `t3/wave-61d-trim-ui-wait` into `main`, then verify measured `Wait`/`Scene` latency deltas on Run #21.
