# Wave 70J — Fix W13 `card_pick` earned-card receipt pause after `wait_offer_changed` (Run #28)

## Goal

Unblock Live Run #28 (`20261229-202821-初-legend-氷渡香名江_メタモルフォーゼ_`, W13 step 69), which paused safely (`screen=card_pick had no planned tap 4 times`) with `wait_card: invalid produce config: future deck: illegal or unaffordable option` on `/tmp/run28_meta_paused10_scene.json`.

## Commit SHA

`pending` (branch `t3/wave-70j-w13-card-pick-illegal`, local commit before integration)

## Root Cause

1. At W13 step 65, `card_pick` confirmed `ひと呼吸+` (`action="confirm_card"`, `planned_tap="受け取る"`) and recorded `ひと呼吸+` (a `重複不可` / `unique` card) into `state.deck` (29 → 30 cards).
2. At step 66 (`18s` later), a screen transition during calculation emitted a transparent no-tap wait (`screen="popup_reward"`, `recommendation={"action": "wait_offer_changed"}`, `planned_tap=None`).
3. On steps 67–69 (`/tmp/run28_meta_paused10.jpg` / `/tmp/run28_meta_paused10_scene.json`), the game was displaying the **earned-card receipt overlay** for `ひと呼吸+` (single card tile `ひと呼吸`, active `ひと呼吸+` title/detail labels, and the underlying `受け取る` button dimmed: `state="dim"`).
4. `produce.scout_scene()` entered its dedicated dimmed-`受け取る` single-tile earned-card receipt handler (`produce.py:11805–11842`) and called `legend_reward.is_receipt(st, "ひと呼吸+")`.
5. `legend_reward.is_receipt()` only skipped `unknown` (`loading/transition`, `in-produce transition`) and `popup_reward` (`wait_reward_transition`); it hit `break` on step 66's `wait_offer_changed` (and on resume, on steps 67–69's `wait_card`) and returned `False`.
6. Falling through to `terminal.rewards()` evaluated taking `ひと呼吸+` a second time into a deck that already held `ひと呼吸+`, which Rust `future_deck.rs` correctly rejected with `illegal or unaffordable option`.

## Key Changes

- [server/gk/agent/legend_reward.py](../../server/gk/agent/legend_reward.py): Extended `is_receipt()` to treat transparent no-tap `wait_offer_changed` frames on `popup_reward`/`card_pick`/`unknown` (without `lesson_clear_hints`) and no-tap `wait_card` frames on `card_pick` as non-breaking waits, while remaining strictly fail-closed on any `planned_tap`, non-reward screen (`week_schedule`, etc.), mismatched card, week/dry-run boundary, or deck count mismatch.
- [server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py): Added `test_wave70j_is_receipt_spans_wait_offer_changed_and_wait_card` (positive + 5 fail-closed negative cases) and `test_wave70j_single_card_receipt_over_dim_confirm_after_wait_offer_changed` (synthetic + isolated `tmp_path` Live Run #28 `campaign_state.restore` + `/tmp/run28_meta_paused10_scene.json` replay).
- Pure Python, zero Rust changes, zero hardcoded pixel coordinates or card/idol names.

## Verification / CRN Results

- **Isolated Live Run #28 saved-frame replay** (`/tmp/run28_meta_paused10_scene.json` + `campaign_state.restore` of `20261229-202821-初-legend-氷渡香名江_メタモルフォーゼ_` in `tmp_path`):
  - `screen == "popup_reward"`
  - `recommendation == {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "ひと呼吸+"}`
  - `planned_tap == {"label": "ひと呼吸+", "point": [0.50005, 0.6208], "reason": "advance matching earned card receipt"}`
  - `ProduceGuard().check_tap(...)["decision"] == "allow"`
  - `st.deck.count("ひと呼吸+") == 1`, `len(st.deck) == 30`, `cards_acquired == 23` (no double-count).
- **Targeted pytest**: `test_produce.py -k wave70j`, `test_legend_reward.py`, `test_campaign_continuity.py`, `test_terminal.py` — all passed.
- **Checks**: `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## Next Steps

- Resume Live Run #28 via `resume_campaign="20261229-202821-初-legend-氷渡香名江_メタモルフォーゼ_"`.
