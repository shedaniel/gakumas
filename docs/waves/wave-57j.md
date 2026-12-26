# Wave 57J: Fix W17 `カスタマイズ実行確認` Corroborated Card Title OCR Small-Kana Drop (`シュプレヒコール+`, Run #16)

## Goal

Fix the Live Run #16 W17 `特別指導` (`カスタマイズ実行確認` modal for `シュプレヒコール+` → `集中コスト値-`, `40P`, `490 → 450`) safe pause at step 74 (`fresh training receipt required`) when card title OCR drops a small katakana (`シプレヒコール+` instead of `シュプレヒコール+`) while the card tile detector resolves `シュプレヒコール` (`ref={"kind": "card", "id": 126}`), using a pure-Python fix with zero hardcoded card names/coordinates and all fail-closed invariants preserved.

## Commit SHA

`pending`

## Root Cause

On the W17 `カスタマイズ実行確認` modal (`/tmp/run16_agitato_w15_scene.json` + `/tmp/run16_agitato_w15_end.jpg`), PP-OCR dropped the small `ュ` from the upgraded card title, emitting `"シプレヒコール+"`, while the card tile detector independently resolved the artwork tile as `{"kind": "tile", "class": "card", "text": "シュプレヒコール", "ref": {"kind": "card", "id": 126}}`.

1. `El` in `server/gk/agent/scene.py` and `produce._as_view()` dropped the tile's `ref` dictionary when parsing scene JSON.
2. `training.card_title("シプレヒコール+")` only folds small-to-large kana (`ュ`→`ユ`), not dropped small kana, so it returned `None`.
3. `training_debit.receipt_lines(view)` returned the unmodified view early when `len(titles) != 1`, causing both `training_debit.verify()` (`training._preview_matches`) and Rust `guard_check_training()` (`ProduceGuard.check_training`) to fail closed (`fresh training receipt required` / `GUARD BLOCKED [blind_confirm]`).

## Key Changes

- **`server/gk/agent/scene.py`** & **`server/gk/agent/produce.py`**: Preserved optional `ref: dict | None = None` on `El` in `View.parse()` and `_as_view()`.
- **`server/gk/agent/training.py`**: Added pure-Python `_has_valid_card_ref()`, `_edit_distance_at_most_one()`, and `corroborated_card_title(text, tile, catalog)` which reconciles a 1-char OCR-corrupted upgraded card title ONLY when:
  - the tile carries a valid card detector reference (`ref={"kind": "card", "id": ...}`) whose `resolve.card_key(tile.text)` resolves to a catalogued upgraded card;
  - the observed text has an exact single trailing `+` (rejecting missing `+` and `++`), is at least 4 chars, and is not already a different recognised card;
  - the folded base name is within edit distance `<= 1` of the tile's canonical base name; and
  - `ocr_norm.match_canonical(..., min_similarity=0.85, min_margin=0.08, exact_digits=True, preserve_plus=True)` uniquely resolves to that exact card across the full `rulelang.card_db()` (`0` false positives across all 93 small-kana-drop probes in `customs.master_customs()`).
- **`server/gk/agent/training_debit.py`**: Wired `training.corroborated_card_title` into `receipt_lines(view)` ONLY as a fallback when no element in the preview band resolves via `training.card_title()`, normalizing the single corroborated title element before both `training_debit.verify()` and `ProduceGuard.check_training()` (Rust `guard_check_training`).
- **`server/tests/agent/test_training_debit.py`**: Added `test_w17_corroborated_title_ocr_drop_small_kana_passes_and_fails_closed` covering live-in-session, post-`campaign_state.restore` + `_restore_training_menu`, and 17 fail-closed negative mutations (missing/double `+`, missing/invalid/drink `tile.ref`, mismatched tile, wrong card title, >1-edit truncation, wrong option/fee/balance/effect, blank frame).
- **Rust modified**: No (`crates/` untouched).

## Verification

- **Read-only Run #16 W17 replay** (`/tmp/run16_agitato_w15_scene.json` + `/tmp/run16_agitato_w15_end.jpg`, `20261226-220021-初-legend-葛城リーリヤ_Agitato_`):
  - Post-`campaign_state.restore` + `_restore_training_menu` + `authorize_async` + `_scout_live_scene` + `ProduceGuard.check_training` → `decision == "allow"` on `実行する` (`confirm verified training at 40P シュプレヒコール+ 集中コスト値- 1,0`).
  - Live-in-session `continue_review` + `_scout_live_scene` + `ProduceGuard.check_training` → `decision == "allow"` on `実行する`.
- **Targeted pytests**: `tests/agent/test_training_debit.py tests/agent/test_training_guard.py tests/agent/test_training.py` — `144 passed`.
- **Policy tags & diff check**: `python3 tools/check_policy_tags.py` and `git diff --check` — clean.

## Next Steps

Resume Live Run #16 W17 through the guarded controller so `シュプレヒコール+` → `集中コスト値-` (`40P`) executes and proceeds to W18 Final.
