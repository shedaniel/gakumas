# Wave 62C — Canonicalize Battle Drink OCR Names via Shared `resolve` / `ocr_norm`

## Goal

Prevent OCR glyph confusions such as `アイスコーヒ一` (`U+4E00` kanji `一`) → `アイスコーヒー` (`U+30FC` katakana `ー`) from leaking raw into battle `.config.json`, `sim.State`, traces, drink bar reads, or drink confirmation verification in `server/gk/agent/road.py` (observed in Run #21 W18 Final Exam, where `zukan.json` and `rules/drinks.json` alias entries propagated `アイスコーヒ一` raw and Attempt 1 T1 also saw truncated `使` / `アイスコー` on the detail modal).

## Commit SHA

- Branch: `t3/wave-62c-drink-ocr-canon` (local commit; not pushed)
- Rust modified: **No** (pure Python; reuses existing Rust `gk-produce-ui::ocr_norm` via `ocr_norm.py` and `gk.exam.resolve`)

## Key Changes

- **`server/gk/agent/supply.py`**:
  - Extracted shared cached `_canonical_drink_index()` and `canonical_drink_name(text, *, strip_leading=False, allow_fuzzy=False)` reusing `resolve.rules_canonical("drink", ...)`, `fix_ocr`, `ocr_norm.strip_icon_glyphs`, `ocr_norm.fold_jp_ocr`, and bounded `ocr_norm.match_canonical` (failing closed with `None` on empty, unrecognized, or ambiguous strings).
  - Refactored `drink_titles()` to call `canonical_drink_name(..., strip_leading=True, allow_fuzzy=True)` (DRY, zero duplicated replacement tables or hardcoded drink names).
- **`server/gk/agent/road.py`**:
  - Added `_drink_match_key()` and `_canonicalize_drink_list()` backed by `supply.canonical_drink_name()`.
  - Updated `_load_drink_templates()` so `zukan.json` OCR aliases (`アイスコーヒ一`, `ホットコーヒ一`, `ルイボスティ一`, `厳選初星ティ一`) resolve to canonical master names instead of raw `db[raw_name].name`.
  - Updated `read_battle_drinks(View | dict)` to resolve drink tiles through `supply.canonical_drink_name()` (failing closed on unknown labels).
  - Updated `resolve_drinks()` to canonicalize both string names and alias `Drink` objects to canonical `sim.load_drinks()[canon]` entries (leaving unknown strings as `None` with warning).
  - Updated `drink_screen_coord()`, `reconcile_drink()`, `play_ranked_drink()`, and `play_battle()` (`drinks`, `hud["held_drinks"]`, `config["drinks"]`) so battle configs, `sim.State`, traces, and bar comparisons always carry canonical names.
  - Updated `_drink_modal_matches()`, `_drink_incomplete()`, and `use_drink()` to canonicalize expected and observed drink titles via `supply.canonical_drink_name(..., allow_fuzzy=True)` (matching `アイスコーヒ一` and unambiguous truncated `アイスコー` once `使う` is verified primary, while keeping truncated `使`, wrong drinks, conflicts, and unknown gibberish strictly fail-closed).
- **Tests (`server/tests/agent/test_road_drink_targets.py`, `test_battle_inventory_live.py`, `test_final_reconciliation.py`)**:
  - Added `test_wave62c_battle_drink_ocr_canonicalization` covering `canonical_drink_name`, `_load_drink_templates`, `read_battle_drinks`, `resolve_drinks`, `Mirror` / `action_name` / `drink_screen_coord`, `_drink_modal_matches`, `_drink_incomplete`, `use_drink` (including truncated `使` / `アイスコー` retry and unknown gibberish fail-closed rejection).
  - Updated 3 legacy assertions in `test_road_drink_targets.py`, `test_battle_inventory_live.py`, and `test_final_reconciliation.py` that previously expected raw `アイスコーヒ一` in `remaining_drinks()` / `restored.drinks`.

## Verification

- `pytest server/tests/agent/test_road_drink_targets.py server/tests/agent/test_battle_targets.py server/tests/agent/test_supply.py server/tests/agent/test_battle_inventory_live.py server/tests/agent/test_final_reconciliation.py -q`: `136 passed, 9 skipped`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Integrate into `main` and confirm canonical `アイスコーヒー` (`U+30FC`) persistence in future W18 battle configs, traces, and drink confirmation logs.
