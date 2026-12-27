# Wave 60O — Fix post-midterm `NOW LOADING` `-NO` transition pause (Run #20 W10)

## Goal

Fix post-midterm `NOW LOADING` transition frames OCR'd as `-NO` burning the 4-step `unknown screen` limit and pausing the live produce run (`Unknown screen limit reached (4/4) · unclassified scene (-NO)` on Run #20 `20261227-230943-初-legend-葛城リーリヤ_Agitato_`, W10 steps 276–279).

## Commit SHA

`pending` (recorded on `t3/fix-loading-transition-pausing`; pure Python, zero Rust changes).

## Root Cause

After post-midterm `popup_reward` (`wait_reward_transition`, steps 272–275), Run #20 entered a `NOW LOADING` transition whose animated banner / horizontal rule + `NO` OCR'd as a sole `text` element `"-NO"` across four consecutive frames (steps 276–279, `1798414711.63s`–`1798414713.84s`):

1. `_is_loading_or_transition_scene()` already allowed a sole non-empty `text` element matching `_is_loading_emblem_text()` (e.g. `M`, `N`) when zero buttons, tiles, dialogs, or system interrupts are present, while `_is_download_progress()` separately hardcoded `t == "J一NO"`.
2. `_is_loading_emblem_text(t)` required `len(t) <= 2 and t.isascii() and t.isalpha()`, so dash/bar-prefixed `NOW LOADING` OCR fragments (`-NO`, `—NO`, `-NO.`, `J-NO`, `J一NO`, `NOW`, `LOAD`) returned `False`.
3. Because step 275 was a no-tap `wait_reward_transition` (`loading_streak == 0`, `post_action_transition == False`), steps 276–279 fell straight into `UNKNOWN_STRICT_MAX_RETRIES = 4` (`unknown screen`) instead of `loading/transition` (`UNKNOWN_LOADING_MAX_RETRIES = 85`).

## Key Changes

- **[server/gk/agent/produce.py](../../server/gk/agent/produce.py):**
  - Generalized `_is_loading_emblem_text(t)` (with `_LOADING_FRAGMENT_PUNCT`, `_LOADING_FRAGMENT_INNER_BAR_RE`, and `_LOADING_ASCII_FRAGMENTS`) to strip leading/trailing dash/bar/dot punctuation for 1–2 char ASCII crest artifacts (`-NO`, `—NO`, `-NO.`, `M`, `N`, never `OK`) and match truncated ASCII `NOW LOADING` fragments (`J-NO`, `J一NO`, `NOW`, `NOW L`, `NOW LO`, `LOAD`, `LOADI`, `LOADIN`).
  - Removed the duplicate hardcoded `t == "J一NO"` check in `_is_download_progress()` (now covered by `_is_loading_emblem_text()`).
  - Strictly fail-closed inside `_is_loading_or_transition_scene()`: still requires zero buttons (including `button("-NO")`), zero tiles, zero dialogs, zero system interrupts, and at most one non-empty main-viewport text element (so any screen with danger text, `OK`/`-OK`, extra text, or controls remains `False`, and zero taps are ever issued).
- **[server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py):**
  - Added `test_post_midterm_now_loading_fragment_waits_as_loading_transition` replaying Run #20 steps 276–279 (five consecutive `-NO` frames waiting as `loading/transition` with zero taps, plus positive fragment variants and 16 negative fail-closed cases).
  - Updated `test_lesson_download_waits_then_applies_strict_unknown_limit` so genuinely unknown non-loading screens (`予期しない画面`, `UNKNOWN_UI`) still verify the strict 4/4 unknown-screen stop after download progress.

## Verification

- **Targeted pytest:**
  - `server/tests/agent/test_produce.py -k "loading or download or emblem"` → all passed (`test_post_midterm_now_loading_fragment_waits_as_loading_transition`, `test_lesson_download_waits_then_applies_strict_unknown_limit`, `test_mid_produce_download_and_loading_emblem_classify_as_loading`, `test_truncated_idochu_loading_transition_does_not_trip_unknown_limit`, `test_loading_markers_handle_pill_buttons_and_comic_truncations`, `test_android_status_bar_pill_and_notebook_transition_do_not_trip_unknown_streak`, `test_action_aware_settle_durations_and_loading_budgets`, `test_lesson_resume_after_stopped_download_requires_matching_run`, `test_post_loading_unknown_fade_in_waits_for_min_elapsed_before_stopping`).
  - `server/tests/agent/test_day_reset.py` → passed.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py`, `git diff --check`.

## Next Steps

- Resume Run #20 (`20261227-230943-初-legend-葛城リーリヤ_Agitato_`) via the guarded controller.
