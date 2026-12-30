# Wave 73P — Fix `event_choice` icon-delimiter prefix drift (`息」トリ` ↔ `ßトリ`)

## Goal

Fix the safe pause on Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`, W6 `授業`, `screen=event_choice`, step 294: `stopped safely: screen=event_choice had no planned tap 4 times`, `Event or selection changed unexpectedly`) without weakening fail-closed event-review guards or hardcoding idol/event/choice names or coordinates.

## Commit SHA

`pending` (branch `t3/wave-73p-event-choice-prefix`)

## Root Cause

- Run log: `/media/gakumas/data/produce/runs/20261230-230704-初-legend-有村麻央_Feel_Jewel_Dream_.jsonl` (steps 290–294)
- Saved evidence: `/tmp/speedrun_paused41.jpg`, `/tmp/speedrun_paused41_scene.json`
- On step 290, PP-OCR read the left-side Dance icon on choice #2 (`トリ`) as `"息 」トリ"` (normalized `"息」トリ"` — an unseen kanji + closing-quote icon-border delimiter). After previewing choice #1 (`千秋楽`), PP-OCR read the same icon as `"ßトリ"` on steps 291–294 (and also read the Vo mic icon on choice #1 as `"嬰千秋楽"` on step 292).
- In `server/gk/agent/produce.py`, `_converge_choice_icon_prefix()` required both non-empty prefixes to consist solely of ASCII or `_CHOICE_ICON_CHARS`, so `"息」"` vs `"ß"` (as well as `"息」"` vs `""` and `"嬰"` vs `"ß"`) returned `None`. `_stabilize_event_review()` therefore left the review labels unconverged, causing Rust `produce_event_decision` to return `wait_event_effects` (`Event or selection changed unexpectedly`) 4 times in a row.

## Key Changes

- [server/gk/agent/produce.py](../../server/gk/agent/produce.py):
  - Added `_CHOICE_ICON_PUNCT_SET` (`frozenset(_EVENT_LEADING_ICON_PUNCT)`) and `_CHOICE_ICON_DELIM_CHARS` (`frozenset("」』)]>|｜")`).
  - Added `_is_choice_icon_prefix(prefix)` recognizing empty prefixes, known icon/ASCII prefixes, and 2-char `<non-digit><closing-delim>` icon-border OCR artifacts (e.g., `"息」"`, `"鳥]"`).
  - Updated `_converge_choice_icon_prefix()` to converge via `_is_choice_icon_prefix()` and to allow an unseen 1-char non-digit icon glyph paired with an unambiguous leading icon-punctuation prefix (`_CHOICE_ICON_PUNCT_SET`, e.g. `"嬰千秋楽"` ↔ `"ß千秋楽"`).
  - Single source of truth: automatically covers `_stabilize_event_review()`, `_event_choice_label_matches()`, and `terminal._event_choice_labels_equivalent()`.
  - Strictly fail-closed on semantic swaps (`赤にする` vs `青にする`, `赤にする` vs `日にする`), opening quotes (`息「トリ`), numeric prefixes (`1)テスト`), 1-char cores (`息」星`), and unseen non-icon swaps (`息」トリ` vs `青トリ`).
- [server/tests/agent/test_event_review.py](../../server/tests/agent/test_event_review.py):
  - Added `test_wave73p_event_choice_icon_delimiter_prefix_unit_and_fail_closed` (positive + 10 fail-closed negative pairs across both `produce._converge_choice_icon_prefix` and `terminal._event_choice_labels_equivalent`).
  - Added `test_wave73p_saved_frame_paused41_replay_and_fail_closed` (`tmp_path`-isolated replay of the exact W6 `授業` `paused41_scene.json` payload, step 292 `嬰千秋楽` variant, `ProduceGuard().check_tap == "allow"`, `_anchored_tap`, and fail-closed changed-choice negatives).

## Verification / CRN Results

- Live saved-frame replay (`/tmp/speedrun_paused41_scene.json` + `campaign_state.restore(..., expected_id="20261230-230704-初-legend-有村麻央_Feel_Jewel_Dream_")`): `screen=event_choice`, `action=preview_choice`, `choice_index=1` (`ßトリ`), `review.labels=["千秋楽", "トリ", "こけら落とし"]`, `planned_tap={"label": "ßトリ", "point": [0.50005, 0.62495]}`, `ProduceGuard().check_tap == "allow"`, `_anchored_tap == True`.
- Targeted pytest (`test_event_review.py`, `test_produce.py -k "converge_choice_icon_prefix or event_choice_short_2char or vo_da_vi_icon"`, `test_terminal.py -k "event_choice"`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Resume Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`) via the guarded controller after parent integrates and reviews.
