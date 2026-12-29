# Wave 67A — Handle Post-Stage Ranking Result Screen in `Run.home()`

## Goal
Allow `Run.home()` to advance cleanly past the post-stage ranking result screen (such as Idol Road Stage 24 showing `1st`..`6th`, `Pt` scores, `ログ`, and a bottom vivid-orange `→ 次へ` button whose OCR text was garbled as `"7"`) back to Idle Home, strictly fail-closed with zero hardcoded coordinates or idol names.

## Commit SHA
`pending` (branch `t3/wave-67a-home-road-ranking-result`)

## Key Changes
- **`server/gk/agent/actions.py` (pure Python, zero Rust changes):**
  - Added fail-closed `_is_stage_ranking_result_screen(v)` requiring `not v.dialog`, `not produce_guard.classify_danger(v).dangerous`, `not road.in_battle(v)`, zero forbidden action buttons/cues (`再挑戦`, `リトライ`, `挑戦する`, `購入`, `交換`, `削除`, `キャンセル`, `ガチャ`/`ガシャ`, etc.), at least 2 distinct ordinal rank markers (`1st`..`6th`), at least 2 `Pt` score entries, and a ranking cue (`ログ`/`順位`/`結果`).
  - Hardened `_completion_target()` to guard `frame is not None` before calling `contest.orange_button(frame)` and added DRY `_stage_ranking_target(run, v)` reusing `_completion_target` (`次へ`/`終了` OCR or `contest.orange_button` on live frames) with a fail-closed unique bottom wide `primary` button fallback (`centre[1] >= 0.80`, `box[2] >= 0.25`) when OCR garbles the label.
  - Wired `_is_stage_ranking_result_screen(v)` / `_stage_ranking_target(self, v)` into `Run.home()` right after `_is_completion_screen(v)`, waiting fail-closed if the bottom orange button has not yet appeared.
- **`server/tests/agent/test_actions_home.py`:**
  - Added 13 focused unit tests covering positive Stage 24 ranking screen with OCR-garbled `"7"` primary button + follow-up reward popup close, `contest.orange_button` frame detection, readable `→ 次へ`, and negative fail-closed cases (open dialog, danger screens, forbidden buttons `再挑戦`/`購入`/`交換`/`削除`, missing ordinal ranks/`Pt`/ranking cue, missing bottom primary button, and in-battle screen).

## Verification / Replay Results
- Saved frame replay on `/tmp/road24_lilja_result.jpg` (`960×540`): `contest.orange_button(frame)` detected `(0.3222, 0.8750, 0.3556, 0.0625)` and `Run.home()` tapped `次へ/終了` at `(0.5000, 0.90625)`.
- Targeted pytest (`server/tests/agent/test_actions*.py`): `21 passed`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-67a-home-road-ranking-result` and run Critic review before pushing to `origin/main`.
