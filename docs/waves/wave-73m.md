# Wave 73M — Fix `event_choice` trailing ellipsis OCR jitter

## Goal

Fix the live `event_choice` pause during Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`, W13 `おでかけ`) where `produce-play` previewed choice 0 (`安心しました`) and choice 1 (`月村さんとは……`) and then stopped safely with `step 25: stopped safely: screen=event_choice had no planned tap 4 times` (`Event or selection changed unexpectedly`).

## Commit SHA

- `pending` (branch `t3/wave-73m-event-choice-w13`; pure Python, zero Rust changes, zero edits to `_overflow_plan`)

## Root Cause

- Run JSONL: `/media/gakumas/data/produce/runs/20261230-221058-初-legend-秦谷美鈴_ENDLESS_DANCE_.jsonl` (steps 20–25)
- Saved frame/scene: `/tmp/speedrun_paused38.{jpg,json}`
- At step 20, choice 1's unselected pill OCR'd as `月村さんとは……` (with a Japanese double horizontal ellipsis `……`, `U+2026 U+2026`).
- After tapping choice 1 to preview it, the orange-highlighted button (white text + right-edge `>>` chevron) caused PP-OCR to drop or garble the trailing ellipsis across steps 22–25:
  - Step 22: `月村さんとは` (2 chars dropped)
  - Step 23: `月村さんとは•` (`U+2022` bullet)
  - Steps 24–25: `月村さんとは·` (`U+00B7` middle dot)
- `produce._converge_choice_icon_prefix()` (called by `_stabilize_event_review()`) and `terminal._event_choice_labels_equivalent()` only stripped trailing confirm-chevron artifacts (` +`, ` >>`) and tolerated at most 1-char trailing truncation, so the 2-char ellipsis drop/substitution failed label merge in Rust `produce_event_decision` with `Event or selection changed unexpectedly` (`wait_event_effects`, `planned_tap=None`).

## Key Changes

- [ocr_norm.py](file:///server/gk/agent/ocr_norm.py):
  - Added shared `strip_trailing_choice_ellipsis(text)` stripping trailing ellipsis/dot OCR jitter (`[…‥⋯・･·•.．]+`, with optional preceding whitespace) only when at least 2 non-whitespace characters remain (preserving standalone `……`/`...`, 1-char stems `A.`/`1.`, `?`/`!`, upgrade/sign suffixes `+`/`-`, and semantic text).
  - Added shared `strip_trailing_choice_artifacts(text)` composing `strip_trailing_choice_chevron` then `strip_trailing_choice_ellipsis`.
- [produce.py](file:///server/gk/agent/produce.py):
  - Updated `_converge_choice_icon_prefix()` to call `ocr_norm.strip_trailing_choice_artifacts()` instead of only `strip_trailing_choice_chevron()`.
- [terminal.py](file:///server/gk/agent/terminal.py):
  - Updated `_event_choice_labels_equivalent()` to call `ocr_norm.strip_trailing_choice_artifacts()` instead of only `strip_trailing_choice_chevron()`.
- [test_terminal.py](file:///server/tests/agent/test_terminal.py):
  - Added `test_wave73m_strip_trailing_choice_ellipsis_and_equivalence()` (unit + symmetry + fail-closed negatives) and `test_wave73m_event_choice_trailing_ellipsis_replay_and_fail_closed()` (`tmp_path`-isolated saved-frame replay of all 3 incident OCR variants + `ProduceGuard == allow` + 3 fail-closed negatives).

## Verification

- **Live saved-frame replay (`/tmp/speedrun_paused38.{jpg,json}` + `campaign_state.restore`):**
  - Restored W13 `秦谷美鈴【ENDLESS DANCE】` (`ロジック`, `expected_id="20261230-221058-初-legend-秦谷美鈴_ENDLESS_DANCE_"`).
  - Replaying with step-21 prior review converges choice 1 (`月村さんとは·` → `月村さんとは`), records choice 1's tooltip preview, and plans `preview_choice` on choice 2 (`どんなことを? @ [0.50005, 0.70415]`), with `ProduceGuard().check_tap(...)["decision"] == "allow"`.
- **Targeted pytest suite:** `server/tests/agent/test_event_review.py` + `server/tests/agent/test_terminal.py` + `server/tests/agent/test_ocr_norm.py` + `server/tests/agent/test_produce.py -k "event_choice or stabilize_event_review"`.
- **Static checks:** `python3 tools/check_policy_tags.py` and `git diff --check`.

## Next Steps

- Resume Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`) from W13 `おでかけ` via the guarded controller.
