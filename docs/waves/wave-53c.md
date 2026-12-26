# Wave 53C — Fix W9 `特別指導` Post-Receipt `一覧に戻る` Stuck on `"training original level changed"` (Run #14 `シュプレヒコール+`)

## Goal

Diagnose and fix Live Run #14 W9 (`20261226-074216-初-legend-葛城リーリヤ_Agitato_`) stalling on `シュプレヒコール+`'s `特別指導` customization picker with `wait_training_grid` / `"training original level changed"` after dismissing the `シュプレヒコール+をカスタマイズしました` receipt banner (`ack_custom_receipt`, step 268), instead of tapping `一覧に戻る` (`あと1枚`, `P=340`) to return to the training card list.

## Root Cause

Read-only inspection of `/tmp/run14_agitato_w2_end.jpg`, `/tmp/run14_agitato_w2_scene.json` (`seq=174538`), and `/media/gakumas/data/produce/runs/20261226-074216-初-legend-葛城リーリヤ_Agitato_.{json,jsonl}` (steps 258–272) established the exact failure mechanism:

1. Steps 260–266 customized `シュプレヒコール+` (`max = 1`) with `スキルカード強化追加` (70P, `P: 410 → 340`), adding the 5th effect line `手札をすべてレッスン中強化`, and step 268 (`ack_custom_receipt`) dismissed the completion banner.
2. After the banner cleared, the game remained on `シュプレヒコール+`'s card customization picker with both options at `カスタマイズ上限`, `実行する` disabled (`state="dim"`), and `あと1枚` / `一覧に戻る` (`state="secondary"`) ready.
3. Both live and after `campaign_state.restore()`, `plan_menu` recovered `tokubetsu_target_card = "シュプレヒコール+"` and `tokubetsu_selected_slot = [2, 6]` from step 268's `ack_custom_receipt` + `confirmed_copy` and entered `_picker(...)`, where `repeated and sum(counts) == entry["max"]` is `True` and would call `_return_to_grid(...)` to tap `一覧に戻る`.
4. However, `_picker` first validates the top preview card via `_verified_current` → `_preview_matches`. On the newly added 5th effect line (`✦ 手札をすべて [blue upgrade icon] レッスン中強化`), PP-OCR emitted `"🌟手札をすべてû！"` + `"レッスン中強化"` (joined on one baseline as `"🌟手札をすべてû!レッスン中強化"`). Because `_preview_matches._line_matches` did not strip Unicode symbol/emoji icon glyphs (`ocr_norm.strip_icon_glyphs(..., strip_p=False)`), the leading `🌟` (from `✦`) plus the 2-char inline icon artifact `û!` produced edit distance 3 (`> 2` limit in `supply.effect_matches`), rejecting the preview with `"training original level changed"` before reaching `_return_to_grid`.

## Key Changes

- **`server/gk/agent/training.py` (`_preview_matches`, `_return_to_grid`):**
  - Updated `_preview_matches._line_matches` to strip Unicode symbol/emoji icon glyphs via `ocr_norm.strip_icon_glyphs(cleaned, strip_p=False)` (preserving digits, signs `+`/`-`/`%`, currency `P`, uppercase ASCII, kanji, and kana) before checking `supply.effect_matches` and before falling back to `strip_leading_stat_icon(...)`.
  - Tightened `_return_to_grid` so that when `not allow_fee`, it also fails closed if `st.tokubetsu_pending_cost is not None` or `st.tokubetsu_pending_variant is not None`, ensuring `一覧に戻る` is never tapped while an unpaid/unconfirmed customization debit is still open.
- **`server/tests/agent/test_training.py`:**
  - Added `test_w9_post_receipt_max_custom_returns_to_list_and_fails_closed` replaying the exact Run #14 W9 `シュプレヒコール+` scene elements across both live-step and post-`campaign_state.restore()` resume (asserting `cancel_custom_picker` tapping `一覧に戻る` and `ProduceGuard.check_tap` `decision == "allow"`), plus 5 negative fail-closed cases (unpaid pending debit, active `primary` `実行する`, unconfirmed `custom_receipts`, visible `-70P` fee badge, and wrong digit/kanji/uppercase-ASCII preview lines).

## Verification

- **End-to-end read-only resume check on Run #14 W9** (`campaign_state.restore("20261226-074216-初-legend-葛城リーリヤ_Agitato_")` + `_scout_live_scene` on `/tmp/run14_agitato_w2_scene.json` + `/tmp/run14_agitato_w2_end.jpg`, zero game taps):
  - `recommendation.best`: `{"kind": "cancel_custom_picker", "target": "シュプレヒコール+", "reason": "verified maximum levels on this card"}`.
  - `planned_tap`: `{"label": "一覧に戻る", "point": [0.29725, 0.84795], "reason": "verified maximum levels on this card"}` (derived strictly from detected `一覧に戻る` button anchor).
  - `ProduceGuard.check_tap`: `decision == "allow"`.
- **Targeted pytests** (`server/tests/agent/test_training.py`, `test_training_guard.py`, `test_training_debit.py`, `test_training_menu.py`): all passing (182/182).
- **`python3 tools/check_policy_tags.py`:** `81 policy IDs match the decision policy`.
- **`git diff --check`:** clean.

## Next Steps

- Integrate `t3/fix-training-return-to-list`, restart `gk-actions` if needed, and resume Run #14 via `resume_campaign=20261226-074216-初-legend-葛城リーリヤ_Agitato_`.
