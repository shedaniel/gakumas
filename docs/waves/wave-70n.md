# Wave 70N — Handle post-produce `ランキングPt更新` & achievement/title return-to-Home modals (Run #28)

## Goal

Prevent post-produce return-to-Home (`Run.home()` / `produce-memory`) from stopping with `no way home from 「噂の才媛 氷渡 香名江で最終試験に合格して評価SSS 以上を1回獲得」` during the transition into `プロデューサーランキングPt更新`, and ensure both `Run.home()` and `produce-memory` (`mode=finish` / `mode=auto`) cleanly dismiss `ランキングPt更新` (`OK`) and post-produce achievement/title unlock screens while remaining strictly fail-closed on spend/purchase/retire/error/confirm/ambiguous modals.

## Commit SHA

`pending` (branch `t3/wave-70n-ranking-pt-home-modal`, local commit before integration)

## Root Cause

1. At `06:45:04–06:45:08` in Live Run #28 (`produce-memory mode=auto`), after dismissing the completion summary (`次へ/終了`), the game transitioned into the `プロデューサーランキングPt更新` celebration screen while an achievement/title unlock toast banner (`噂の才媛 氷渡 香名江で最終試験に合格して評価SSS 以上を1回獲得`) slid across the top (`y < 0.07`).
2. Because `View.title` reads text at `y < 0.07`, `v.name` became `「噂の才媛 ...」` instead of `「?」`, and the frame had `> 2` text elements with `0` buttons before `OK` finished animating in. `Run.home()` had no wait branch for mid-fade-in `プロデューサーランキングPt更新` or top achievement/mission toasts, and no handler for post-produce achievement/title unlock screens (`称号獲得`, `アチーブメント達成`, `最終試験に合格して...獲得`), so it immediately raised `Failed("no way home from ...")`.
3. `_ranking_pt_update_ok_button()` also lacked explicit error/billing/price rejection and unique-`OK` enforcement, and `memory_finish.py` (`run_auto_memory` / `_run_choose`) fell through to a generic button search instead of using the guarded `_ranking_pt_update_ok_button()` / `_achievement_unlock_dismiss_target()` helpers directly.

## Key Changes

- [server/gk/agent/actions.py](../../server/gk/agent/actions.py):
  - Extracted DRY `_has_celebration_forbidden_cues(v)` (rejecting `v.dialog`, `produce_guard.classify_danger(v)`, real-currency `_EVENT_PT_PRICE_RE`, spend/purchase/jewel/retire/error/failure/confirm/destructive cues, and cancel/back/no buttons).
  - Split `_is_ranking_pt_update_screen(v)` + unique-`OK` `_ranking_pt_update_ok_button(v)` and added generic, zero-hardcoded-name `_is_achievement_unlock_screen(v)` + `_achievement_unlock_dismiss_target(v)` (`OK` / `閉じる` / `次へ` / `TAP`).
  - Updated `Run.home()` to wait cleanly on mid-fade-in `プロデューサーランキングPt更新` (no `OK` yet) and buttonless top achievement/mission toast banners (`transient_waits < 6`), and to tap the unique verified dismiss control once settled.
- [server/gk/agent/memory_finish.py](../../server/gk/agent/memory_finish.py):
  - Updated `is_post_memory_completion(v)` to include `_is_ranking_pt_update_screen(v)` and `_is_achievement_unlock_screen(v)`.
  - Wired `_ranking_pt_update_ok_button(v)` and `_achievement_unlock_dismiss_target(v)` directly into `run_auto_memory()` (`mode=finish` / `mode=auto`) and `_run_choose()` ahead of generic button matching.
- [server/tests/agent/test_memory_finish.py](../../server/tests/agent/test_memory_finish.py):
  - Added `test_wave70n_ranking_pt_and_achievement_home_replay_and_guards` replaying `/tmp/run28_meta_paused14_scene.json` (`OK @ (0.50185, 0.90625)`, `ProduceGuard.check_tap == "allow"`), full `Run.home()` sequence (`toast_transition` → `ranking_fade_in` → `ranking_settled` → Idle Home), direct `produce_memory(mode="finish" | "auto")` from `ランキングPt更新`, achievement/title `OK`/`閉じる`/`TAP` dismissal, and 11+ fail-closed negative tests (spend/jewel/price/retire/error/confirm/duplicate `OK`/stuck toast).

## Verification / CRN Results

- **Targeted pytest**: `server/tests/agent/test_memory_finish.py`, `server/tests/agent/test_scene_gating.py`, `server/tests/agent/test_day_reset.py`: `78 passed, 4 skipped`.
- **Checks**: `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` clean.

## Next Steps

- Integrate and resume Live Run #28 `produce-memory` to return to Idle Home.
