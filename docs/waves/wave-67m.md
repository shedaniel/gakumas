# Wave 67M: Fix `特別指導` `一発勝負+` tile & title-dash `receipt_lines` normalization (Run #26 W17)

## Goal
Fix Live Run #26 (`20261229-095616-初-legend-氷渡香名江_メタモルフォーゼ_`, step 38) W17 `特別指導` `カスタマイズ実行確認` `GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation (matched='実行する')` on `一発勝負+` (`パラメータ追加`, `70P`, `225 -> 155`).

## Commit SHA
`pending` (branch `t3/wave-67m-training-confirm-receipt`)

## Root Cause
Running Rust `guard_check_training` directly on `training_debit.receipt_lines(view)` for `/tmp/run26_meta_paused10_scene.json` isolated **two** independent bugs in `server/gk/agent/training_debit.py::receipt_lines()`:
1. **Clipped leading `一` on card tile (`発勝負`):** `receipt_lines()` checked `if base.startswith("一") and norm(tile.text) == base[1:] and not training.card_title(tile.text) and norm(title.text) == norm(name):` to restore a clipped leading `一` on the card tile while rejecting a *different* recognised card. However, `training.card_title("発勝負")` resolves to `"一発勝負"` (`== base`, the exact same card), so `not training.card_title(tile.text)` evaluated to `False` and left `tile.text == "発勝負"`, which Rust `training_receipt::verified` rejected (`text == base || text == title`).
2. **Spurious aligned `—` box left of card title:** PP-OCR double-detected the leading horizontal stroke `一` of `"一発勝負+"` as a separate tiny text box `{"kind": "text", "box": [0.3019, 0.4073, 0.037, 0.0167], "text": "—"}` aligned directly left of `"一発勝負+"` (`[0.3204, 0.401, 0.1667, 0.0292]`). `training._preview_matches()` passed `lines` (including `title`) to `training.is_stat_pictogram()`, so `verify()` dropped `"—"` and planned `実行する`; however, `receipt_lines()` only called `training.is_stat_pictogram(first, fragments, tile)` on `text[text.index(title)+1:]` (excluding `title` from `peers`), leaving `"—"` in the view passed to Rust `guard_check_training`, where it failed as an unexpected effect row.

## Key Changes (Pure Python, Zero Rust Changes, Zero Hardcoded Coordinates/Names)
- **`server/gk/agent/training_debit.py` (`receipt_lines`):**
  - Updated the clipped-leading-`一` tile restoration guard from `not training.card_title(tile.text)` to `training.card_title(tile.text) in (None, base)` (still strictly rejecting any *different* recognised card and still requiring `norm(title.text) == norm(name)`).
  - Reused Rust-backed `training.is_stat_pictogram(e, [title], tile)` on preview-right text elements `e is not title` before building `raw_fragments`, dropping tiny aligned non-alphanumeric/non-currency icon/stroke artifacts directly left of `title` (strictly rejecting `'P'`, digits, signs, Japanese text, and unaligned tokens).
- **`server/tests/agent/test_training_debit.py`:**
  - Added `test_run26_w17_leading_stroke_tile_and_title_dash_receipt` covering exact Run #26 W17 positive replay (`一発勝負+`, `パラメータ追加`, `70P`, `225 -> 155`, both `exact_run26` and `dash_above_title_cy`) and 10 fail-closed negative cases (`wrong_balance_math`, `wrong_cost`, `wrong_card_tile`, `wrong_card_title`, `jewel_cue`, `shop_cue`, `missing_prompt`, and non-icon digit/kanji/currency tokens left of title).

## Verification
- **Isolated `tmp_path` live-frame replay** of `20261229-095616-初-legend-氷渡香名江_メタモルフォーゼ_` (`campaign_state.restore` in `tmp_path` only, zero writes to `/media/gakumas/data/produce/runs/`) against `/tmp/run26_meta_paused10_scene.json` + `/tmp/run26_meta_paused10.jpg`:
  - `debit.verify` returns `実行する`, `debit.continue_review` + `debit.plan` plans `confirm verified training at 70P 一発勝負+ パラメータ追加 0,1` on `実行する @ [0.6972, 0.90625]`, and `ProduceGuard.check_training` returns `decision == "allow"` (`in_consult_shop: True`).
- **Tests & checks:**
  - Targeted `pytest server/tests/agent/test_training_debit.py server/tests/agent/test_produce_guard.py -q`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check`

## Next Steps
- Resume Live Run #26 W17 through the guarded automated controller.
