# Wave 64B — Fix `rental_picker` friend profile bio `ガチャ` guard false positive (Run #24)

## Goal

Fix the `GUARD BLOCKED [gacha]` false positive on a friend's user-authored profile bio (`ガチャ禁ができそうでできない`) while scrolling `rental_picker` (`レンタルサポートカード選択`) in Live Run #24 (`/tmp/run24_agitato_scene.json`, `seq=3288`), while keeping genuine gacha/shop/destructive screens, dialogs, primary buttons, and `check_tap` on any forbidden label (including `ガチャ`) 100% blocked.

## Commit SHA

`pending` (recorded on commit)

## Key Changes

- **`crates/gk-produce-ui/src/ocr_norm.rs` & `crates/gk-produce-ui/src/screen/classify.rs`:**
  - Promoted `has_plv_token()` to shared `pub(crate)` in `ocr_norm.rs` and reused it from both `screen/classify.rs` and `guard.rs` (zero DRY duplication).
- **`crates/gk-produce-ui/src/guard.rs`** (**Rust modified — rebuild `libgk_py.so`**):
  - Added fail-closed `is_rental_picker_screen()` requiring `dialog_indices.is_empty()`, zero gacha/purchase/billing/AP/shop/destructive buttons (`RENTAL_PICKER_BUTTON_DISQUALIFIERS`) or screen-level disqualifiers (`RENTAL_PICKER_SCREEN_DISQUALIFIERS`), at least one `PLv <digits>` `text` element, bottom `キャンセル`/`決定` controls (`y >= 0.78` normalized / `>= 748.0` px), and structural `rental_picker` anchors (`レンタルサポート`/`フレンド`/`編成詳細`/`プラン適正`/`スキルカードサポート`/`フォロー`/top stat bar).
  - Added anchor-derived `is_passive_rental_friend_bio()` matching only non-button `text` elements strictly above the bottom bar and left-aligned immediately beneath a `PLv <digits>` label (`|ix - px| <= 0.6 * pw`, `py + 0.5 * ph <= iy <= py + 3.5 * ph`).
  - Exempted verified `is_passive_rental_friend_bio()` elements from `gacha`, `premium_shop`, `destructive_action` (exact + cross-element), and confirm `CAUTION_KEYWORDS`, while leaving `JEWEL_EXACT`/`AP_REFILL_PATTERNS`/`REAL_MONEY_PATTERNS`, all dialogs/buttons/non-bio text, and Step-1 `check_tap` forbidden-label checks (`ガチャ`, `ショップ`, `購入`, `メモリー変換`, etc.) strictly fail-closed.
- **`server/gk/agent/produce_guard.py` & `server/gk/agent/produce.py`:**
  - Added silent `is_forbidden_tap_label()` reusing Rust `guard_check_tap` and filtered forbidden-label elements out of `_is_eligible_rental_el()` while preferring `left_cands` → `plv_cands` → remaining safe candidates in `_extract_rental_rows()`, so `rental_picker` never plans a tap on a forbidden-word bio.
- **Tests:**
  - `crates/gk-produce-ui/tests/guard_tests.rs`: added `run24_rental_picker_friend_bio_gacha_is_safe_while_tap_and_real_gacha_block` with inlined `/tmp/run24_agitato_scene.json` fixture (positive `rental_picker` with `ガチャ`/shop/destructive bios, `check_tap` still blocking forbidden labels, and negative genuine gacha, dialog, button, non-bio text, and unanchored screen cases).
  - `server/tests/agent/test_rental_picker.py`: added `test_rental_picker_never_taps_forbidden_bio_and_prefers_plv_when_name_missing`.

## Verification

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **190 passed, 0 failed** (23 unit + 57 `guard_tests` + 85 `screen_tests` + 25 `training_receipt`).
- `cargo check -p gk-py` & `cargo build -p gk-py`: clean.
- Direct replay of `/tmp/run24_agitato_scene.json`: `classify_danger().dangerous == False`, `check_tap("ガチャ禁ができそうでできない")` raises `GuardBlocked(category="gacha")`, `scout_scene()` plans `scroll_rental_picker` (`フレンドリスト`) with `ProduceGuard.check_tap == "allow"`.
- `GK_PY_SO=$PWD/target/debug/libgk_py.so GK_DATA=/media/gakumas/data uv run --project server --with pytest python -m pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce_guard.py -q`: **64 passed**.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

1. Main agent integrates `t3/wave-64b-rental-bio-guard`, rebuilds release `libgk_py.so`, restarts `gk-actions`, and resumes Live Run #24.
