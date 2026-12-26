# Wave 56C: Fix `_read_lesson_hud` Discarding `isolated_labels` & Clipped `+` Disagreement on 4-Card Trouble Hand (Run #16 W4)

## Goal

Diagnose and fix Live Run #16 (`20261226-152154-初-legend-葛城リーリヤ_Agitato_`) W4 `Da.レッスン` (SP), `残りターン数 3`, where `road._read_lesson_hud()` returned `hand=[]`, `exact_slots=False` for 72 s and failed with `battle observation unresolved without further input: incomplete or selected hand` on a settled, unselected 4-card hand (`眠気`, `エキサイト`, `シュプレヒコール+`, `視線の基本`), and verify clean read-only `produce._resume_stopped_lesson` + live hand reading (zero game taps).

## Commit SHA

`pending` (branch `t3/fix-battle-hand-read-trouble`)

## Root Cause

Replaying `road._read_lesson_hud()` against Run #16's archived lossless PNG frames (`scene-1415.png`, `scene-1416.png`, `scene-1418.png`, `hud-046.png`) and `/tmp/run16_agitato_end.jpg` exposed a 4-stage bug chain:

1. **`_read_lesson_hud` discarded a passing `isolated_labels()` result:**
   - Pass-1 ROI OCR (`got["hand"]`) cleanly read all 4 isolated cards (`眠気`, `エキサイト`, `シプレヒコール`, `視線の基本`), and `exam_observation.isolated_labels(hand, labels, regions["hand"], deck=names)` **succeeded** immediately with `[('眠気', 85.0), ('エキサイト', 209.5), ('シュプレヒコール+', 322.5), ('視線の基本', 455.0)]`.
   - Unlike `read_hud()` (exams), `_read_lesson_hud()` did not assign `slot_exact` when `isolated_labels()` succeeded, so execution fell through into the `card_bands()` fallback block.
2. **`card_bands()` missed dark `眠気` and split the 3 bright strips into 4 shifted bands:**
   - `眠気`'s dark charcoal Trouble label strip (`fill ~ [79, 77, 86]`) is below `card_bands`'s mid-grey band, while the 3 adjacent bright cards merged into one `386 px` run (`> 170 px`), which `round(w / 100)` split into 4 shifted bands (`[186.25, 282.75, 379.25, 475.75]`).
   - Because `len(bands) == len(labels) == 4` and `by_band` failed (`眠気` at `x=85` was `> 0.65 * w` away from `186.25`), `_read_lesson_hud` entered the full-frame + enlarged OCR branch.
3. **Missing `deck=names` on fallback `isolated_labels()` calls + false `disagreed = True` on clipped `+`:**
   - `visible_exam_slots()` recovered all 4 cards (`シュプレヒコール+`), but line 1405 called `exam_observation.isolated_labels(hand, aligned, regions["hand"])` **without `deck=names`**, rejecting `'シプレヒコール'` against `'シュプレヒコール+'` and entering the `enlarged` (`k=3, 2`) loop.
   - Because slot 3 (`視線の基本`) physically overlaps the right edge of slot 2 (`シュプレヒコール+`), `enlarged k=2` read `'シュプレヒコール'` (plus icon glyph `'回'` on `scene-1415/1416/1418`). Global `resolve.rules_canonical("card", "シュプレヒコール")` matched unupgraded `'シュプレヒコール'` even though only `'シュプレヒコール+'` is in the deck, setting `disagreed = True`, wiping `prev_aligned`, and returning `hand=[]`, `exact_slots=False` (or on `hud-046.png` without `'回'`, corrupting `シュプレヒコール+` → `シュプレヒコール`).
4. **`_read_hand_slots()` also dropped clipped `+` when global `rules_canonical` matched the unupgraded base card:**
   - `_read_hand_slots()` only checked `if canon is None` before trying `norm(txt) + "+"`, so a right-clipped `'シュプレヒコール'` matched global `'シュプレヒコール'` and was not promoted to `'シュプレヒコール+'` even when `'シュプレヒコール'` was absent from `deck_keys` and `'シュプレヒコール+'` was present.

