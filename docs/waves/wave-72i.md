# Wave 72I: Fix transient unverified lift title OCR (`えいえいおーも`)

## Goal
Diagnose and fix `CardReadMismatch: unverified card title for えいえいおー+: 'えいえいおーも'` on Speedrun Idol #1 (`花海咲季【Agitato】`) W7 `Da.レッスン` Turn 1/8 (`20261230-124445-初-legend-花海咲季_Agitato_`), while staying strictly fail-closed on wrong cards, `+` vs non-`+` upgrade mismatches, turn changes, and misaligned slots.

## Commit SHA
`pending` (recorded locally on branch `t3/wave-72i-lift-unverified-ocr`)

## Root Cause
1. In `server/gk/agent/road.py`, `select_card()` polled `r.frame()` every 50 ms after tapping a card and fired a **single** title-crop OCR call on the very first frame where `battle_targets.tooltip(f)` appeared. On a transient tooltip pop-in/fade frame, PP-OCR misread the trailing `+` of `えいえいおー+` as `も` (`'えいえいおーも'`). `lift_verdict()` rightly returned `"unknown"` (fail-closed on `+` mismatch), and `select_card()` slept the remaining `TAP_GAP` (`0.20s`) and returned `("unknown", "えいえいおーも")` without re-reading a settled frame — even though the settled frame captured 0.4 s later (`花海咲季【Agitato】-produce-lesson-1798634889.lift-1798634890902348639.{jpg,json}`) and `/tmp/speedrun_paused6.{jpg,json}` both read `"えいえいおー+"` cleanly at `score=0.978` / `0.977`.
2. In `_checked_selection()`, the fallback recovery `if fresh.get("turns_left") == hud.get("turns_left") and recovered_lift_x(...)` could be bypassed if `read_hud()` returned `turns_left=None` on a zoomed turn-crop mismatch even when the full-frame `view` unambiguously showed `残りターン数 8`, and `recovered_lift_x()` could miss an exact full-frame tooltip title match (`_card_titles_match`) whenever `SELEC` OCR was dropped and the hand-strip OCR was truncated (`"えいえいお"`).

## Key Changes
- **`server/gk/agent/road.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names):
  - Extracted DRY `_read_lift_tooltip_title(r, frame, panel, timeout)` and added a single bounded settle re-read inside `select_card()` when `panel is not None` and `verdict == "unknown"` with remaining `LIFT_WAIT` budget (`await nap(r, min(0.15, remaining * 0.4))`, overlapping `TAP_GAP`). Re-evaluates under the exact same fail-closed `lift_verdict()` (zero extra latency on `"ok"`/`"wrong"` happy path; never loosens `+` vs non-`+` or wrong-card checks).
  - Added fail-closed `_turns_left_matches(fresh, view, expected)` in `_checked_selection()`, which never overrides an explicit conflicting `fresh["turns_left"]` and corroborates from top-HUD `残りターン数 <N>` in `view` only when `fresh["turns_left"] is None`.
  - Extended `recovered_lift_x()` so that an exact full-frame tooltip title (`_card_titles_match(titles[0], meant)`) paired with a unique, slot-aligned HSV `selected_card` marker (`abs(x - meant_slot_x) < 0.20 * w`) recovers cleanly even when `SELECT` OCR is absent and the hand-strip label is truncated, while keeping noisy tooltip titles gated on `strip` + similarity margin and rejecting all `+` mismatches, wrong cards, and misaligned markers.
- **`server/tests/agent/test_lift_similarity.py`**:
  - Added `test_wave72i_select_card_settle_reread_and_fail_closed` (transient `'えいえいおーも'` → `'えいえいおー+'` recovery, single-call happy path, and fail-closed negatives for unupgraded `'えいえいおー'`, wrong card `'励まし'`, and persistent noise).
  - Added `test_wave72i_checked_selection_and_saved_lift_replay` (embedded + direct on-disk read-only replay of `lift-1798634890902348639.{jpg,json}` and `/tmp/speedrun_paused6.{jpg,json}`, `_turns_left_matches` corroboration + conflict rejection, `SELEC`-dropped/truncated-strip exact-tooltip recovery, and fail-closed negatives for `+` mismatch, wrong card, and misaligned marker).

## Verification / CRN Results
- `pytest server/tests/agent/test_lift_similarity.py server/tests/agent/test_card_read_recovery.py -q`: `18 passed, 4 skipped`.
- `pytest server/tests/agent/test_road.py -k "checked_selection or lift_verdict or recovered_lift_x or wave72e or wave72f or lift_preview" -q`: `10 passed, 2 skipped`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-72i-lift-unverified-ocr` into `main` and resume the live run through the guarded controller.
