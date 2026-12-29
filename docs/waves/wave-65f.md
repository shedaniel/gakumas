# Wave 65F — Fix transient support-ability toast `event_choice` abort & W11 full-HP `activity_schedule` resume (Run #25)

## Goal
Fix Live Run #25 (`20261229-020146-初-legend-葛城リーリヤ_Agitato_`, W10 → W11 transition, Steps 65–68) aborting with `stopped safely: screen=event_choice had no planned tap 4 times` (`action="wait_event_effects"`, `reason="Unverified event layout or scenario"`) when stacked support-ability trigger toasts (`アクティブスキルカード獲得時、ダンス上昇+2`) overlaid post-midterm dialogue, and ensure clean W11 `week_schedule` resume on `/tmp/run25_agitato_paused3_scene.json` in pure Python (zero Rust changes).

## Commit SHA
`pending` (branch `t3/wave-65f-support-ability-toast`)

## Key Changes
- **Root cause 1 (Steps 65–68 toast misclassification):** After acknowledging the W10 Legend card (`最高傑作`), two stacked support-ability passive toasts (`アクティブスキルカード獲得時、ダンス上昇+2`, plus OCR-clipped `アクティブスキ カード獲 得時、ダンス` with an enclosed blank thumbnail tile on Steps 66–67) overlaid the post-midterm dialogue. The lower toast banner sat inside Rust `parse_event_choices`'s y-band as a `secondary` button, so Rust classified Steps 65–68 as `event_choice` with 1 choice; `_review_event` returned `wait_event_effects` (`planned_tap=None`) and `produce_play()` hit the 4-tick `NO_PLANNED_TAP_MAX_STREAK` abort in 2.3s.
- **Root cause 2 (W11 full-stamina resume):** The post-midterm passive toast healed stamina to full (`36/36`), causing Gakumas to hide `休む` on W11 `week_schedule` (showing only `おでかけ` and `活動支給`). `activity_schedule.plan()` still demanded `"rest"` whenever `state.rests_left() > 0`, stalling on `"waiting for complete post-midterm menu"`.
- **Pure Python fixes (zero Rust changes, zero hardcoded card names/coordinates):**
  - `server/gk/agent/produce.py`:
    - Unified `_SUPPORT_ABILITY_TRIGGER_RE`, `_SUPPORT_PASSIVE_TOAST_EFFECTS`, and `_is_support_ability_toast_text()` (DRY with `_is_support_passive_toast()`), and extracted `_is_dimmed_speaker_choice()` (reused by `_is_lone_dimmed_speaker_choice()`).
    - Added fail-closed `_is_support_ability_toast_choices(v, choices)` (requires no dialog, no `選択肢`, no `primary` button, no chevron tokens on any choice row, at least one `secondary` passive-trigger toast banner, and any other choice to be a dimmed speaker nameplate) and wired it into `parse_event_screen()`.
    - Extended `inspect_produce_screen()`'s `event_choice` transition check to reclassify choice-less/control-less support-ability toast overlays as `unknown` (`cues=("in_produce_transition",)`, `summary="transient support ability toast"`), which uses `IN_PRODUCE_TRANSITION_MAX_RETRIES` (54) instead of the 4-tick `no_tap_streak` abort.
    - Included `"support passive trigger toast"` in `produce_play()`'s `passive_toast_wait` budget (`IN_PRODUCE_TRANSITION_MAX_RETRIES`).
  - `server/gk/agent/activity_schedule.py`:
    - Only add `"rest"` to `expected` post-midterm menu tiles when `state.rests_left() > 0` AND stamina is not full (`cur_hp < max_hp`), keeping non-full-stamina missing-`休む` frames strictly fail-closed.
  - `server/tests/agent/test_produce.py`:
    - Added `test_wave65f_support_ability_toast_waits_not_event_choice` (Steps 67–68 toasts, dialogue+`早送り`, real `event_choice` & chevron negative checks, 4-frame `produce_play` replay) and `test_wave65f_w11_full_stamina_activity_schedule_without_rest`.

## Verification / CRN Results
- Isolated `tmp_path` replay of Run #25 `events.jsonl` Steps 64–68: all 5 frames classify as `unknown` (Steps 65–68 `cues=['in_produce_transition']`, `summary='transient support ability toast'`, `choices=0`, `planned_tap=None`); 4-frame `produce_play` sequence logs `in-produce transition (1/54)..(4/54)` and transitions cleanly to W11 `week_schedule` (`活動支給`).
- Isolated `tmp_path` `resume_campaign="20261229-020146-初-legend-葛城リーリヤ_Agitato_"` replay against `/tmp/run25_agitato_paused3_scene.json`: W11 full-HP (`36/36`) menu no longer stalls on `"waiting for complete post-midterm menu"` and completes W11 activity selection cleanly once the HUD `Da=774` icon is read.
- Targeted pytest (`test_produce.py -k "wave65f or event_choice or passive_memory_trigger"`, `test_activity_schedule.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps
- Restart `gk-actions` (pure Python, no `libgk_py.so` rebuild needed) and resume Live Run #25 from W11 `week_schedule`.
