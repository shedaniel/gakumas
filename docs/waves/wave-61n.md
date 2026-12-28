# Wave 61N: Final Retry Opening Deck Recovery After Turn-1 Pre-Row-0 `resume_exam`

## Goal

Fix `stop_final_retry: incomplete opening deck scan` on `exam_ranking` after a Turn-1 pre-row-0 `resume_exam` finishes W18 Final Exam (Live Run #21: `20261228-143019-初-legend-葛城リーリヤ_Agitato_` resuming `20261228-141212-初-legend-葛城リーリヤ_Agitato_` after crashing inside the Turn-1 `初星黒酢` pile picker before writing row 0 to `.jsonl`).

## Commit SHA

- Branch: `t3/final-retry-deck-recovery` (local commit; not pushed)

## Root Cause

1. **Forward path (`road.py` + `final_retry.py`):**
   - `20261228-141212` saved the genuine Turn-1 opening config (`opening: true`, `stamina: 45`, `drinks: ["初星黒酢", "アイスコーヒ一", "ブーストエキス"]`, `30/30` complete deck) to `<trace>.config.json` at battle start, then failed inside the `初星黒酢` pile picker before writing row 0 to `<trace>.jsonl`.
   - When `20261228-143019` resumed via `resume_exam`, `_maybe_recover_open_pile_picker()` completed `初星黒酢`, `read_piles()` completed `30/30` (`complete: true`, `turn_at_scan: 1`), and `play_battle()` set `deck_read["opening"] = False` (because `is_resumed == True`).
   - When `resume_from_trace()` wrote the first line (`kind: "resume"`) to `<trace>.jsonl`, `road.trace()` checked `if not (root / name).is_file(): _save_trace_config(r, root / name)` and **overwrote** the parent's genuine Turn-1 opening `<trace>.config.json` with the resumed config (`opening: false`, post-drink `stamina: 43`, 2 remaining drinks).
   - Furthermore, `final_retry.linked_opening()` required `rows[0]["t"] <= row["updated_at"]`, which rejects Turn-1 pre-row-0 resumes where `saved` is inside the parent window but `rows[0]` is written in the resumed child.
2. **Recovery path for already-paused `exam_ranking` (`review_resume.py`):**
   - `review_resume.archived_review()` assumed the parent segment had a `trace_digest` in its evidence log; when the parent crashed before row 0 (`parent_digests == {}`), `_final_archive(root, parent)` failed instead of verifying and reconstructing the Turn-1 opening config from the child's verified `30/30` Turn-1 `piles` scan + parent's Turn-1 opening HUDs, pre-drink stamina/drinks, and `guard_audit` drink confirmation.

## Key Changes

- **`server/gk/agent/road.py`**:
  - Guarded `_save_trace_config()` inside `trace()` with `if not traces.snapshot_path(root / name).is_file():` so a resumed Turn-1 battle never clobbers the parent's authentic Turn-1 opening `<trace>.config.json`.
- **`server/gk/agent/final_retry.py`**:
  - Extended `linked_opening()` to accept Turn-1 pre-row-0 resumes when `row["started_at"] <= saved <= row["updated_at"]`, `marks` contains a `kind == "resume", turn == 1` mark between `saved` and `rows[0]["t"]`, and `state.started_at <= rows[0]["t"]` (strictly fail-closed otherwise).
- **`server/gk/agent/review_resume.py`**:
  - Added fail-closed `_recover_pre_row0_turn1_opening()` and wired it into `archived_review()` for `resume_exam` segments whose parent crashed before row 0 (`not parent_digests`, `rows[0]` is a Turn-1 `resume` mark with `replayed == 0`). Requires a `complete: true` Turn-1 `piles` scan whose base-name multiset matches `before["deck"]`, corroborated pre-resume (`parent_events`) and post-resume (`child_events`) Turn-1 HUD captures, and either 0 spent drinks or 1 parsed non-deck-mutating hand-pick drink whose fixed stamina cost and `guard_audit` confirmation match the `before -> current` delta. Reconstructs the opening config with pre-drink `stamina`, `drinks`, and `deck_read["opening"] = True`.
- **`server/tests/agent/test_review_resume.py` & `server/tests/agent/test_final_retry.py`**:
  - Added isolated `tmp_path` Run #21 replay test (`test_run21_w18_pre_row0_resume_exam_ranking_recovery`) covering positive recovery on `/tmp/run21_agitato_w18final_scene.json` (both `あと3回` unmodalized keep-only guard and `本日あと1回無料` free retry) and fail-closed negative cases (`complete=False`, missing `guard_audit`, stamina delta mismatch), plus forward-path tests (`test_road_trace_preserves_existing_opening_config_on_resume`, `test_linked_opening_turn1_pre_row0_resume`).

## Verification / Replay Results

- **Live Run #21 W18 Replay (`/tmp/run21_agitato_w18final_scene.json` on isolated `tmp_path` copy):**
  - `archived_review()` + `review_resume.recover()` cleanly recovered `stamina=45`, `drinks=["初星黒酢", "アイスコーヒ一", "ブーストエキス"]`, `len(deck)==30`, `deck_read["opening"]==True`, `restriction=None`.
  - Rust `_evaluate()` on the recovered opening config + observed 3rd-place `173,116Pt` ranking: `current_evaluation=15,452`, `expected_evaluation=18,326.25` (recorded) / `19,472.71` (reshuffled), `delta=+2,874.25`, `lower_gain=+2,219.69`, `SS+ 67%–88%`, `SSS 21%–46%`, `worse 0%`, `retry=True`.
  - Note: `/tmp/run21_agitato_w18final_scene.json` displays `あと3回` with no `本日あと1回無料` badge (`_payment == None`, `keep_only == True`), so `final_retry.review()` intentionally preserves the paid-retry safety guard (`stop_final_retry: unverified retry button or payment`) rather than blindly tapping a paid `再挑戦`.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_review_resume.py server/tests/agent/test_final_retry.py -q` — passed.
  - `python3 tools/check_policy_tags.py` — `81 policy IDs match the decision policy`.
  - `git diff --check` — clean.

## Next Steps

- Decide whether to advance past W18 ranking (`次`) or inspect the live `再挑戦` confirmation modal before resuming Run #21 with `resume_campaign="20261228-143019-初-legend-葛城リーリヤ_Agitato_"`.
