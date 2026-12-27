# Wave 60D — Fix W3 `change_pick` `カスタマイズ確認` False-Positive `blind_confirm` & `ニチェンジ` Confirm Button OCR (Run #19)

## 1. Goal

Root-cause and fix Live Run #19 (`20261227-173303-初-legend-葛城リーリヤ_Agitato_`, `初` レジェンド) Week 3 `おでかけ` → `change_pick` stop:
`GUARD BLOCKED [blind_confirm] tap='シュプレヒコール' (change シュプレヒコール+ (delta=+1092.0)) matched='シュプレヒコール' reason=unverified training payment or wrong confirmation scene=ニチェンジ | カスタマイズ確認 | シュプレヒコール+ | 2 | 集中消費2`
while keeping all real `特別指導` / `カスタマイズ実行確認` modals and forbidden/paid actions strictly fail-closed.

## 2. Commit SHA

`pending` (branch `t3/fix-change-pick-ocr-guard`; Rust modified — rebuild `libgk_py.so` before resuming live run)

## 3. Root Causes & Key Changes

### Root Causes (on `/tmp/run19_agitato_scene2.json` + `/tmp/run19_agitato_end2.jpg` + Run #19 JSONL step 171)
1. **Guard false positive (`crates/gk-produce-ui/src/guard.rs`):** On `/tmp/run19_agitato_scene2.json`, the top-left header was `button "ニチェンジ"` (`[0.0, 0.0219, 0.3944, 0.0437]`), the preselected customizable `+` card (`シュプレヒコール+`) showed the Ver.3.7.1 left-panel `button "カスタマイズ確認"` pill (`[0.0463, 0.2083, 0.2093, 0.0375]`) directly beneath its preview tile (`[0.05, 0.0854, 0.2, 0.1125]`), and perception dropped the bottom orange `チェンジ` button (`misses: 9`). In `is_consult_card_preview_toggle()`, `is_free_change_picker` required `is_bottom_center_change_confirm` to be present on the frame — so when perception dropped the bottom button (or when PP-OCR prefixed it with the swap-arrow icon as `"ニチェンジ"`/`"二チェンジ"`), `is_consult_card_preview_toggle()` returned `false`, setting `training = true` and tripping `blind_confirm` (`unverified training payment or wrong confirmation`).
2. **Icon-prefixed bottom `チェンジ` button (`crates/gk-produce-ui/src/guard.rs`, `server/gk/agent/card_change.py`):**
   - On `/tmp/run19_agitato_scene2.json`, `produce.py` planned tapping the `シュプレヒコール` grid tile because perception dropped the bottom `チェンジ` button (`dp.confirm_el is None`), and on a fresh resume with `pending_change is None`, `card_change.reselect_for_resume()` also intentionally re-selects the preselected card tile before confirming.
   - Additionally, whenever perception *does* detect the bottom `チェンジ` button with a leading swap-arrow OCR glyph (`"ニチェンジ"`, `"二チェンジ"`, `"⇄チェンジ"`), both `guard.rs` (`is_bottom_center_change_confirm` / `is_bottom_right_change_confirm`) and `card_change.confirmation()` previously rejected it because they only matched exact `"チェンジ"` / `"チェンジする"`.

### Key Changes (DRY, Zero Hardcoded Names/Coords, Strictly Fail-Closed)
- **`crates/gk-produce-ui/src/ocr_norm.rs` & `crates/gk-produce-ui/src/lib.rs`:** Extracted shared `strip_picker_icon_prefix(text, verb)` (moving `strip_picker_header_prefix` and `is_cjk_ideograph` out of `guard.rs`) stripping at most one leading OCR icon/arrow/box glyph (`区`, `図`, `回`, `口`, `く`, `レ`, `二`, `ニ`, or non-alphanumeric non-CJK symbol) before `verb`.
- **`crates/gk-produce-ui/src/guard.rs`:**
  - Reused `ocr_norm::strip_picker_icon_prefix` via `matches_picker_verb_labels()` in `is_top_left_picker_header`, `is_bottom_right_picker_confirm`, and `is_bottom_center_change_confirm`.
  - In `is_consult_card_preview_toggle()`, allowed `is_free_change_picker` and `is_free_upgrade_picker` when `!has_cancel && !has_p_points && tile_count >= 3` (preview tile + deck grid tiles) even when perception drops the bottom confirm button — still strictly requiring top-left picker header, zero dialogs, zero picker disqualifiers, zero training/modal keywords (`カスタマイズ実行確認`, `実行する`, `特別指導`, `カスタマイズメニュー`, `決定`, `はい`, `OK`, `カスタマイズ`+`消費`), `in_consult_shop == false`, and strict preview-tile/toggle anchoring.
- **`crates/gk-py/src/ocr_norm.rs`, `crates/gk-py/src/lib.rs`, `server/gk/agent/ocr_norm.py`:** Exposed `strip_picker_icon_prefix()` to Python via PyO3 (`rust_strip_picker_icon_prefix`).
- **`server/gk/agent/card_change.py`:** Added `_is_change_confirm_label()` calling shared `ocr_norm.strip_icon_glyphs` + `ocr_norm.strip_picker_icon_prefix` and wired it into `card_change.confirmation()` (both picker confirm and `スキルカードチェンジ確認` modal) while keeping unrelated/forbidden labels strictly rejected.
- **Tests:** Added regression & negative fail-closed tests in `crates/gk-produce-ui/tests/guard_tests.rs`, `server/tests/agent/test_change_receipt.py`, and `server/tests/agent/test_produce_guard.py`.

## 4. Verification Results

- **Saved-frame replay (`/tmp/run19_agitato_scene2.json` + `campaign_state.restore` on Run #19):**
  - Exact `/tmp/run19_agitato_scene2.json` (dropped bottom button): `screen == "change_pick"`, `ProduceGuard.check_tap == "allow"`, `in_consult_shop == False`.
  - `/tmp/run19_agitato_scene2.json` + bottom primary `"ニチェンジ"` button (after `card_change.remember`): `_scout_live_scene` plans `confirm_change` (`label="ニチェンジ"`, `point=[0.5009, 0.90625]`), `card_change.confirmation == True`, `ProduceGuard.check_tap == "allow"`, `in_consult_shop == False`.
  - Fresh resume (`pending_change is None`) + bottom primary `"ニチェンジ"` button: `_scout_live_scene` cleanly re-selects `シュプレヒコール` via `reselect_for_resume`, `ProduceGuard.check_tap == "allow"`, `in_consult_shop == False`.
- **Rust tests:** `GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test -p gk-produce-ui` — `185 passed, 0 failed` (`22` unit + `54` guard + `84` screen + `25` training_receipt).
- **Python tests:** `GK_DATA=/home/shedaniel/.t3/projects/gakumas/data PYTHONPATH=server python3 -m pytest server/tests/agent/test_produce_guard.py server/tests/agent/test_training_guard.py server/tests/agent/test_change_receipt.py -q` — `106 passed`.
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Rebuild `libgk_py.so` on the live box (matching active `GK_PY_PROFILE`) and resume Live Run #19 (`resume_campaign="20261227-173303-初-legend-葛城リーリヤ_Agitato_"`).
