# Wave 58C — Fix Contest `× タイトルヘ` Data-Update Redirect & Parked Title Screen Recovery

## 1. Goal

Fix the Dec 27 Daily Contest timeout (`waited 23 s for the contest screen, saw 「Ver.3.7.1プロデューサーID:タップで表示」`) so `contest` cleanly recovers both from mid-navigation `× タイトルヘ` (data-update / season-reset) redirects and when started while already parked on the Title Screen (`/tmp/dec27_contest_scene.json`), with strict fail-closed `ProduceGuard` / maintenance checks and zero hardcoded coordinates.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-contest-title-reset-recovery`).

## 3. Root Cause

1. Tapping `コンテスト` triggered a `データ更新` / season-reset `× タイトルヘ` dialog that `day_reset.interruption()` did not classify (it only matched `日付変更`, `認証エラー`/`1003`, and `通信エラー` token-expiry/timeout).
2. In `contest._wait_contest_screen()`, `has_contest_overlay(v)` matched the dialog and routed it to `r.close_dialog(v)`, which tapped `× タイトルヘ` (~7 s) and returned `True`; `_wait_contest_screen()` then kept looping on the resulting Title Screen (`Ver.3.7.1`) for the remaining 23 s because it never checked `day_reset.is_title(v)` or `day_reset.is_data_update_redirect(v)`.
3. On the parked Title Screen (`/tmp/dec27_contest_scene.json`), PP-OCR omitted the faint pulsing `TAP TO START` banner, so `day_reset.step(v)` returned `None`, `day_reset.recover(..., source=None)` rejected `is_title(v)`, and `Run.home()` did not route parked Title Screens through `day_reset.recover()`.

## 4. Key Changes

- **`server/gk/agent/day_reset.py`:**
  - Added fail-closed `is_data_update_redirect(v)` (requires explicit `データ更新`/`デタ更新`/`データが更新`/`新しいデータ`/`シーズンが切り替`/`タイトルへ戻ります` cue, unique secondary `× タイトルへ`/`× タイトルヘ` button, zero primary/cancel buttons, zero `_RETURN_TO_TITLE_BLOCKED` / `メンテナンス` / `別の端末` / `通信エラー` cues, and `not produce_guard.classify_danger(v).dangerous`), wired it into `interruption(v)`, and exposed `is_return_to_title_dialog(v)`.
  - Added fail-closed `_title_start_target(v)` in `step(v)`: uses explicit `TAP TO START` / `タップしてスタート` when present, and otherwise derives the centered title logo text anchor (`THE IDOLM@STER` / middle-band logo) strictly when `is_title(v)`, `not v.dialog`, zero buttons, zero `_RETURN_TO_TITLE_BLOCKED`/`_TITLE_WAIT_TOKENS` cues, and `not produce_guard.classify_danger(v).dangerous` (zero hardcoded coordinates).
  - Updated `recover()` `home_only` entry guard to accept parked Title Screens (`not view.dialog and is_title(view)` / `step(view)[0] == "title"`).
- **`server/gk/agent/actions.py`:**
  - Updated `Run.home()` to route `day_reset.is_return_to_title_dialog(v)`, `day_reset.is_data_download_prompt(v)`, and bare `day_reset.is_title(v)` through guarded `day_reset.recover()`.
  - Added fail-closed `produce_guard.classify_danger(v).dangerous` / `メンテナンス` guard in `Run.close_dialog()` before tapping any fallback `タイトルへ` button.
- **`server/gk/agent/contest.py`:**
  - Added `_is_title_redirect(v)` (`day_reset.is_return_to_title_dialog(v)` or bare `day_reset.is_title(v)` or `day_reset.is_data_download_prompt(v)`) and wired it into `_on_contest_overlay()`, `_wait_contest_screen()`, and `open_contest()` so mid-navigation redirects immediately raise `_ReturnToTitleInterrupt` and recover via `r.home()` → `day_reset.recover()` → re-enter `コンテスト`.
  - Added fail-closed `produce_guard.classify_danger(v).dangerous` / `メンテナンス` rejection in `_dismiss_contest_overlay()`.
- **`server/tests/agent/test_day_reset.py` & `server/tests/agent/test_contest.py`:**
  - Added self-contained positive and fail-closed negative tests covering Dec 27 `/tmp/dec27_contest_scene.json` parked Title Screen recovery, mid-navigation `データ更新` `× タイトルヘ` → Title → Home → Contest re-entry, and fail-closed rejection on maintenance and jewel-spend dialogs.

## 5. Verification Results

- **Read-only replay (`/tmp/dec27_contest_scene.json`):**
  - `day_reset.is_title(v) == True`, `day_reset.can_resume_entry(..., v) == True`
  - `day_reset.step(v) == ("title", El("text", ..., "THE IDOLM@STER"))` at centre `(0.50275, 0.56355)`
  - `ProduceGuard.check_tap(v, "THE IDOLM@STER", "return from interruption to Home")["decision"] == "allow"`
  - `contest._is_title_redirect(v) == True`
- **Targeted pytests:**
  - `tests/agent/test_day_reset.py` + `tests/agent/test_contest.py`: **39 passed, 4 skipped**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 6. Next Steps

- Integrate into `main` and re-enqueue `{"proc": "contest", "args": {"opponent": "3", "fights": "all"}}` to recover cleanly from the parked Title Screen.
