# Wave 73D — Fail-Closed `stop_idol_locked` Guard on `step1_idol`

## Goal

Diagnose Speedrun Idol #4 (`雨夜燕【理論武装して】`) stopping on `1.アイドル選択` (`stopped safely: screen=setup_wizard had no planned tap 4 times`, `/tmp/speedrun_paused29.{jpg,json}`, `20261230-190856-初-legend-雨夜燕_理論武装して_.jsonl`) and harden `step1_idol` so locked idols fail fast with an explicit diagnostic instead of tapping a disabled `次へ` button or emitting a generic `no planned tap` message.

## Commit SHA

`pending` (branch `t3/wave-73d-idol-locked-guard`)

## Root Cause

- The `1.アイドル選択` carousel scan worked as designed (`STEP1_IDOL_MAX_STEPS=180`): `produce-play` stepped 55 unique idols (59 taps) and **matched** `雨夜燕【理論武装して】` (`[理論武装して]'26祭 雨夜 燕`) on step 113 (`{"action": "setup_next", "step": "step1_idol"}`).
- Inspecting `/tmp/speedrun_paused29.jpg`, **`雨夜燕【理論武装して】` (and the adjacent `雨夜 燕` cards) has a padlock (`🔒`) overlay and `親愛度 0/37`** — `雨夜 燕` has not unlocked `定期公演『初』レジェンド` in-game yet.
- Because the selected idol is locked for this difficulty, `次へ` is disabled/dimmed (muted brown-orange): neither OCR nor `_next_pill()` (bright-orange HSV pill check) detected an enabled `次へ`, so `_anchored_tap()` cleared `planned_tap = None` and stopped after 4 polls with the generic `screen=setup_wizard had no planned tap 4 times` message.
- Additionally, `step1_idol` did not check `next_el.state in ("dim", "disabled")` before emitting `setup_next`, so if OCR did read a dimmed `次へ` box, it would attempt to tap a disabled button.

## Key Changes

- **`server/gk/agent/produce.py`**:
  - In `scout_scene()` under `step_tag == "step1_idol"`, after idol matching succeeds, check `next_el is not None and next_el.state in ("dim", "disabled")` and immediately return `{"action": "stop_idol_locked", "step": "step1_idol", ..., "reason": "next_button_disabled"}` with `planned_tap = None` (pure Python, zero Rust changes, zero hardcoded idol names or coordinates).
  - In `produce_play()`, handle `rec_action == "stop_idol_locked"` by stopping immediately with `stopped safely: requested idol 「...」 is locked on step1_idol (next_button_disabled; 次へ is disabled)`.
  - In `produce_play()`'s `NO_PLANNED_TAP_MAX_STREAK` handler, when `screen == "setup_wizard" and rec_action == "setup_next" and rec.get("step") == "step1_idol"`, emit the explicit diagnostic `stopped safely: requested idol 「...」 appears locked on step1_idol (enabled 次へ not detected <N> times)`.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave73d_step1_idol_locked_disabled_next_stops_safely` and `test_wave73d_step1_idol_locked_missing_next_stops_with_clear_message` covering `dim`/`disabled` `次へ`, `auto` idol, sustained missing/dimmed `次へ` (`paused29` shape), plus fail-closed negatives (stepping past a non-matching locked idol, unlocked `primary` `次へ`, and 1-frame transient missing `次へ` recovery).

## Verification / CRN Results

- Targeted pytest: `test_produce.py -k "step1_idol or wave73d"` (all passed).
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps

- Skip Legend-locked idols (such as `雨夜燕` at `親愛度 0/37`) during `初レジェンド` speedruns until unlocked in-game; `produce-play` is currently strictly `初レジェンド` (`difficulty="legend"` only).
