# Wave 61B — Enable `evaluate_choices()` search for pile drinks in `road.py`

## Goal

Fix `start_choice()` / `decide_choice()` and the live drink play path in `server/gk/agent/road.py` skipping `search.evaluate_choices()` for pile drinks (`初星黒酢`, `ほっと緑茶`), where root `search.evaluate()` splits a single turn budget across all legal actions and leaves pile-drink tutor targets under-sampled. Keep the fix pure Python, DRY, fail-closed, and free of hardcoded drink or card names.

## Commit SHA

`pending`

## Root Cause

1. **`start_choice()` & `decide_choice()` (`server/gk/agent/road.py`):** Both unconditionally short-circuited on `if a == sim.REST or sim.is_drink_action(a):`, skipping `search.evaluate_choices()` even when a drink action has non-empty `sim.choice_points(pre, a)` (`hand_pick` for `初星黒酢`, `hold_pick` for `ほっと緑茶`).
2. **`play_battle()` & `play_ranked_drink()` (`server/gk/agent/road.py`):** The `if sim.is_drink_action(a):` branch bypassed `start_choice()` / `decide_choice()` entirely and read `forced = getattr(stats, "choices", {}).get(a, ())` directly from the noisy root search.

## Key Changes

- **`server/gk/agent/road.py`:**
  - `start_choice()` and `decide_choice()`: Removed `or sim.is_drink_action(a)` and gated on `not sim.choice_points(pre, a)` (DRY across cards, pile drinks, non-pile drinks, and full-hand/empty-pile drinks; `sim.REST` still returns immediately).
  - `decide_choice()`: Added `"hand_pick": "tutor"` label mapping and logged the top-3 ranked drink choice candidates (name + value + rollout count) at `INFO` level.
  - `play_ranked_drink()`: Added optional `*, forced: tuple | None = None` parameter (defaulting to `stats.choices` for backward compatibility) so evaluated choices flow cleanly into `trial.play_drink()`, `_check_pile_drink_target()`, `use_drink()`, and `_pick_pile_drink_card()`.
  - `play_battle()`: Started `start_choice()` on the drink branch (settling safely on exceptions), passed `forced = await decide_choice(...)` into `play_ranked_drink(..., forced=forced)`, and recorded `choices` in `drink_row` traces when `m.s.chosen` is populated.
- **`server/tests/agent/test_road_drink_targets.py`:** Added unit tests verifying `start_choice()`/`decide_choice()` evaluate pile drinks in both exam (`objective="mean"`, `EXAM_ROLLOUTS`) and lesson (`objective="lesson"`, `SEMIFAST_ROLLOUTS`) modes, override stale root `forced` choices, log top-3 candidates at `INFO`, pass `forced` through `play_ranked_drink()` into `use_drink()`, and short-circuit non-pile drinks, empty-choice pile drinks (full 5-card hand), and `sim.REST` without calling `search.evaluate_choices()`.
- **Rust modified:** No (pure Python).

## Verification / CRN Results

- **Read-only Run #20 Att 1 Turn 1 replay (`葛城リーリヤ【Agitato】-produce-final-1798419010.config.json` & `.jsonl`, `drink:初星黒酢`, `objective="mean"`, `max_rollouts=EXAM_ROLLOUTS=256`, 18 pile candidates):**
  - `start_choice()` launched `evaluate_choices()` (`4,608` total rollouts across 18 candidates vs `12` rollouts in root `stats`).
  - `decide_choice()` logged at `INFO`:
    - `#1 大胆不敵+=5143 (n=2153)`
    - `#2 シュプレヒコール+=5082 (n=2153)`
    - `#3 スリリング+=4140 (n=38)`
    - (`#4 最高傑作=3947`, `#5 鳴り止まない拍手+=3869`, `#6 楽観的+=3582` under the current Sense heuristic rollout policy with `battle_utility`.)
- **Tests & Checks:**
  - `test_road_drink_targets.py`, `test_drink_recovery.py`, `test_speed.py`: `111 passed`.
  - `test_road.py -k "decide_choice or play_ranked_drink"`: `10 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps

- Ready for Critic review and integration into `main`.
