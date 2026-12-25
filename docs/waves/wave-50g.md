# Wave 50G — Accept Truncated `"所持スキルカ"` Inventory Modal Title & Handle Parked Turn-1 `所持スキルカード` Resume (Run #13 W18 Attempt 2)

## 1. Goal

Fix the Run #13 W18 Final Attempt 2 Turn-1 failure (`Failed: could not locate the inventory title and tab row`) when OCR truncated/garbled the top-left `"所持スキルカード"` pill (`'所持スキルカ 人"'` / `'所持スキルカ'`), and ensure resuming `20261225-172008-初-legend-花海佑芽_The_Rolling_Riceball_` via either `resume_campaign` or `resume_exam` cleanly closes the parked, scrolled `所持スキルカード` modal and enters W18 Final Attempt 2 Turn 1 without misclassifying it as `card_pick`.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/resume-parked-inventory-modal`).

## 3. Key Changes

- **`server/gk/agent/pile_scan.py` & `server/gk/agent/road.py`:**
  - Added corroborated top-band title locators `card_inventory_titles(view)` and `item_inventory_titles(view)` (zero hardcoded pixel coordinates): exact/subsequence titles work as before, and truncated/garbled-tail prefixes (`所持スキルカ...`, `所持スキル...`, `所持Pアイテ...`) are accepted in the top title band (`e.box[1] < 0.25 * tab_top`) **only** when `not view.dialog`, paired `スキルカード(N)` + `Pアイテム` tabs align on the same horizontal row, and a unique non-dim `閉じる` button sits below the tab row.
  - Wired `card_inventory_titles` / `item_inventory_titles` into `pile_scan.scroll_anchor`, `pile_scan.card_panel`, `pile_scan.grid_toggle`, `road._confirmed_pile_list`, and `road.read_piles`.
- **`server/gk/agent/produce.py` & `server/gk/agent/exam_resume.py`:**
  - Updated `produce._interrupted_inventory_close(v)` to use `pile_scan.card_inventory_titles` / `item_inventory_titles` and recognize the battle-only `枚数詳細` button alongside zone headers (`手札`/`山札`/`捨札`/`除外`) or the P-item tab, so an in-battle inventory modal scrolled past the zone headers still resolves its `閉じる` button while map inventories (no zone headers and no `枚数詳細`) remain rejected.
  - Added optional `initial: View | None = None` to `exam_resume.verify(...)` and routed `produce_play` when `resume_campaign` opens on an interrupted battle inventory (`_interrupted_inventory_close(first_view) is not None`) through `exam_resume.verify(..., initial=first_view)` instead of letting `inspect_produce_screen` misclassify the open modal as `card_pick`.
- **Tests:**
  - Added `test_inventory_title_accepts_truncated_prefix_only_when_corroborated` in `server/tests/agent/test_road.py`.
  - Added `test_resume_parked_turn1_scrolled_inventory_modal_via_resume_campaign_and_exam` in `server/tests/agent/test_exam_resume.py`.

## 4. Verification Results

- **Read-only live verification against `GET http://127.0.0.1:7000/api/scene` + Run #13 failing frame (`events.jsonl`) + `20261225-172008-初-legend-花海佑芽_The_Rolling_Riceball_.json` (zero taps/enqueues):**
  - Live `/api/scene`: `card_panel=True`, `scroll_anchor=(285, 410)`, `_interrupted_inventory_close` → `閉じる` `[0.3222, 0.875, 0.3556, 0.0625]`.
  - Run #13 failing frame (`'所持スキルカ 人"'`): `card_inventory_titles=['所持スキルカ 人"']`, `card_panel=True`, `scroll_anchor=(284, 410)`, `_interrupted_inventory_close` → `閉じる`.
  - `exam_resume.verify(..., dry_run=True)` against `20261225-172008-初-legend-花海佑芽_The_Rolling_Riceball_` → succeeded (`idol='花海佑芽【The Rolling Riceball】'`, `week=18`, `deck=26`).
- **Targeted pytests:**
  - `server/tests/agent/test_road.py` + `server/tests/agent/test_campaign_state.py`: **211 passed** (`25.75s`).
  - `server/tests/agent/test_road.py` + `server/tests/agent/test_campaign_state.py` + `server/tests/agent/test_pile_scan.py` + `server/tests/agent/test_exam_resume.py` (excluding unrelated pre-existing `test_live_trace_1797917540_ev03_to_ev05_preserves_pct_buffs`): **273 passed**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## 5. Next Steps

- Resume Run #13 W18 Attempt 2 (`20261225-172008-初-legend-花海佑芽_The_Rolling_Riceball_`) through the guarded controller so it closes the parked `所持スキルカード` modal and completes the Final Exam.
