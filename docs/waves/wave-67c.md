# Wave 67C — Accept Clipped `覧に戻る` OCR in `_stage_clear_return_button()`

## Goal
Fix `Run.home()` failing on the live Idol Road Stage 24 `PERFECT` stage-clear screen (`/tmp/road24_perfect_scene.json`) where the leading `→` icon clips `一` from `一覧に戻る`, causing OCR to emit `'覧に戻る'` on the bottom-center primary button alongside secondary `'再挑戦'`.

## Commit SHA
`pending` (branch `t3/wave-67c-home-stage-clear-ocr`)

## Key Changes
- **Root-cause check on `/tmp/road24_perfect_scene.json`:**
  - Verified `produce_guard.classify_danger(v)` returns `dangerous=False` (`matches=()`) — secondary `'再挑戦'` does **not** trigger screen-level danger, so no weakening or exception to `produce_guard.classify_danger()` is needed.
  - Verified `produce_guard.check_tap(v, "覧に戻る", ...)` returns `decision="allow"` while `produce_guard.check_tap(v, "再挑戦", ...)` still raises `GUARD BLOCKED [destructive_action]`.
  - `_stage_clear_return_button(v)` returned `None` solely because `"一覧に戻る" in norm(b.text)` missed the icon-clipped `'覧に戻る'` label.
- **`server/gk/agent/actions.py` (pure Python, zero Rust changes):**
  - Extracted fail-closed `_is_stage_clear_return_label(text)` accepting `一覧に戻る` and icon-clipped `覧に戻る` (stripping leading `_COMMU_CONFIRM_PREFIXES` / whitespace, or ending with `一覧に戻る`), while rejecting bare `戻る` and any label containing `再挑戦`.
  - Wired `_is_stage_clear_return_label(b.text)` into `_stage_clear_return_button(v)`, keeping all existing fail-closed guards (`not v.dialog`, `not produce_guard.classify_danger(v).dangerous`, `not road.in_battle(v)`, price/danger/confirm cues, `PERFECT`/`CLEAR`/`FAIL`/secondary-`再挑戦` corroboration, unique bottom-center `primary` button, `not produce_guard.is_forbidden_tap_label`).
- **`server/tests/agent/test_actions_home.py`:**
  - Added replay test of `/tmp/road24_perfect_scene.json` (plus inline equivalent payload) asserting `classify_danger` is safe, `_stage_clear_return_button()` returns the primary `'覧に戻る'` button (never `'再挑戦'`), `produce_guard.check_tap` allows it, and `Run.home()` reaches Home via `'覧に戻る'`.
  - Added negative test asserting bare `'戻る'` is rejected.

## Verification Results
- Targeted pytest (`server/tests/agent/test_actions_home.py` + `server/tests/agent/test_actions_queue.py`): `35 passed`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-67c-home-stage-clear-ocr` and run Critic review before pushing to `origin/main`.
