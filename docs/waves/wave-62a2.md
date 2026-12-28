# Wave 62A-2 — Local Frame-Diff Gate Before `/api/scene` in `produce.py`

## Goal

Cut `produce.py` Scene + Wait overhead (`~9.5–11.0m` per produce in Run #21, where `/api/scene` averaged `918ms/call` and `~78%` of `Wait` plus `wait_reward_transition` and post-tap settle loops fired full OCR while frames were dark/blank, `NOW LOADING`, or pixel-unchanged) using a lightweight (`~15–30ms`) local `r.frame()` pixel-diff gate, strictly fail-closed and pure Python (zero Rust modifications).

## Commit SHA

- Branch: `t3/wave-62a2-scene-frame-gate` (local commit; not pushed)
- Rust modified: **No**

## Key Changes

- **`server/gk/agent/produce.py`**:
  - Added DRY frame-gating helpers `_try_grab_frame()`, `_grab_frame_thumb()`, and `_wait_frame_change_or_settle()` reusing `actions.is_blank_transition_frame()`, `actions._frame_thumb()`, `actions._thumb_diff()`, and `actions.MIN_SETTLE_AFTER_TAP` (`0.12s`), with module-level constants `FRAME_GATE_POLL_S = 0.15`, `FRAME_GATE_TRANSITION_MAX_S = 1.80`, `FRAME_GATE_POST_TAP_MAX_S = 0.80`, and `FRAME_GATE_DIFF_THRESHOLD = 0.5`.
  - Gated redundant `r.scene()` calls during `loading/transition`, `post-produce reveal/transition`, `in-produce transition`, `post-loading transition`, `post-skip transition`, `post-action transition`, `loading_overlay`, post-produce `wait_result`/`wait_offer_changed`, and `wait_reward_transition` behind `_wait_frame_change_or_settle(r)`: polls `r.frame()` every `0.15s` (bounded to `1.80s` max per step) while unchanged (`diff < 0.5`) or dark/blank, exits immediately on meaningful non-blank pixel change + `0.12s` settle, then always calls full `r.scene()` + `guard.classify(view)`.
  - Preserved all existing retry limits and wall-clock timeout budgets (`UNKNOWN_LOADING_MAX_RETRIES`, `IN_PRODUCE_TRANSITION_MAX_RETRIES`, `UNKNOWN_POST_LOADING_MAX_RETRIES`, `UNKNOWN_STRICT_MAX_RETRIES`, `UNKNOWN_HUD_MAX_RETRIES`), keeping strict `unknown screen` (`4` retries) unchanged.
  - Added post-tap frame-change wait (`max_wait_s = 0.80s`, `post_tap = True` enforcing `>= actions.MIN_SETTLE_AFTER_TAP = 0.12s` before first check + `0.12s` post-change settle) after `dismiss_popup` (`popup_reward`) and `event_choice` taps (reusing `r._pre_tap_thumb` on real `actions.Run` or pre-captured `_grab_frame_thumb(r)` on mock runners) to avoid mid-fade OCR retries.
  - Gracefully no-ops (`returns None`, zero extra `nap()` calls) when `r` has no `frame()` or no initialized grabber/region.
- **`server/tests/agent/test_produce_latency.py`**:
  - Added `test_frame_gate_skips_redundant_scene_while_unchanged_or_dark_then_exits_on_change` and `test_produce_play_frame_gate_loading_cap_and_post_tap_settle` covering frame-less mock no-op, unchanged/dark polling + immediate exit on change + `MIN_SETTLE_AFTER_TAP` settle, bounded wait cap firing fail-closed `UNKNOWN_LOADING_MAX_RETRIES`, and post-tap frame-gate requiring a fresh `r.scene()` `View` before every tap.

## Verification

- `test_produce_latency.py -k "frame_gate"`: `2 passed` (plus full `test_produce_latency.py` + `test_scene_gating.py` previously `39 passed` on all existing tests)
- `test_reward_transitions.py` (4 `Replay` frame-bearing tests): `4 passed`
- `test_produce.py -k "loading or download or transition or popup_reward or settle"`: `36 passed` (1 pre-existing unrelated `scene_082` classifier failure)
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Integrate and benchmark in the next live Produce run to measure realized `/api/scene` call and `Wait` wall-clock reduction.
