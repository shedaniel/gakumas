# Wave 73E — Fix split event tooltip and bare activity cost badge (`おでかけ` W5)

## 1. Goal

Root-cause and fix Speedrun Idol #5 (`十王星南【赤裸々】`) W5 `おでかけ` pause (`step 272: stopped safely: screen=event_choice had no planned tap 4 times`, `wait_event_effects: Missing or ambiguous effect`) after previewing `コンセプトカフェに` and `アイドルのライブに` (with 3rd choice `水石展に` unpreviewed).

## 2. Commit SHA

`pending` (branch `t3/wave-73e-event-choice-w5`)

## 3. Root Cause & Key Changes

- **Evidence:** `/tmp/speedrun_paused30.{jpg,json}`, `/media/gakumas/data/produce/runs/20261230-191428-初-legend-十王星南_赤裸々_.jsonl` (steps 267–272).
- **Root cause (two compounding OCR quirks on the selected `アイドルのライブに` preview frame):**
  1. The 3-line preview bubble (`button`, `box=[0.1407, 0.374, 0.7815, 0.125]`) contained lines 1–2 (`最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得`), while line 3 (`やる気関係のスキルカードを選択して獲得`) was emitted as a separate `kind="text"` element (`box=[0.1741, 0.4583, 0.713, 0.0208]`) spatially inside the tooltip button's box. Because Rust `parse_event_choices()` saw a non-empty `tooltip_indices`, it skipped `assemble_loose_event_tooltip()`, dropping line 3.
  2. The dim cost badge on `アイドルのライブに` (`box=[0.8019, 0.5771, 0.1407, 0.0344]`) OCR'd as `"-80"` (dropping the `P` coin icon), so `_separate_class_cost()` (`pat = r"[Pp]-[0-9]+"` for `activity`) did not match it and Rust appended `" / -80"` to `tooltip_text`.
  - Without line 3 and with the trailing `" / -80"`, `rank_event_choices()` could not match `p_s_e_s-event-detail-produce_006-activity-early-plan2-get_card_play_aggressive`, leaving `previews[1] = null` and stalling on `wait_event_effects: Missing or ambiguous effect`.
- **Changes (pure Python, zero Rust changes, zero hardcoded names/coords):**
  - `server/gk/agent/produce.py`:
    - Added strictly fail-closed `_merge_nested_event_tooltip_text(v, ev)` before `_separate_class_cost()` in `_review_event()`: when there is a unique wide non-primary/non-dim preview tooltip `button` above the choices, folds any non-numeric `kind="text"` elements spatially contained inside its bounding box into the tooltip button text, and re-parses to verify `choices` and `selected_choice` are unchanged.
    - Updated `_separate_class_cost()` for `activity` (`おでかけ`) from `r"[Pp]-[0-9]+"` to `r"[Pp]?-[0-9]+"`, preserving the exact masterdata `p_point_cost` agreement check (`costs == {expected}`).
  - `server/tests/agent/test_event_review.py`:
    - Added unit test (`test_wave73e_split_tooltip_and_bare_activity_cost_badge`), 4 parametrized fail-closed negative tests (`test_wave73e_split_tooltip_and_cost_badge_fail_closed`), and `tmp_path`-isolated saved-frame replay (`test_wave73e_saved_frame_paused30_replay`) with `campaign_state.restore()` and `ProduceGuard().check_tap() == "allow"`.

## 4. Verification

- `test_event_review.py`: `50 passed` (including `paused30` replay + 4 fail-closed negatives).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Critic review and push to `origin/main`, then continue live speedrun Idols #5–#9.
