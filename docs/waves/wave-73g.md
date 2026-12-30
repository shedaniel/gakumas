# Wave 73G — Fix `exam_ranking` mid-row `ログ` match for `次へ` recovery

## Goal

Fix `stopped safely: screen=exam_ranking had no planned tap 4 times` on Idol #5 (`十王星南【赤裸々】`) W10 Midterm `exam_ranking` (`合格`, 2nd place `19,264pt`, `/tmp/speedrun_paused32.{jpg,json}`, `20261230-195451-初-legend-十王星南_赤裸々_.jsonl`).

## Commit SHA

Pending Critic review / merge (`t3/wave-73g-exam-ranking-next`).

## Root Cause

On `/tmp/speedrun_paused32_scene.json`, 1x remote OCR dropped the bright-orange `次へ` button and merged the player's `ログ` pill between the idol name and score (`"nd 十王星南 ログ 19,264pt"`). `final_retry._LOG_ROW` (`(?:^|\s|pt)ログ$`) and `_log_elements()` only matched `ログ` at the end of an element string, so `final_retry._log_elements(v)` returned `[]`. Because `produce._ranking_next()` requires `len(logs) == 1` as its layout anchor above `_next_pill()`, it returned `None` before running HSV orange-pill detection + 3x cropped OCR verification.

## Key Changes

- [server/gk/agent/final_retry.py](../../server/gk/agent/final_retry.py):
  - Updated `_LOG_ROW` from `(?:^|\s|pt)ログ$` to `(?:^|\s|pt)ログ(?=$|\s)` and added `_LOG_BEFORE_SCORE = re.compile(r"ログ[0-9]")` inside `_log_elements()` when `road.PT.search(nt)` holds, matching standalone, end-of-row, and mid-row `ログ` pills (spaced or spaceless before score) while staying strictly fail-closed against `ログイン`/`ログアウト`/`プログレス`/`バトルログ`.
  - Single-source-of-truth fix covering `produce._ranking_next()`, `final_retry._ranking()`, and `final_retry._primary_next_fallback()` (pure Python, zero Rust changes, zero hardcoded idol names or coordinates).
- [server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py):
  - Added `test_wave73g_mid_row_log_matches_exam_ranking_next_and_fail_closed` (positive mid-row/end-row/standalone `ログ` matches + 5 non-log word negatives + dialog/duplicate-log/bad-OCR/two-pill/overlap fail-closed negatives).
  - Added `test_wave73g_paused32_saved_frame_replay` (`tmp_path`-isolated `campaign_state.restore` + `/tmp/speedrun_paused32.{jpg,json}` replay verifying `_scout_live_scene` plans `次へ` at `[0.5, 0.8854]`, `ProduceGuard.check_tap == "allow"`, and `final_retry._ranking` verifies rank=2, `19,264pt`).

## Verification

- `GK_DATA=/media/gakumas/data GK_PY_SO=/home/shedaniel/.t3/projects/gakumas/target/release/libgk_py.so PYTHONPATH=server uv run --project /home/shedaniel/.t3/projects/gakumas/server --no-sync --with pytest python -m pytest server/tests/agent/test_produce.py -k "exam_ranking or ranking_next or wave73g" -q`
- `GK_DATA=/media/gakumas/data GK_PY_SO=/home/shedaniel/.t3/projects/gakumas/target/release/libgk_py.so PYTHONPATH=server uv run --project /home/shedaniel/.t3/projects/gakumas/server --no-sync --with pytest python -m pytest server/tests/agent/test_final_retry.py -q`
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## Next Steps

- Parent cherry-picks fix, restarts `gk-actions.service`, and resumes Sena W10→W18 → Idols #6–#9; independent Critic review before pushing to `origin/main`.
