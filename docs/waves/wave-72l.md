# Wave 72L — Fix Post-Lesson P-Drink Reveal With Duplicate Thumbnail Title

## Goal
Diagnose and fix `step 40: stopped safely: screen=popup_reward had no planned tap 4 times` on Speedrun Idol #1 (`花海咲季【Agitato】`, `20261230-134845-初-legend-花海咲季_Agitato_`, `/tmp/speedrun_paused9.{jpg,json}`) after clearing W14 `Vi.レッスン` PERFECT (`720`).

## Commit SHA
`pending` (branch `t3/wave-72l-popup-reward-tap`, pure Python — zero Rust changes)

## Root Cause
On the post-lesson `初星水` reward reveal popup, PP-OCR emits two `text` boxes reading `"初星水"`:
1. The upper banner title (`box=[0.4204, 0.6594, 0.1704, 0.0396]`, above `パラメータ+10` at `y=0.7135`), and
2. The bottle label inside the dimmed reward thumbnail slot underneath (`box=[0.1556, 0.7458, 0.0907, 0.0323]`, below `パラメータ+10`).

`_lesson_drink_receipt()` in `server/gk/agent/produce.py` checked `if len(items) != 1: return None` before verifying whether all hits resolved to the same canonical drink and which title actually had the drink's effect line below it. Additionally, `scout_scene()`'s early `popup_reward` branch only checked `_lesson_drink_receipt()` on `pitem_popup` cues and skipped `drink_popup`.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Updated `_lesson_drink_receipt()` to require a single unique canonical drink name across `supply.drink_titles()` (`len(names) == 1`) and a unique title element whose below-title text matches the drink's rule effect (`len(matched_titles) == 1`), failing closed on multi-drink views, ambiguous dual above-effect titles, mismatched effects, or picker controls.
  - Extended `scout_scene()`'s early `popup_reward` `_lesson_drink_receipt()` check to cover `"drink_popup" in info.cues` alongside `pitem_popup`.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave72l_lesson_drink_reveal_duplicate_title_replay` (exact `/tmp/speedrun_paused9_scene.json` replay with and without icon, `_scout_live_scene`, `ProduceGuard.check_tap == "allow"`, and `produce_play(resume_campaign=...)`) and `test_wave72l_lesson_drink_reveal_duplicate_title_fail_closed` (4 negative fail-closed cases).

## Verification
- Full read-only `campaign_state.restore` + `scout_scene` replay against `20261230-134845-初-legend-花海咲季_Agitato_` and `/tmp/speedrun_paused9_scene.json`: plans anchored dismiss tap on `初星水 @ [0.5056, 0.6792]`.
- Targeted pytest (`server/tests/agent/test_produce.py -k "lesson_drink or wave72l"`): `3 passed`.
- `python3 tools/check_policy_tags.py`: OK.
- `git diff --check`: clean.

## Next Steps
- Critic review and merge/push of `t3/wave-72l-popup-reward-tap`; continue Speedrun Idol #1 W14→W18.
