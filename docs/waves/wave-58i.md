# Wave 58I — Fix `相談` P-Drink Reveal Inline Stat-Icon OCR & Shelf-Bottle Collision (Run #17 W8)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-020402-初-legend-葛城リーリヤ_Agitato_`) W8 step 147 `screen=consult had no planned tap 4 times` on the `相談` P-drink acquisition reveal overlay for `烏龍茶` (`C 元気+7`) after confirming `交換`, and verify read-only that both live-in-session and post-`campaign_state.restore` replay plan `dismiss_popup` on `烏龍茶`, pass `ProduceGuard.check_tap == "allow"`, and never double-add `烏龍茶` to `state.drinks`.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-consult-drink-reveal`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Inline stat-icon OCR glyph (`"C 元気+7"`) rejected by drink effect verification (`server/gk/agent/produce.py` `_consult_purchase_receipt` & `_standalone_drink_reveal`):**
   - After step 142 confirmed `交換` on `烏龍茶` (`50P`, `85 → 35`), the centered reveal overlay rendered `button(secondary, '烏龍茶')` at `(0.1056, 0.6594, 0.7889, 0.0448)` with its attached effect strip `button(secondary, 'C 元気+7')` directly below it (`C` is PP-OCR's reading of the circular blue `元気` shield icon).
   - `supply.drink_effects()` calls `supply.effect_matches("C 元気+7", "元気+7")`, which enforces exact uppercase-ASCII matching (`["C"] != []`) and returned `False`, blocking both `_consult_purchase_receipt()` and `_standalone_drink_reveal(allow_dim_consult=True)`.
   - The attached-effect fallback in `_standalone_drink_reveal()` also did not apply because the reveal title button had `state="secondary"` (not `"primary"`) and `_attached_drink_effect_matches()` requires `len(exp_folded) >= 10` and exact uppercase ASCII.
2. **Background `相談` shop-shelf bottle label (`'星水'`) collided with `_standalone_drink_reveal(allow_dim_consult=True)`:**
   - The dimmed background shop shelf exposed bottle-art OCR `button(secondary, '星水')` at `(0.7833, 0.5344, 0.0778, 0.075)` (resolved to `初星水` by `supply.drink_titles()`).
   - Because `_standalone_drink_reveal(allow_dim_consult=True)` searched `0.45 <= el.centre[1] <= 0.78` with no horizontal/band filter, `titles` had length 2 (`[('星水', '初星水'), ('烏龍茶', '烏龍茶')]`), failing `len(titles) != 1`.

### Key Changes (Pure Python — Zero Rust Changes, Zero Hardcoded Names/Coords)
- **`server/gk/agent/produce.py`:**
  - Added `_drink_effects_match(elements, title, effect)`: first checks `supply.drink_effects(elements, title, effect)` unchanged; only on miss, normalizes elements strictly below `title` with `training.strip_inline_stat_icons(ocr_norm.strip_icon_glyphs(e.text, strip_p=False))` (preserving digits, signs, currency `P`, kanji, and protected prefixes like `絶好調`/`非全力`) and re-runs `supply.drink_effects()`. Wired into `_consult_purchase_receipt`, `_standalone_drink_reveal`, and `_card_pick_drink_overlay`.
  - In `_standalone_drink_reveal(v, allow_dim_consult=True)`: constrained title candidates to the centered reveal banner band (`0.60 <= el.centre[1] <= 0.78 and 0.25 <= el.centre[0] <= 0.75`, matching `_consult_purchase_receipt`) to ignore dimmed background shop-shelf bottle labels, and added an explicit active `削除` button guard (`e.kind == "button" and "削除" in _clean(e.text) and e.state not in ("dim", "disabled")`).
  - All existing fail-closed guards remain intact: active `交換する`/`終了`/`削除`, drink picker/overflow prompts (`選んでください`, `Pドリンク所持上限`, `保持しておく`, `残す`), `v.dialog`/danger modals, mutated digits/kanji/double-prefix effects, and no duplicate `state.drinks` insertion (`receipt_only=True` on `_consult_purchase_receipt_result` and `name not in st.drinks` on standalone reveal).
- **Tests (`server/tests/agent/test_reward_transitions.py`):**
  - Added `test_w8_consult_drink_reveal_inline_stat_icon_and_shelf_collision_run17_step147` covering live-in-session post-`confirm_exchange` replay, standalone bonus-drink consult path (no duplicate `烏龍茶`), fail-closed negatives (active `交換する`/`終了`/`削除`, missing/mutated effects, overflow/picker prompts, `v.dialog`/danger modal), and self-contained `resume_campaign` replay.

## 4. Verification Results

- **Read-only Run #17 W8 replay (`/tmp/run17_agitato_w5_scene.json` + `/tmp/run17_agitato_w5_end.jpg`):**
  - Post-`campaign_state.restore("20261227-020402-初-legend-葛城リーリヤ_Agitato_")`: `_consult_purchase_receipt` → `('烏龍茶', 'buy_drink')`, `_standalone_drink_reveal(allow_dim_consult=True)` → `'烏龍茶'`, `_verify_mid_consult_drink_reveal_resume` → `'烏龍茶'`, `scout_scene` → `screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "receipt_only": True, "drink": "烏龍茶"}`, `planned_tap.label="烏龍茶"`, `ProduceGuard.check_tap == "allow"`, `state.drinks == ["アイスコーヒー", "烏龍茶"]`.
  - Live-in-session (`confirm_exchange` in `state.history`) & standalone bonus-drink path: `dismiss_popup` on `烏龍茶`, `ProduceGuard.check_tap == "allow"`, `state.drinks == ["アイスコーヒー", "烏龍茶"]` (no duplicate).
- **Targeted pytests:**
  - `tests/agent/test_drink_recovery.py tests/agent/test_reward_transitions.py -k "drink or consult or run17 or run16"` — `48 passed`.
  - `tests/agent/test_produce.py -k "consult_bonus_pdrink or consult_shelf_drink"` — `2 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`); `git diff --check` clean.

## 5. Next Steps

- Integrate `t3/fix-consult-drink-reveal`, restart `gk-actions`, and resume Run #17 W8 via guarded `resume_campaign="20261227-020402-初-legend-葛城リーリヤ_Agitato_"`.
