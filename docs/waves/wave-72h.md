# Wave 72H: Fix `event_choice` 1-char icon-prefix OCR jitter on 2-char choices

## Goal
Fix live pause `stopped safely: screen=event_choice had no planned tap 4 times` (`wait_event_effects`: `"Event or selection changed unexpectedly"`, W6 `授業`, run `20261230-122507-初-legend-花海咲季_Agitato_` steps 56–60, `/tmp/speedrun_paused5.{jpg,json}`), where consecutive frames of the same W6 `授業` screen drifted across `["金星", "鸽水星", "太陽"]` → `["县金星", "水星", "太陽"]` → `["金星", "水星", "太陽"]`.

## Commit SHA
`pending` (recorded locally on branch `t3/wave-72h-event-choice-icon-prefix`)

## Root Cause
1. In `server/gk/agent/produce.py`, `_converge_choice_icon_prefix()` required `suf >= 3` (minimum 3-char shared suffix) and required every prefix character to be ASCII or in `_CHOICE_ICON_CHARS`.
2. On W6 `授業`, the choice titles are 2-char planet names (`金星`, `水星`, `太陽`), and PP-OCR intermittently prepended 1-char icon-prefix artifacts (`鸽` on `水星` in step 56, `县` on selected `金星` in steps 57–59). Both `("金星", "县金星")` and `("鸽水星", "水星")` have a 2-char shared core (`suf == 2 < 3`), and `"鸽"` was also absent from `_CHOICE_ICON_CHARS`, so `_stabilize_event_review()` left `prior["labels"]` and `decide_v` unconverged and Rust `produce_event_decision` rejected the frame with `"Event or selection changed unexpectedly"`.
3. In `server/gk/agent/terminal.py`, `_strip_leading_choice_icons()` and `_event_choice_labels_equivalent()` also required `len >= 3` and duplicated the 1-char leading-prefix fallback without the sign-before-digit guard (`"-10"` vs `"10"`).

## Key Changes
- **`server/gk/agent/produce.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or event/idol names):
  - Lowered `_converge_choice_icon_prefix()` minimum shared core length from `3` to `2` (`suf >= 2`), added `"鸽"` to `_CHOICE_ICON_CHARS`, added a fail-closed sign-before-digit guard (`(pa in ("+", "-", "−") or pb in ("+", "-", "−")) and shared[0].isdigit()`), and allowed a one-sided 1-char leading icon-prefix OCR artifact (`(len(pa) == 1 and not pb) or (len(pb) == 1 and not pa)`) on any `len(core) >= 2` label while keeping two-sided 1-char prefixes restricted to known icon/ASCII chars so genuine semantic swaps (`赤にする` vs `青にする`, `赤金星` vs `青金星`, `右を選ぶこと` vs `左を選ぶこと`), numeric diffs, and 1-char cores (`星` vs `县星`) still fail closed.
  - Confirmed `review.labels` vs `selected` index and `planned_tap` anchoring work cleanly when the selected option gains/loses a 1-char leading icon (`"金星"` ↔ `"县金星"`): Rust receives converged `decide_v` / `decide_prior` with preserved `selected` index, while `planned_tap` anchors to the live unstabilized button text on the current frame.
- **`server/gk/agent/terminal.py`**:
  - Updated `_strip_leading_choice_icons()` to preserve `>= 2` semantic chars and delegated the post-strip 1-char leading-prefix check in `_event_choice_labels_equivalent()` directly to `produce._converge_choice_icon_prefix(sa, sb)` (DRY, removing duplicated leading-prefix logic and inheriting all fail-closed digit/sign/unit guards).
- **`server/tests/agent/test_produce.py`**:
  - Added `test_event_choice_short_2char_icon_prefix_replay_and_fail_closed(tmp_path)` covering direct helper positive/negative cases, isolated `tmp_path` replay of the exact paused W6 `授業` scene (`/tmp/speedrun_paused5_scene.json`) across `["金星", "鸽水星", "太陽"]` → `["县金星", "水星", "太陽"]` → `["金星", "水星", "太陽"]`, selected-index confirm with `"金星"` → `"县金星"` anchored tap, and fail-closed negatives (different option count, genuinely different option title, 1-char core).

## Verification / CRN Results
- `pytest server/tests/agent/test_produce.py server/tests/agent/test_event_review.py server/tests/agent/test_terminal.py -k "event_choice or converge_choice_icon_prefix or event_review" -q`: `77 passed, 367 deselected`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-72h-event-choice-icon-prefix` into main and resume the live W6 `授業` run through the guarded controller.
