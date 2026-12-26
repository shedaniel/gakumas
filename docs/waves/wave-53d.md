# Wave 53D — Fix `event_choice` 1-char selected `primary` pill OCR (Run #14 W13 `おでかけ`)

## 1. Goal

Fix the Live Run #14 W13 `おでかけ` stall where selecting a choice (`ケーキ`) turned its button into an orange `primary` pill whose white text OCR'd as a single character (`'キ'`), causing `parse_event_choices` to drop the selected row and stalling `event::decide` on `"Event does not match the scheduled activity"`. Keep all fail-closed safety guards intact, use zero hardcoded coordinates or choice names, and avoid touching Rust so no `libgk_py.so` rebuild is needed.

## 2. Commit

- Branch: `t3/fix-event-choice-primary-ocr` (local commit; not pushed)
- Rust modified: **No** (`server/gk/agent/produce.py` only)

## 3. Root Cause & Key Changes

- **Root Cause:** In Live Run #14 W13 `おでかけ` (steps 168–173), step 168 cleanly observed all three `secondary` choices (`["シュークリーム", "ケーキ", "プリン"]`). After step 169 tapped `ケーキ`, the selected orange `primary` pill with white text and `>>` OCR'd as 1 char (`button 'キ' primary [0.063, 0.5958, 0.8741, 0.0573]`), while the preview box above read cleanly (`最大体力の60％分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得`). `crates/gk-produce-ui/src/screen/consult_event.rs:parse_event_choices` filters out buttons with `ct.chars().count() <= 1`, leaving only `["シュークリーム", "プリン"]` and `selected_choice = None`, which tripped `event.rs`'s `n != 3` guard (`"Event does not match the scheduled activity"`).
- **`server/gk/agent/produce.py` (`_reconcile_short_primary_choice`, `_review_event`):**
  - Added fail-closed `_reconcile_short_primary_choice(v, ev, prior)` invoked before `_separate_class_cost` and `produce_event_decision` in `_review_event`.
  - Only reconciles when all of the following hold:
    1. `ev.selected_choice is None` and an active `prior` review has `len(prior["labels"]) == len(ev.choices) + 1` with a valid enabled `prior["expected"]` slot.
    2. Exactly one unparsed `primary` button with a 1-char non-digit/non-control text sits structurally in the sibling choice pill stack (`0.46 <= cy <= 0.78`, `bx < 0.18`, `bw >= 0.50`, matching full-width sibling `x`/`w`/`h` tolerances, non-overlapping `>= 0.055`, and vertical pitch-aligned `0.060..=0.100` or `0.140..=0.180`).
    3. Inserting the candidate in Y-order lands at `slot_idx == prior["expected"]`, all surviving sibling labels match `prior["labels"]` (exact, `fold_jp_ocr`, or `_converge_choice_icon_prefix`), and `fold_jp_ocr(ct)` occurs inside `fold_jp_ocr(prior["labels"][slot_idx])`.
    4. Re-parsing the reconciled `View` recovers all choices with `selected_choice` at `slot_idx`.
  - Preserves the original `El` list (`orig_choices`) for `planned_tap` so even confirming a 1-char `primary` choice pill itself (`confirm_choice`) emits the raw scene label/centre and passes `_anchored_tap` and `ProduceGuard.check_tap`.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_event_choice_short_primary_pill_reconciles_live_w13_outing` (live `history` and resumed `prior_history`), `test_event_choice_short_primary_pill_confirm_tap_anchors_raw_label`, and 6 parametrized fail-closed negative tests (`test_event_choice_short_primary_pill_fail_closed`).

## 4. Verification

- **Read-only live resume verification** (`campaign_state.restore("20261226-084440-初-legend-葛城リーリヤ_Agitato_")` + `_scout_live_scene` on `/tmp/run14_agitato_w9_scene.json`, zero game taps):
  - `parsed.choices = ["シュークリーム", "ケーキ", "プリン"]`, `selected_choice = "ケーキ"`, choice 1 tooltip read and matched to master (`get_lesson_buff`, score `174.0`).
  - `recommendation.action = "preview_choice"`, `choice_index = 2` (`"プリン"`), `planned_tap = {"label": "プリン", "point": [0.50005, 0.70415], "reason": "preview event choice (1st tap)"}`.
  - `_anchored_tap` → `True`; `ProduceGuard.check_tap` → `allow`.
- **Unit tests:** `pytest -q server/tests/agent/test_produce.py -k "event_choice or outing_unaffordable"` → `31 passed`.
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`; `git diff --check` → clean.

## 5. Next Steps

- Integrate `t3/fix-event-choice-primary-ocr` and resume Live Run #14 W13 `おでかけ` via the guarded controller.
