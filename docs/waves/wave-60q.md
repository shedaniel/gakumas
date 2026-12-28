# Wave 60Q — Fix `相談` price parsing on purchased (`交換済`) tiles & in-tile art numbers (Run #20 W17)

## Goal

Fix Run #20 (`20261228-003144-初-legend-葛城リーリヤ_Agitato_`) W17 steps 6–8 stalling on `wait_shop` (`missing or ambiguous price for 祝福`) after selecting `存在感+` while `祝福` was already purchased (`交換済`) and OCR emitted `"40"` inside `祝福`'s card art plus plain-text `"110"` below it. Keep the fix pure Python (no Rust rebuild), strictly fail-closed, DRY, and free of hardcoded coordinates or names.

## Commit SHA

`pending`

## Root Cause

1. **`shop_resume._offers()` (`server/gk/agent/shop_resume.py`):** On `/tmp/run20_agitato_w17_scene.json`, the already-purchased (`交換済`) `祝福` tile had a faded red-on-white price tag that perception emitted as `El(kind="text", text="110")` strictly below the tile (`y=0.4802`, `cy=0.4927` vs tile bottom `0.476`), with no `kind="button"` pill. `_offers()` only fell back to `kind="text"` prices when a separate `kind="button"` with text `"P"` was present in `below`, so `prices` was empty and raised `ValueError("missing or ambiguous price for 祝福")` inside `shop_target.selected_stock()` before confirming the pending `存在感+` selection.
2. **`produce._normalize_consult_prices()` (`server/gk/agent/produce.py`):** In-card artwork numbers (`"40"` inside `祝福` at `y=0.374`, `"15"` inside `コール&レスポンス` at `y=0.375`) were passed through to Rust `parse_consult_shop`, where `nearby_price()` preferred them over the true price pills below (`100`, `110`, `150`) because `|dy|` was smaller.

## Key Changes

- **`server/gk/agent/shop_resume.py` (`_offers`):** When no `kind="button"` price is found in `below` (`y + h <= cy < y + 1.5 * h`) and there are no competing non-icon buttons (`all(norm(e.text) in ("", "P", "?") for e in below if e.kind == "button")`), accept a single unambiguous numeric `kind="text"` price (`re.fullmatch(r"[P?]?\d+", norm(e.text))`) strictly below the tile. Missing prices, two competing prices (text or button), and non-icon buttons in the price strip remain strictly fail-closed.
- **`server/gk/agent/produce.py` (`_normalize_consult_prices`):** Neutralize numeric `kind="text"` elements whose centres fall inside a shop tile's artwork box (`tx - 0.01 <= cx <= tx + tw + 0.01 and ty - 0.01 <= cy < ty + th`) **in-place** (replacing with empty text so element indices into the original `View` stay 1-to-1 for `_el_from_target` / `_offer_from_rust`).
- **`server/tests/agent/test_shop_resume.py`:** Added positive replay test of the Run #20 W17 layout (`shop_resume._offers` + `produce.parse_consult_screen` prices and unshifted slots) and negative fail-closed tests (in-art-only number, two competing text prices, two competing button prices, non-icon button alongside text price, and separated `P` button with 1 vs 2 text prices).
- **Rust modified:** No (pure Python).

## Verification / CRN Results

- **Saved-frame replay (`/tmp/run20_agitato_w17_scene.json` + `/tmp/run20_agitato_w17_end.jpg`):**
  - `parse_consult_screen`: all 4 cards `[('存在感', 110, [2, 4]), ('ファーストステップ', 100, [4, 4]), ('祝福', 110, [6, 4]), ('コール＆レスポンス', 150, [8, 4])]` and all 4 drinks parsed with exact prices and unshifted slots.
  - `campaign_state.restore(..., expected_id="20261228-003144-初-legend-葛城リーリヤ_Agitato_")` + `shop_target.resume_preview(...)` succeeded (`consult_bought_slots=[[6, 4]]`, `review_stock` verified across two scenes).
  - `produce.scout_scene(...)` produced a valid `planned_tap` (`終了` after upgraded-offer comparison) with `ProduceGuard.check_tap == "allow"` (and `交換する` also `allow`).
- **Verified live resume flag & run ID:** `resume_campaign="20261228-003144-初-legend-葛城リーリヤ_Agitato_"` (enters `produce_play` `opening == "consult"` with `交換する` `primary` → `shop_target.resume_preview`).
- **Tests & Checks:** `pytest -q tests/agent/test_shop_resume.py tests/agent/test_shop_journey.py` (`49 passed`), `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` (clean).

## Next Steps

- Resume Run #20 immediately with `resume_campaign="20261228-003144-初-legend-葛城リーリヤ_Agitato_"`.
