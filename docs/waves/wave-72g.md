# Wave 72G: Fix battle status OCR lookalikes (`消費休力减少` → `消費体力減少`)

## Goal
Fix live pause `Failed: ブーストエキス: unresolved 消費体力減少 after 使う` (`unknown status 「消費休力减少」`, Speedrun Idol #1 W4 Da Lesson, `/tmp/speedrun_paused4.{jpg,json}`, run `20261230-121021-初-legend-花海咲季_Agitato_`), normalize battle status OCR lookalikes/simplified-Chinese kanji DRY-ly across all matching battle status titles while staying fail-closed on unrelated status text, and verify `resume_lesson` cleanly resumes Turn 2 on `/tmp/speedrun_paused4.{jpg,json}`.

## Commit SHA
`pending` (recorded locally on branch `t3/wave-72g-status-ocr-stamina-reduce`)

## Root Cause
1. In `server/gk/agent/road.py`, `STATUS_ALIASES` only mapped `{"絕好調": "絶好調"}` and was applied in two duplicated loops inside `_status_title_key()` and `parse_statuses()`.
2. During Turn 1 status popup scanning on W4 Da Lesson (`花海咲季【Agitato】`), PP-OCR misread `消費体力減少` as `消費休力减少` (`体` → `休`, `減` → simplified `减`). Because `STATUS_ALIASES` did not normalize `休力` → `体力` or `减` → `減`, `parse_statuses()` emitted `?消費休力减少` (logged as `unknown status 「消費休力减少」`) instead of matching `消費体力減少`, leaving the mirror out of sync with the live `消費体力減少` turns (`expected=6`, `observed=7ターン` after drinking `ブーストエキス`).

## Key Changes
- **`server/gk/agent/road.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or idol/card names):
  - Expanded `STATUS_ALIASES` with unambiguous battle-status OCR lookalikes and simplified-Chinese kanji covering all battle status names sharing `体`, `減`, and related status kanji: `休力` → `体力`, `体カ` → `体力`, `休カ` → `体力`, `减` → `減` (`消費体力減少`, `消費体力削減`, `パラメータ上昇量減少`, `手札減少`), `调` → `調` (`好調`, `絶好調`, `不調`), `无` → `無` / `效` → `効` / `态` → `態` (`低下状態無効`, `元気増加無効`), `发` → `発` / `约` → `約` (`発動予約`, `スキルカード追加発動`), and `应` → `応` (`応援`).
  - Extracted DRY `norm_status_text(text: str) -> str` and wired it into `_status_title_key()`, `parse_statuses()`, and `status_overlay_close()`, removing the duplicate alias-replacement loop.
- **`server/tests/agent/test_road.py`**:
  - Added `test_parse_statuses_normalizes_stamina_reduce_and_lookalikes_wave72g` covering `消費休力减少` → `消費体力減少` (both standalone page anchoring and `Mirror.sync_status()`), sibling status names (`消費休力増加`, `消費体カ削减`, `パラメータ上昇量减少`, `手札减少`, `絕好调`, `低下状态无效`, `発動予约`), description-line rejection (`消費休力减少のターン数を+1`), and fail-closed negatives for genuinely unrelated text (`完全未知ステータス`, `休むだけ` staying `?…`).
  - Added `test_wave72g_paused4_resume_lesson_ready` verifying isolated `tmp_path` `_resume_stopped_lesson(..., "20261230-121021-初-legend-花海咲季_Agitato_")`, `/tmp/speedrun_paused4.{jpg,json}` `inspect_produce_screen == "lesson_or_exam"` (no danger), `lesson_hud.lesson_boxes`, `lesson_position(7, 8) == 2`, and `lesson_trace_fits(now=2, total=8) == True`.

## Verification / CRN Results
- `pytest server/tests/agent/test_road.py -k "parse_statuses or wave72g or status_overlay" -q`: `5 passed, 164 deselected`.
- `pytest server/tests/agent/test_final_reconciliation.py server/tests/agent/test_battle_targets.py server/tests/agent/test_resume_lesson.py -q`: `57 passed`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-72g-status-ocr-stamina-reduce` into main and resume the live run with `resume_lesson="20261230-121021-初-legend-花海咲季_Agitato_"` through the guarded controller.
