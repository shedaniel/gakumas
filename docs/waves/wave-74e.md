# Wave 74E — Fix Zero-Stamina Tile Badge and `减` OCR in Training Confirmation

## Goal

Unblock Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`, Sense, `初 レジェンド`) paused on Week 9 `特別指導` (`カスタマイズ実行確認` for `アイドル宣言+` → `消費体力減少+` at `70P`, `320 -> 250`) where `ProduceGuard.check_training()` failed closed with `GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation (matched='実行する')`, using a pure-Python, strictly fail-closed fix with zero Rust changes and zero hardcoded coordinates or card/idol names.

## Commit SHA

`pending` (amended locally on `t3/wave-74e-training-blind-confirm`)

## Key Changes

- **Root Cause (two combined causes):**
  1. **Zero-stamina tile heart badge (`"0"`):** `アイドル宣言+` has `stamina == 0, force_stamina == 0, cost is None`, so its card tile renders a green `"0"` stamina heart in the bottom-right corner (`box=[0.2204, 0.4885, 0.037, 0.0167]`). `training_debit.verify()` only checks preview text to the right of the tile, so it passed; `guard.check_training()` then passed `training_debit.receipt_lines(view)` to Rust `guard_check_training`, where `in_tile_cost_badge` requires `n > 0` (and `"0"` is only accepted as `glyph` when `quote.zero_tile.is_some()`), rejecting `"0"` as an unexpected number.
  2. **Simplified kanji `减` (U+51CF) in `消費体力减少3夕ー`:** `scene.OCR_FIXES` did not map `"减": "減"`, so `supply.effect_matches("消費体力减少3夕ー", "消費体力減少3ターン")` failed its strict kanji equality check (`减 != 減`), preventing `training_debit.receipt_lines()` from canonicalizing the effect line to `消費体力減少3ターン`.
- **[server/gk/agent/scene.py](../../server/gk/agent/scene.py):** Added `"减": "減"` to `OCR_FIXES`.
- **[server/gk/agent/training.py](../../server/gk/agent/training.py):** Extracted DRY `_in_tile_cost_corner(el, tile, *, max_w_ratio)` shared by `is_tile_stamina_cost_badge` and new `is_tile_zero_stamina_badge(el, tile, entry)` (plus `_entry_has_zero_stamina_only(entry)`). Strictly requires unstyled `kind == "text"`, `norm(text) == "0"`, strictly inside `tile`'s bottom-right corner (`w/tw <= 0.25`), `entry` (or a variant) has non-bool int `stamina == 0` AND `force_stamina == 0` with `cost is None`, and NO zero-resource-cost entry/variant (`cost == [_, 0]`).
- **[server/gk/agent/training_debit.py](../../server/gk/agent/training_debit.py):** In `receipt_lines(view)`, drops the sole matching in-tile zero-stamina heart badge when `len(tile_zero_stamina) == 1`.
- **[server/tests/agent/test_produce_guard.py](../../server/tests/agent/test_produce_guard.py):** Added unit tests (`test_wave74e_zero_stamina_tile_badge_and_simplified_gen_ocr_unit`) and a `tmp_path`-isolated replay + negative fail-closed suite (`test_wave74e_tmp_path_isolated_training_confirm_replay_and_fail_closed`).

## Verification / CRN Results

- **Saved-Frame Replay (`/tmp/speedrun_paused60_scene.json` + `/tmp/speedrun_paused60.jpg` + `campaign_state.restore()` from `20261231-044203-初-legend-紫雲清夏_Tame-Lie-One-Step_.jsonl`):**
  - `training_debit.verify(...)` returned `実行する`; `ProduceGuard().check_training(...)` returned `decision == "allow"` (`in_consult_shop == True`).
  - All negative fail-closed cases (wrong price, wrong card, missing header, jewel currency, stray `"0"` outside tile corner, wrong turn count OCR, and unverified `check_tap`) raised `GuardBlocked`.
- **Targeted Tests & Static Checks:**
  - `pytest -q server/tests/agent/test_produce_guard.py server/tests/agent/test_training_debit.py`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check HEAD~1..HEAD`

## Next Steps

- Resume Idol #9 live produce run through the guarded controller; if a future Rust `gk-produce-ui` wave updates `ocr_norm.rs::fix_ocr_char`, sync `"减": "減"` and zero-stamina tile badge handling into Rust as well.