## Key Changes

- **`server/gk/agent/road.py`:**
  - In `_read_lesson_hud()`, assigned `labels, slot_exact = iso, iso` when `exam_observation.isolated_labels(hand, labels, regions["hand"], deck=deck_for_match)` succeeds (matching `read_hud()` for exams), avoiding unnecessary `card_bands` / full-frame / enlarged fallbacks when pass-1 labels are already isolated and verified.
  - Passed `deck=deck_for_match` consistently to all `isolated_labels()` and `visible_exam_slots()` calls in `_read_lesson_hud()`, and promoted unambiguous clipped base names (`c not in deck_keys and f"{c}+" in deck_keys`) in the `enlarged` `disagreed` check (preserving fail-closed rejection whenever the unupgraded base card is in `deck_keys`).
  - In `_read_hand_slots()`, promoted an unupgraded `canon` to `f"{canon}+"` only when `"+" not in norm(txt)`, `deck_keys` is non-empty, `canon not in deck_keys`, and `f"{canon}+" in deck_keys` (fail-closed whenever both `X` and `X+` exist in `deck_keys`).
- **`server/tests/agent/test_lesson_hud.py` & `server/tests/agent/test_late_hud.py`:**
  - Added `test_lesson_hud_preserves_isolated_four_card_trouble_hand_with_clipped_plus` (reproducing Run #16 W4 on `scene-1415.png` / synthetic 4-card hand, plus `_read_hand_slots` unambiguous promotion and ambiguous-deck refusal) and `test_lesson_hud_fail_closed_on_selected_lifted_or_partial_four_card_hand` (`selected_card`, `SELECT` text, and overlapping boxes).
  - Updated two archived W12/W16 assertions in `test_late_hud.py` whose ground-truth images (`20261213-151548-w12.jpg` `なりきりデビル+`, `20261213-162330-w16.jpg` `無自覚チャーム+`) had previously dropped their right-clipped `+` under narrow deck matching.
- **`crates/`:** No Rust changes required (pure Python change).

## Verification

- **Live Run #16 archived frames & `/tmp/run16_agitato_end.jpg` (read-only, real `Reader()` + `GK_OCR_URL`, zero game taps):**
  - All 7 frames (`run16_agitato_end.jpg`, `scene-1415.png`, `scene-1416.png`, `scene-1418.png`, `scene-1419.png`, `hud-045.png`, `hud-046.png`) now resolve `['眠気', 'エキサイト', 'シュプレヒコール+', '視線の基本']` with `exact_slots=True` on both `_read_lesson_hud()` and `_read_hand_slots()`.
- **Read-only resume verification:** `produce._resume_stopped_lesson(Path("/media/gakumas/data"), state, "20261226-152154-初-legend-葛城リーリヤ_Agitato_")` → **`True`** (`week=4`, `stamina=45/45`, `p_points=70`, `stats={'vo': 115, 'da': 379, 'vi': 433}`, `deck` 14 cards with `シュプレヒコール+`, `resume_lesson={'kind': 'lesson', 'stat': 'da', 'sp': True, 'label': 'Da.レッスン', 'lesson_limit_up': 90, 'verified_intro': True}`).
- **Targeted pytests:** `test_road.py`, `test_road_resume.py`, `test_battle_inventory_live.py`, `test_lesson_hud.py`, `test_w7_recovery.py`, `test_late_hud.py`, `test_midterm_t2_hand_and_turn9.py` — **`275 passed, 13 skipped`**.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate branch `t3/fix-battle-hand-read-trouble`, restart `gk-actions` (pure Python; no Rust rebuild required), and resume Live Run #16 W4 `Da.レッスン` (SP) via `resume_lesson`.
