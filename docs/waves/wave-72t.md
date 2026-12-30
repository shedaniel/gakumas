# Wave 72T: Fix transient `week_schedule` offer mismatch abort (`campaign offer changed during calculation`)

## Goal
Diagnose and fix `Failed: campaign offer changed during calculation` on Speedrun Idol #3 (`篠澤広【光景】`) W7 `week_schedule` (`stamina=13/27`, `P-points=510`, `stats={'vo': 472, 'da': 487, 'vi': 486}`, `/tmp/speedrun_paused19.{jpg,json}`, `20261230-163707-初-legend-篠澤広_光景_.jsonl`) while keeping all offer/input/balance/tap guards strictly fail-closed.

## Commit SHA
`pending` (amended on `t3/wave-72t-week-schedule-inputs` for Critic review & push; Stage 1 code-fix commit was `dd9f7175f8fbc301b347f9d6285ba31a0ec6c423`)

## Root Cause & Key Changes
1. **Un-debounced cached-key / tap mismatch in `terminal.scout()` ([terminal.py](../../server/gk/agent/terminal.py)):**
   - In `terminal.scout()`, `session["cache"]` is shared across replan attempts. During post-simulation fresh-screen verification, uncached input changes (`campaign inputs changed during calculation`) already had a 2-frame debounce (`input_changed_streak < 2`) before triggering a replan, and transient `wait_*` frames retried up to 6 times.
   - However, when `replan 0` cached `Key A`, `replan 1` cached `Key B`, and `replan 1`'s fresh-screen check momentarily flickered back to `Key A` (a cache hit in `session["cache"]` that disagreed with `before = [Key B]`) or jittered the planned tap on a single frame, the loop broke immediately and raised `Failed("campaign offer changed during calculation")` with zero debounce.
   - Extracted DRY `_same_planned_tap(report, checked)` and added a bounded 2-frame `offer_mismatch_streak` debounce inside the existing 6-attempt fresh-screen verification loop (`offer_mismatch_streak < 2 and attempt < 5`). Sustained offer, key, or planned-tap changes (`>= 2` consecutive frames) still abort fail-closed with `Failed("campaign offer changed during calculation")`.
2. **OCR variant gap in `_schedule_sp_view()` ([ocr_norm.py](../../server/gk/agent/ocr_norm.py), [produce.py](../../server/gk/agent/produce.py)):**
   - `_schedule_sp_view()` matched lesson labels with a strict regex `r"(?:Vo|Da|Vi)\.?レッスン"`, missing OCR punctuation/kana variants (`Da・レッスン`, `Da.レツスン`, `Da.レッス`) that `parse_week_status()` and `terminal._week_schedule_label_canonical()` already accept — causing SP badge detection to flip `sp=True`/`sp=False` across frames on SP-badged lesson tiles (like Hiro W7's `Da.レッスン` SP medallion).
   - Shared `WEEK_SCHEDULE_LESSON_LABEL_RE` in `server/gk/agent/ocr_norm.py` and reused it in both `terminal._week_schedule_label_canonical()` and `produce._schedule_sp_view()` (pure Python, zero Rust changes, zero hardcoded coordinates or idol names).

## Verification / Results
- `pytest server/tests/agent/test_terminal.py server/tests/agent/test_schedule_badges.py -k "not test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal" -q`: `49 passed, 1 skipped` (Note: `test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal` has a pre-existing live-data failure `ValueError: invalid produce config: invalid memory 12` unrelated to Wave 72T).
- `pytest server/tests/agent/test_produce.py -k "wave72t" -q`: `2 passed` (covering replan-0→replan-1 1-frame cached-key flicker recovery, sustained cached-key & planned-tap fail-closed negatives, `_schedule_sp_view` OCR variant matching, and isolated `tmp_path` replay of `/tmp/speedrun_paused19.{jpg,json}` + `20261230-163707-初-legend-篠澤広_光景_`).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps
- Critic review and push of `t3/wave-72t-week-schedule-inputs` by the main orchestrator.
