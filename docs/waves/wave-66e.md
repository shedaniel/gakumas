# Wave 66E — Fresh-Scene Settle Retry & Resume Cache Invalidation for Road `選択` Choice Overlay

## Goal

Fix Idol Road Stage 24 (`葛城リーリヤ`) Turn 7 Action 2 (`至高のエンタメ+`) `選択` copy-overlay stall (`choice row does not match the expected hand`) in pure Python (`server/gk/agent/road.py` + tests + docs, zero Rust changes, zero hardcoded card names or coordinates) while preserving all fail-closed safety guards.

## Commit SHA

- `pending` (local commit on branch `t3/wave-66e-road-choice-t7-mismatch`; Rust modified: **No**)

## Root Cause

1. On Turn 7 Action 2 (`至高のエンタメ+`), `/media/gakumas/data/road/traces/葛城リーリヤ-24-1798521416.jsonl` + `.state.json` and `journalctl` (`14:26:46.984` `copy: 夏夜に咲く思い出+ (夏夜に咲く思い出+=563377, なし=558459)`) confirm `pre.hand` was `[至高のエンタメ+, 夏夜に咲く思い出+]`, so `road.pick_choice()` passed `k=0, count=1, expected_names=["夏夜に咲く思い出+"]`.
2. Replaying `battle_targets.choice_button(v, 0, 1, expected_names=["夏夜に咲く思い出+"])` on the settled saved scene `/tmp/road24_lilja_paused3_scene.json` **succeeds cleanly** and returns `夏夜に咲く思い出` at `[0.113, 0.3115, 0.1648, 0.0927]` (excluding both oversized background cards `至高のエンタメ` `[0.3667, 0.4729, 0.2667, 0.1688]` and `夏夜に咲く思い出` `[0.3667, 0.6906, 0.2667, 0.1677]`).
3. Live play failed twice in 83 ms (`14:26:49.409` → `14:26:49.492`) because:
   - `wait_ready()` caught the `選択` overlay on a transient/unsettled frame (`v.find("選択されていません")` matched before the choice tile settled), and `pick_choice()` called `battle_targets.choice_button()` **once** with zero fresh-scene settle retry (and zero diagnostic logging), immediately raising `Failed("choice row does not match the expected hand")`.
   - `road_clear()` caught the error (`resuming (1)`) and looped to `open_idol()` **without invalidating `r.tapped_at`**, so `open_idol()`'s `await r.scene()` returned the **exact same cached `View` 83 ms later** (far faster than a 337–411 ms perception round-trip), failing `pick_choice()` a second time outside `road_clear()`'s retry handler.

## Key Changes

- **`server/gk/agent/road.py`** (pure Python):
  - Extracted shared DRY `_is_choice_overlay(v)` reused across `wait_ready()`, `open_idol()`, and `_resolve_choice_button()`.
  - Extracted shared DRY `_resolve_choice_button(r, v, k, count, expected_names)` used in both `pick_choice()` branches: retries up to `_CHOICE_SETTLE_RETRIES = 3` fresh scenes while `_is_choice_overlay(v)` holds, advancing `r.tapped_at = max(r.tapped_at, time.time())` before each `await r.scene()` so perception captures a brand-new post-settle frame; logs concise mismatch diagnostics and fails closed (leaving `road_choices` unpopped) if still unmatched or if the overlay closes.
  - Invalidated `r.tapped_at` in `road_clear()`'s `except (Failed, Exception)` resume path so `open_idol()` always fetches a fresh scene on recovery.
- **`server/tests/agent/test_battle_targets.py`**:
  - Added saved-scene replay test for `/tmp/road24_lilja_paused3_scene.json` (plus inline fixture) and end-to-end `road.pick_choice()` transient settle-retry test verifying `r.tapped_at` advancement and tile + `決定` taps.
  - Added negative fail-closed tests for persistent mismatch across all retries and mid-retry overlay disappearance.

## Verification

- Saved scene replays:
  - `/tmp/road24_lilja_paused_scene.json` (T2 `["無自覚チャーム+"]`, `index=0`) -> `無自覚チャーム` at `[0.113, 0.3115, 0.1648, 0.0927]`
  - `/tmp/road24_lilja_paused2_scene.json` (T6 `["深呼吸", "シュプレヒコール+"]`, `index=1`) -> `シュプレヒコール` at `[0.113, 0.3104, 0.1648, 0.0938]`
  - `/tmp/road24_lilja_paused3_scene.json` (T7 action 2 `["夏夜に咲く思い出+"]`, `index=0`) -> `夏夜に咲く思い出` at `[0.113, 0.3115, 0.1648, 0.0927]`
- `pytest server/tests/agent/test_battle_targets.py server/tests/agent/test_road.py -k "choice or battle_targets or statuses" -q`: `21 passed`
- `pytest server/tests/agent/test_battle_targets.py -q`: `15 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

Deploy Wave 66E to `gk-actions.service` and resume Idol Road Stage 24 (`葛城リーリヤ`).
