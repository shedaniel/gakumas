# Wave 50C: Handle merged multi-line `button` effect box in `_consult_purchase_receipt` / `_card_reveal_effects_match`

## 1. Goal

Fix the Run #13 W17 `相談` card-purchase receipt stall (`/tmp/run13_ume_w18_scene.json`) after confirming purchase of **`元気な挨拶+`** (`100P`), where the reveal tile (`元気な挨拶`) and banner (`"£ 元気な挨拶+"`) matched cleanly but the effect box below the banner was parsed as a single `kind="button", state="secondary"` element containing whitespace-separated lines (`"体力消費3 元気の120％分パラメータ上昇 レッスン中1回"`), causing `produce._scout_live_scene` to fall back to `wait_shop` (`planned_tap = None`).

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-merged-receipt-effects`)

## 3. Key Changes

- **`server/gk/agent/produce.py` (`_effect_readings`)**:
  - Added shared helper `_effect_readings(below)` that expands below-banner effect elements into whole texts, whitespace-split lines (`re.split(r"\s+", text.strip())`), adjacent split-token joins, and adjacent same-row element joins.
- **`server/gk/agent/produce.py` (`_card_reveal_effects_match`)**:
  - Extended below-banner effect scanning to include non-primary, non-dim `kind="button"` elements (`e is not banner and e.state not in ("primary", "dim")`) alongside `kind="text"` and fed them through `_effect_readings(below)` for strict `supply.effect_matches` / boundary-regex matching against `card_db()[name]["source_text"]`.
  - Kept the `require_below_banner=True` `レッスン中1回`/`重複不可`/`消去` shortcut scoped to `v.all("text")` so a merged `button` containing another card's effect lines (even if it ends with `レッスン中1回`) still fails closed.
- **`server/gk/agent/produce.py` (`_consult_purchase_receipt`)**:
  - Excluded primary/dim buttons from `below` (`e.kind == "text" or e.state not in ("primary", "dim")`) and used `_effect_readings(below)` when verifying `supply.effect_matches` against `card_db()[name]["source_text"]`, preserving all banner-title, reveal-tile, below-banner geometry, and prior `confirm_exchange` checks with zero hardcoded card names or pixel coordinates.
- **`server/tests/agent/test_postmidterm_receipts.py`**:
  - Added 2 regression tests:
    - `test_consult_purchase_receipt_merged_button_effect_box`: reproduces `/tmp/run13_ume_w18_scene.json` (`"体力消費3 元気の120％分パラメータ上昇 レッスン中1回"` below `"£ 元気な挨拶+"`) and verifies `_consult_purchase_receipt`, `_card_reveal_effects_match(..., require_below_banner=True)`, `_scout_live_scene` (`planned_tap` advancing `"£ 元気な挨拶+"`), and `ProduceGuard.check_tap` (`allow`).
    - `test_consult_purchase_receipt_merged_button_wrong_effect_fails_closed`: verifies wrong card effects inside the merged `button` (both `"体力消費2 やる気+4"` and `"体力消費5 好調3ターン レッスン中1回"`) return `False` / `None` / `wait_shop`.

## 4. Verification / CRN Results

- **Run #13 W17 read-only replay** (`/tmp/run13_ume_w18_scene.json` + `/media/gakumas/data/produce/runs/20261225-153654-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene`):
  - Before: `screen='consult'`, `recommendation={'action': 'wait_shop', 'reason': 'awaiting 相談 overlay or transition'}`, `planned_tap=None`.
  - After: `screen='popup_reward'`, `recommendation={'action': 'dismiss_popup', 'receipt_only': True, 'acquired_card': '元気な挨拶+'}`, `planned_tap={'label': '£ 元気な挨拶+', 'point': [0.50005, 0.6818], 'reason': 'acknowledge confirmed 相談 card 元気な挨拶+'}`, `ProduceGuard.check_tap` → `allow`.
- **Targeted pytest** (`server/tests/agent/test_postmidterm_receipts.py`, `server/tests/agent/test_result_evidence.py`): `17 passed in 7.17s`.
- **Consult transition pytest** (`server/tests/agent/test_reward_transitions.py -k consult`): `10 passed, 59 deselected in 41.83s`.
- **Policy tags & diff check**: `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## 5. Next Steps

- Integrate into main and resume Run #13 through the guarded live controller.
