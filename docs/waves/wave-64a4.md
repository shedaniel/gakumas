# Wave 64A-4: Pure-Python Battle Polling, `items_verified`, Status Interval & Animated-Transition Stillness Gate

## 1. Goal

Cut `7.0–9.5 minutes` of pure-Python battle and transition latency identified in Run #23 profiling (Research Track D) without modifying any Rust code, weakening any guard, or adding hardcoded coordinates/names:

1. Use cropped `r.frame(part=...)` polling with slightly coarser poll cadence in `road.py` (`skip_changes`: `0.12s`, `_wait_hand_still`: `0.10s`) while preserving exact pixel-diff thresholds and graceful fallback for mock runners without `part=`.
2. Wire `state.battle_items_verified` in `produce.py` so `battle_spec["items_verified"] = True` activates Wave 62A-3's `skip_items` path (still protected by `Pアイテム(N)` badge cross-check) after a verified full `Pアイテム` scan and fails closed on any P-item acquisition, `pitem_popup`, or Midterm exam completion.
3. Raise `status_check_due` periodic check `interval` from `6 → 8` turns when all HUD scalars match and stage rules have no `partial` gaps (keeping Turn 1, stage events, drift, misplays, and `partial`/unverified `interval=4` untouched).
4. Add an animated-transition stillness gate (`require_still=True` in `_wait_frame_change_or_settle()`, activated when `attempts >= 2` on `_FRAME_GATED_UNKNOWN_WAIT_KINDS`) requiring 2 consecutive still non-blank frames (`diff < 0.5`) up to a bounded `2.50s` cap before always falling through to full `r.scene()` + `guard.classify(view)`.

## 2. Commit SHA

`pending` (branch `t3/wave-64a4-battle-crop-and-stillness`)

## 3. Key Changes

- **`server/gk/agent/road.py`:**
  - Added `SKIP_CHANGES_POLL_S = 0.12` and `HAND_STILL_POLL_S = 0.10`; updated `skip_changes()` (with `poll: float = SKIP_CHANGES_POLL_S`) and `_wait_hand_still()` (`poll: float = HAND_STILL_POLL_S`, IEEE-754-safe `hold - 1e-9` comparison) to poll cropped sub-regions via `_frame_part()` with defensive non-`ndarray` and `TypeError` fallback to full `r.frame()`.
  - Raised `status_check_due()` periodic `interval` from `6 → 8` when `scalars_verified and not partial` (keeping `interval = 4` otherwise, plus immediate reads on event/drift/misplay turns).
  - Recorded `piles["items_scanned"]` in `read_piles()` and exposed `"items_skipped"` / `"items_scanned"` in `r.battle_result`.
- **`server/gk/agent/produce.py`:**
  - Added `battle_items_verified: bool = False` to `ProduceState` (persisted in `to_dict()` / restored in `from_dict()` after `items` restoration, defaulting `False` on older checkpoints).
  - Passed `battle_spec["items_verified"] = True` in `_run_battle_handoff()` only when `state.battle_items_verified and known_items`; promoted `state.battle_items_verified = True` only after a live battle completes a full `Pアイテム` tab scan (`items_scanned=True` and `not items_skipped`), preserved it across skipped scans, and invalidated (`False`) on `add_item()`, `apply_idol()` item changes, any `pitem_popup`, and Midterm exam completion (where signature P-items can upgrade to `+` without changing `Pアイテム(N)`).
  - Added `FRAME_GATE_STILL_MAX_S = 2.50`, `FRAME_GATE_STILL_CONSECUTIVE = 2`, and `require_still: bool = False` to `_wait_frame_change_or_settle()`, wired on `_FRAME_GATED_UNKNOWN_WAIT_KINDS` when `attempts >= 2` in `produce_play()`. Preserves all retry limits and leaves `unknown screen` (4 retries) untouched.
- **Tests:**
  - Added unit tests in `server/tests/agent/test_road_battle_latency.py` (cropped `r.frame(part=...)` polling + mock fallback in `skip_changes` / `_wait_hand_still`, and `status_check_due` `interval=8`) and `server/tests/agent/test_produce_latency.py` (`battle_items_verified` lifecycle + fail-closed invalidation, and `require_still=True` animated-transition stillness gate).
  - Updated periodic interval assertions in `server/tests/agent/test_speed.py` and `server/tests/agent/test_road.py`.

## 4. Verification / CRN Results

- Targeted pytest (`test_road_battle_latency.py`, `test_produce_latency.py`, `test_speed.py`): **`44 passed`** (`21.54s`).
- `test_road.py -k status_check_due`: **`1 passed`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Pure Python — zero Rust changes, zero hardcoded coordinates/names.

## 5. Next Steps

- Run Critic review and verify live produce run wall-clock savings (expected `-7.0 to -9.5m` across battle polling, `Pアイテム` tab skips, fewer periodic status reads, and stillness-gated animated transitions).
