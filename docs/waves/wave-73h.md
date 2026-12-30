# Wave 73H — Fix stale `exam_ranking` advance across title interruption / resume

## 1. Goal

Root-cause and fix Speedrun Idol #5 (`十王星南【赤裸々】`) W10 Midterm `exam_ranking` pause (`step 24: stopped safely: screen=exam_ranking had no planned tap 10 times`) after the 05:00 JST daily reset kicked the game to title and `produce-play` resumed via `プロデュース再開`.

## 2. Commit SHA

`pending` (branch `t3/wave-73h-exam-ranking-garbled-next`)

## 3. Root Cause & Key Changes

- **Evidence:** `/tmp/speedrun_paused33.{jpg,json}`, `/media/gakumas/data/produce/runs/20261230-200747-初-legend-十王星南_赤裸々_.jsonl` (steps 1–24).
- **Root cause:** Step 1 tapped `次へ` on W10 `exam_ranking` (`advance_exam_ranking`) right as the 05:00 JST daily reset interrupted the session (step 4 `recover_title_interruption` → step 5 `lobby` → step 7 `setup_modal` `プロデュース再開`). Because the server never committed step 1's `次へ`, resuming returned to the same W10 `exam_ranking` screen at step 15. `_ranking_advanced(state)` in `server/gk/agent/produce.py` only broke its reverse history scan on `screen == "lesson_or_exam"` or `week != state.week`, so it scanned back past `setup_modal`, `lobby`, and `recover_title_interruption` to step 1 and returned `True`, causing `_scout_live_scene()` to emit `wait_exam_transition ("already advanced this exam ranking")` with `planned_tap=None` for 10 consecutive steps (steps 15–24). (Wave 73G `62e1a719` + `road.ranking_next_button()` already handle mid-row `ログ` and `"7"`-OCR'd primary `次へ` once `_ranking_advanced()` stops falsely returning `True`.)
- **Changes (pure Python, zero Rust changes, zero hardcoded names/coords, zero conflict with Wave 73G `final_retry.py`):**
  - `server/gk/agent/produce.py`:
    - Updated `_ranking_advanced(state)` to return `False` on any intervening event with `screen not in ("exam_ranking", "unknown")` (covering `lesson_or_exam`, `lobby`, `setup_modal`, etc.) or `action == "recover_title_interruption"`, while preserving the lingering-frame guard across `exam_ranking` and plain `unknown` transition frames.
  - `server/tests/agent/test_produce_sequences.py`:
    - Added `test_wave73h_ranking_advanced_clears_on_interruption_and_resume` (`recover_title_interruption`, `lobby`, `setup_modal` in both `history` and `prior_history`), `test_wave73h_ranking_advanced_fail_closed_on_lingering_frames` (`advance_exam_ranking`, `keep_final`, plain `unknown` transitions, unrelated `retry_final`, week change), and `tmp_path`-isolated `test_wave73h_paused33_daily_reset_resume_replay` verifying `_scout_live_scene()` plans the primary `次へ` button (`ProduceGuard().check_tap() == "allow"`) and still waits on an immediate lingering frame after advancing.

## 4. Verification

- `test_produce_sequences.py` + `test_final_retry.py`: all passed.
- Saved-frame replay against `/tmp/speedrun_paused33.{jpg,json}` and full 24-step JSONL `prior_history`: `_scout_live_scene()` plans `advance_exam_ranking` at `[0.5, 0.88545]` with `ProduceGuard().check_tap() == "allow"`.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Critic review and push to `origin/main` while live speedrun resumes W10 → Idols #6–#9.
