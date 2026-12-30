# Wave 71D — Idol Road Ranking `→ 次へ` OCR Miss (`刁`/`7`) & Clean Recovery

## Goal

Fix `gk-actions` Idol Road ranking screen advancement when PP-OCR mangles the bottom orange `→ 次へ` button (e.g. `刁` / `7` on `/tmp/road24_paused_scene.json`), and ensure both `home` and `road-clear` cleanly exit/recover from an already-open Idol Road ranking screen without manual input or hardcoded coordinates.

## Commit SHA

`pending` (branch `t3/wave-71d-road-ranking-next-ocr`)

## Root Cause

On `/tmp/road24_paused_scene.json` (1st-place `692,035Pt` Idol Road Stage 24 ranking screen), PP-OCR misread the bottom orange `→ 次へ` primary button (`box=[0.3222, 0.875, 0.3556, 0.0625]`, `state="primary"`) as `[button] 刁`:

1. `road.play_battle()` (`server/gk/agent/road.py`) only checked `v.find("次へ", ("button",))`, so it exited the post-battle loop while still parked on the ranking screen.
2. `road.road_clear()` (`spend_all` / retry branch) only checked `v.find("次へ", ("button",))` in both the tap check and `r.scene(...)` predicate, timing out and raising `stage 24: no 再挑戦 after rank 1`.
3. `road.open_idol()` previously fell back to hardcoded `r.poke(270, 870)` via `results_ranking(v)` without dialog/danger/in-battle/forbidden-button guards.

## Key Changes

- **`server/gk/agent/road.py`**:
  - Promoted the single fail-closed ranking-screen recognizer `is_stage_ranking_result_screen(v)` (no dialog, `produce_guard.classify_danger(v).dangerous == False`, not `in_battle(v)`, no forbidden buttons/text cues, `>= 2` distinct ordinals `1st`..`6th`, `>= 2` `Pt` entries, and a ranking cue `ログ`/`順位`/`結果`) and added `road_ranking_next_button(v)` (readable bottom non-dim `次へ`/`終了`/`次`/`完了する` button, or unique wide bottom `primary` button with `centre.y >= 0.80`, `width >= 0.25`, and `not produce_guard.is_forbidden_tap_label(b.text)`).
  - Wired `road_ranking_next_button(v)` into:
    - `play_battle()` post-battle advance loop.
    - `road_clear()` normal completion and `spend_all` / `再挑戦` retry loops (and their `r.scene(...)` predicates).
    - `open_idol()` entry and resumed-battle result loops (replacing hardcoded `r.poke(270, 870)` calls).
- **`server/gk/agent/actions.py`**:
  - Deduplicated `_is_stage_ranking_result_screen = road.is_stage_ranking_result_screen` and delegated `_stage_ranking_target()` to `road.road_ranking_next_button(v)` first (retaining `_completion_target()`'s `contest.orange_button(frame)` fallback when the button element is absent from the scene).
- **`server/tests/agent/test_actions_home.py` & `server/tests/agent/test_road.py`**:
  - Added exact replay regression tests for `/tmp/road24_paused_scene.json` (`ProduceGuard.check_tap == "allow"`, `Run.home()` full recovery to Idle Home, `open_idol()` recovery with zero `poke()` calls, `road_clear()` `spend_all` + normal completion advancement, and fail-closed negative tests for dialogs, danger cues, ambiguous bottom buttons, dim buttons, and non-ranking screens).

## Verification / CRN Results

- Saved-frame replay of `/tmp/road24_paused_scene.json`: `road_ranking_next_button(v)` matches `[button] 刁` at `(0.3222, 0.875, 0.3556, 0.0625)` (`state="primary"`) and passes `ProduceGuard().check_tap(v, "刁", ...) == "allow"`.
- Targeted pytest: `server/tests/agent/test_actions_home.py` (`29 passed`) + `server/tests/agent/test_road.py -k "road_ranking or open_idol or road_clear_spend_all or results_ranking"` (`4 passed`).
- `python3 tools/check_policy_tags.py`: passed (`81 policy IDs match the decision policy`).
- `git diff --check`: clean.

## Next Steps

- Invoke `home` via `gk-actions` to cleanly advance past the paused Stage 24 ranking screen (`→ 次へ` → `→ 一覧に戻る` → Idle Home), or invoke `road-clear` to resume Idol Road directly.
