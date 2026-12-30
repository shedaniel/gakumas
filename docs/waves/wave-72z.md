# Wave 72Z — Fix 1-char event choice pill recovery (`猫` on W13 `おでかけ`)

## Goal
Diagnose and fix Speedrun Idol #3 (`篠澤広【光景】`) W13 `おでかけ` (`そう、アニマル。`) pausing with `step 11: stopped safely: screen=event_choice had no planned tap 4 times` (`Event does not match the scheduled activity`) when the 3rd choice pill is a genuine 1-char title (`猫`, alongside `フクロウ` `-80 P` and `カピバラ` `-80 P`).

## Commit SHA
`pending` (amended locally on `t3/wave-72z-short-event-choice`, ready for Critic review and push)

## Root Cause
- Rust `gk_produce_ui::screen::parse_event_choices()` drops all `button` elements with `ct.chars().count() <= 1`.
- On W13 `おでかけ` (`/tmp/speedrun_paused25.{jpg,json}`, `20261230-181153-初-legend-篠澤広_光景_.jsonl`), the 3rd choice pill `猫` (`kind="button"`, `state="secondary"`, `box=[0.0741, 0.675, 0.8519, 0.0583]`, `score=0.992`) was dropped, leaving only 2 choices (`フクロウ`, `カピバラ`) so `produce_event_decision` failed closed with `Event does not match the scheduled activity`.
- Existing `_reconcile_short_primary_choice()` in `server/gk/agent/produce.py` only recovered a single `primary` pill whose OCR collapsed from a `>= 2`-char prior label, and did not handle genuine 1-char choice titles (`secondary`, `dim`, or `primary`).

## Key Changes
- `server/gk/agent/produce.py` (pure Python, zero Rust changes, zero hardcoded choice/idol names or pixel coordinates):
  - Extracted DRY `_aligned_short_choice_candidates()` shared by `_reconcile_short_primary_choice()` and `_reconcile_short_event_choices()` to find unparsed 1-char `button` pills matching wide sibling pill geometry (`box[0] < 0.18`, `box[2] >= 0.50`, tight `x`/`w`/`h` alignment, non-overlapping y-band `0.46..0.78`, and regular stack spacing).
  - Added strictly fail-closed `_reconcile_short_event_choices()` recovering genuine 1-char non-ASCII (`not ct.isascii()`) aligned choice pills across `secondary`/`primary`/`dim` states, rejecting ambiguous multi-`primary` selections or irregular stack gaps, temporarily tagging them for Rust `parse_event_choices` / `produce_event_decision` (and matching `prior["labels"]`), verifying re-parsed geometry and selection, and stripping tags back off `result["parsed"]`, `rec["review"]["labels"]`, `rec["ranked"]`, `rec["choice"]`, and `planned_tap["label"]`.
- `server/tests/agent/test_event_review.py`:
  - Added `test_wave72z_short_event_choice_preview_and_confirm` (full 5-step preview→confirm flow including selecting 1-char `猫` as `primary`), `test_wave72z_short_event_choice_fail_closed_negatives` (8 fail-closed negatives: ASCII letter, digit, excluded punctuation, narrow pill, misaligned x, bad vertical spacing, `text` kind, ambiguous second `primary`), and `test_wave72z_saved_frame_paused25_replay` (`tmp_path`-isolated live `paused25` + `campaign_state.restore` replay).

## Verification
- `GK_DATA=/media/gakumas/data GK_PY_SO=/home/shedaniel/.t3/projects/gakumas/target/release/libgk_py.so PYTHONPATH=server uv run --project /home/shedaniel/.t3/projects/gakumas/server --no-sync --with pytest python -m pytest server/tests/agent/test_event_review.py -q` — `44 passed`.
- `python3 tools/check_policy_tags.py` — passed.
- `git diff --check` — clean.

## Next Steps
- Independent Critic review and push to `origin/main`.
