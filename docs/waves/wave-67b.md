# Wave 67B — Handle Idol Road Stage-Clear `一覧に戻る` in `Run.home()`

## Goal
Allow `Run.home()` to exit the Idol Road stage-clear celebration screen (`PERFECT` / `CLEAR` / `FAIL` with bottom-left secondary `再挑戦` and bottom-center orange primary `→ 一覧に戻る`) cleanly back to the Idol Road stage list (and then Home), strictly fail-closed and never tapping `再挑戦`, with zero hardcoded coordinates or idol names.

## Commit SHA
`pending` (branch `t3/wave-67b-home-road-perfect-return`)

## Key Changes
- **`server/gk/agent/actions.py` (pure Python, zero Rust changes):**
  - Added fail-closed `_stage_clear_return_button(v)` requiring `not v.dialog`, `not produce_guard.classify_danger(v).dangerous`, `not road.in_battle(v)`, zero real-currency prices (`_EVENT_PT_PRICE_RE`), zero purchase/gacha/jewel/destructive/confirm cues (`_RANKING_PT_FORBIDDEN_CUES` + blocked buttons `決定`/`実行する`/`はい`), corroboration from a `PERFECT`/`CLEAR`/`FAIL` cue (`_STAGE_CLEAR_CUE_RE`) or bottom non-primary `再挑戦` button, and a unique bottom-center primary `一覧に戻る` button (`state == "primary"`, `centre[1] >= 0.80`, `0.30 <= centre[0] <= 0.70`, `"一覧に戻る" in norm(b.text)`, `"再挑戦" not in norm(b.text)`, `not produce_guard.is_forbidden_tap_label(b.text)`).
  - Wired `_stage_clear_return_button(v)` into `Run.home()` right after `_is_stage_ranking_result_screen(v)`.
- **`server/tests/agent/test_actions_home.py`:**
  - Added 12 focused unit tests covering positive `PERFECT 24` + `→ 一覧に戻る` + `再挑戦` returning to stage list and Home (never tapping `再挑戦`), `CLEAR`/`FAIL`/secondary-`再挑戦` corroboration, and negative fail-closed cases (open dialog, danger/price cues `ジュエルを消費`/`購入確認`/`ガシャを引く`/`データ削除`/`¥1,500`, missing `一覧に戻る`, non-primary `一覧に戻る`, and uncorroborated `一覧に戻る`).

## Verification Results
- Verified `produce_guard.classify_danger()` (`dangerous=False`), `produce_guard.check_tap("→ 一覧に戻る")` (`allow`), and `produce_guard.check_tap("再挑戦")` (`GUARD BLOCKED [destructive_action]`) on the `PERFECT 24` screen layout matching `/tmp/road24_post_rank.jpg`.
- Targeted pytest (`server/tests/agent/test_actions_home.py` + `server/tests/agent/test_actions_queue.py`): `33 passed`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-67b-home-road-perfect-return` and run Critic review before pushing to `origin/main`.
