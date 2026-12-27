# Wave 58T — Fix W18 Final Exam T12 5-Card Overlapping Hand OCR & Lift-Preview Stability (Run #18)

## Goal

Root-cause and fix Live Run #18 (`葛城リーリヤ【白線】`, `初` レジェンド, Logic `好印象`) stopping at **W18 Final Exam Retry T12** (`残りターン 1` + `+1` extra turn) with `battle observation unresolved without further input: hand not stable` after `saved unverified preview 葛城リーリヤ【白線】-produce-final-1798362705.lift-1798363063398474559`.

## Commit SHA

`pending` (recorded in git history on branch `t3/fix-exam-hand-ocr`)

## Root Cause

Replaying `card_slots`, `_read_hand_slots`, `read_hud`, `selected_label`, and `recovered_lift_x` against `/tmp/run18_hakusen_w9e_end.jpg` and `/media/gakumas/data/road/traces/葛城リーリヤ【白線】-produce-final-1798362705.lift-1798363063398474559.{jpg,json}` identified three distinct pure-Python causes:

1. **5-card overlapping hand `{X, X+}` occlusion (`_read_hand_slots` in `server/gk/agent/road.py`):**
   - `card_slots()` cleanly found all 5 slots `[(14, 106), (106, 198), (198, 290), (290, 384), (384, 526)]` and per-slot OCR read `オトメゴコ`, `ラプリーウ`, `パステル`, `ラブリーウイ`, `幸せのおまじない+`.
   - Because the deck contained both `ラブリーウインク` (1 copy) and `ラブリーウインク+` (1 copy), and slots 1 and 3 were right-occluded (hiding the trailing `+`), `_clipped_slot_matches()` tied `(0.99, 'ラブリーウインク+')` and `(0.99, 'ラブリーウインク')` on both slots and aborted `_read_hand_slots()` to `([], [])`, falling back to merged full-row OCR (`exact_slots=False`, only 2 of 5 cards).
   - Additionally, `_read_hand_slots()` gated `use_tracked` and `narrow_is_deck` on `bool(CATALOGUE)`, which is empty (`[]`) during `exam_resume.verify()` before `play_battle()` runs.
2. **Lift-preview verification on `オトメゴコロ++` (`selected_label` and `recovered_lift_x` in `server/gk/agent/road.py`):**
   - `recovered_lift_x()` did not filter the top-right resource cost badge (`"3"` for `やる気消費3`) from tooltip title-band elements using `trained_hand.is_title_cost_badge()`, causing `len(titles) == 2 != 1` and returning `None`.
   - `selected_label()` required exact `norm(e.text) == "SELECT"`, failing when the orange selection label OCR'd as `"SELEC1"` (unlike `exam_resume.py`, which already matches `SELE[A-Z0-9]{1,2}`).
3. **Resume verification (`exam_resume.verify` in `server/gk/agent/exam_resume.py`):**
   - `exam_resume.verify()` restored `state.deck` (29 cards) but did not set `r.road_tracked_deck = list(state.deck)` before calling `steady_exam(r, sorted(road.load_cards()))`, which prevented `_read_hand_slots()` from narrowing occluded 5-card hands during `resume_exam`.

## Key Changes

Pure Python only (**zero Rust changes**, **zero hardcoded card/idol/item names**, **zero hardcoded pixel coordinates**):

- **`server/gk/agent/road.py`:**
  - Added data-driven `_plus_strictly_higher_score(base, plus)` (from `rulelang.card_db()`) and `_single_slot_score(els)` to disambiguate occluded active `{X, X+}` pairs inside `_read_hand_slots()` using one batched `ocr_regions` read of the dynamic top-of-card predicted-score band (`hy - round(3.85 * hh)` .. `round(1.25 * hh)`), strictly requiring: `narrow_is_deck`, exactly 2 occluded slots matching `{X, X+}`, exact `1` copy of `X` and `1` copy of `X+` in the tracked deck, strictly higher direct score for `X+` in `card_db`, and strictly unequal positive integer scores on both slots (e.g. `4509` vs `6039`). Fails closed on single-slot ambiguity, equal/missing/non-digit/multi-number scores, multi-copy decks, and non-score-dominant (e.g. mental) pairs.
  - Updated `use_tracked` / `narrow_is_deck` in `_read_hand_slots()` so `r.road_tracked_deck` works even when `road.CATALOGUE` is not yet populated (e.g. during `exam_resume.verify()`).
  - Updated `recovered_lift_x()` to exclude top-right cost badges via `trained_hand.is_title_cost_badge()`.
  - Updated `selected_label()` to match `re.fullmatch(r"SELE[A-Z0-9]{1,2}", norm(e.text).upper())`.
- **`server/gk/agent/exam_resume.py`:**
  - Set `r.road_tracked_deck = list(state.deck)` in `verify()` when `state.deck` is present before calling `steady_exam()`.
- **`server/tests/agent/test_road.py`:**
  - Added positive + fail-closed unit tests `test_five_card_exam_hand_slot_ocr_disambiguates_plus_pair_by_score_and_fails_closed` and `test_lift_preview_cost_badge_and_selec1_ocr_and_fail_closed`.

## Verification / CRN Results

- **Read-only live replay on `/tmp/run18_hakusen_w9e_end.jpg` (real OCR `Reader`):**
  - `read_hud` (both `play_battle` names and `exam_resume` full catalogue with empty `CATALOGUE`): `exact_slots=True`, `slot_source='slots'`, `turns_left=1`, `hp=12`, `genki=35`, `score=128460`, `hand=[('オトメゴコロ+', 60.0), ('ラブリーウインク', 152.0), ('パステル気分+', 244.0), ('ラブリーウインク+', 337.0), ('幸せのおまじない+', 455.0)]`.
- **Read-only lift replay on `葛城リーリヤ【白線】-produce-final-1798362705.lift-1798363063398474559.{jpg,json}`:**
  - `selected_label` -> `(81, 738)`; `recovered_lift_x` -> `84` (both `title=None` and `title='オトメゴコロ++'`).
- **Read-only resume preflight (`20261227-082853-初-legend-葛城リーリヤ_白線_`):**
  - Verified `campaign_state.restore(..., interrupted_battle=True)` and `exam_resume.entry(...)` pass (`week=18`, `len(state.deck)=29`); use **`resume_exam="20261227-082853-初-legend-葛城リーリヤ_白線_"`** (not `resume_campaign`).
- **Tests & checks:**
  - `pytest tests/agent/test_road*.py -q`: `211 passed`
  - `python3 tools/check_policy_tags.py`: passed
  - `git diff --check`: clean

## Next Steps

- Resume Live Run #18 W18 Final Exam T12 via guarded controller using `resume_exam="20261227-082853-初-legend-葛城リーリヤ_白線_"` and `idol="葛城リーリヤ【白線】"`.
