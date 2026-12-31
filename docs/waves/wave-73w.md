# Wave 73W — Fix `event_choice` Small-Kana Prefix & Frosted-Pill Tail Truncation

## Goal
Fix Speedrun Idol #8 (`姫崎莉波【L.U.V】`) W6 `授業` (`screen=event_choice`) safe pause (`stopped safely: screen=event_choice had no planned tap 4 times`, `action="wait_event_effects"`, `reason="Event or selection changed unexpectedly"`, steps 65–69 of `20261231-011049-初-legend-姫崎莉波_L_U_V_.jsonl`, `/tmp/speedrun_paused48.{jpg,json}`).

## Commit SHA
`pending` (amended locally on `t3/wave-73w-event-choice-kana-prefix`)

## Root Cause
After step 65 tapped choice 0 (`日 アンノ・ドミニ`) to preview its effect, steps 66–69 exhibited two simultaneous OCR drifts on the event choice pills:
1. **Unselected frosted-pill right-tail truncation (primary blocker):** Choice 2 (`アシスタント・ディレクタ`) dimmed over the light background and OCR truncated its right half to `アシスタント`, which neither `_converge_choice_icon_prefix()` nor Rust `ocr_similar()` matched.
2. **Small-kana + circular-icon prefix drift:** Choice 0 shifted from `日アンノ・ドミニ` to `嬰ァンノ・ドミニ` (steps 66/67/69) / `県ァンノ・ドミニ` (step 68). Because `_converge_choice_icon_prefix()` compared characters without small/large kana folding (`ア`↔`ァ`) and lacked `嬰` in `_CHOICE_ICON_CHARS`, suffix matching stopped after `ア`/`ァ`, leaving `pa="日ア"` / `pb="嬰ァ"` unconverged (which would also cause Rust `merge_label` to trim both leading chars down to `ンノ・ドミニ`, risking a follow-up mismatch when choice 0 unselected back to `日 アンノ・ドミニ`).

## Key Changes
- `server/gk/agent/ocr_norm.py`: Added `fold_small_kana()` (matching `crates/gk-produce-ui/src/ocr_norm.rs` small↔large kana table without touching dakuten).
- `server/gk/agent/produce.py`:
  - Updated `_converge_choice_icon_prefix()` to align suffixes using `ocr_norm.fold_small_kana()` (symmetrically preserving full-size kana on diffs via `_merge_small_kana_slice()`) and added recurring circular icon misreads `県`/`嬰` to `_CHOICE_ICON_CHARS`.
  - Added fail-closed `_converge_truncated_choice_label()` (digit-strict, rejects `+`/`-`/`?`/`!`, single ASCII tier suffixes, and negation tails; requires `len(short) >= 4` with either a 1-char clip or a separator-boundary clip `・/（` covering `>= 50%` of the full label, returning the longer label) and wired it into `_stabilize_event_review()` strictly when at least one sibling choice already matches `prior` and no cross-choice collision occurs.
- `server/gk/agent/terminal.py`: Replaced the duplicated 1-char trailing truncation check in `_event_choice_labels_equivalent()` with `produce._converge_truncated_choice_label()` (DRY).
- `server/tests/agent/test_event_review.py`: Added unit, fail-closed negative, and `tmp_path`-isolated `paused48` replay tests (including step 68 `県ァンノ・ドミニ` variant and step 70 unselected continuation).

## Verification / CRN Results
- Live saved-frame replay (`/tmp/speedrun_paused48_scene.json` + `campaign_state.restore(..., expected_id="20261231-011049-初-legend-姫崎莉波_L_U_V_")`): `action="preview_choice"`, `choice_index=1`, choice 0 scored `25.36` (`effect_source="master"`), `review.labels=["アンノ・ドミニ", "アフター・デス", "アシスタント・ディレクタ"]`, `planned_tap="ßアフター・デス"`, `ProduceGuard().check_tap == "allow"`.
- Targeted pytest (`test_event_review.py`, `test_produce.py -k "event_choice or converge_choice_icon_prefix or stabilize_event_review"`, `test_terminal.py -k "event_choice"`): all passing.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-73w-event-choice-kana-prefix`, run full Critic review, and resume Speedrun Idol #8 (`姫崎莉波【L.U.V】`) W6 `授業`.
