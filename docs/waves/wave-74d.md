# Wave 74D — Fix `consult` Off-Plan Card Tile Filtering (`future deck: illegal or unaffordable option`)

## 1. Goal

Resolve the Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`, Sense) Week 8 `相談` (`consult`) safe pause:
- Stop reason: `step 126: stopped safely: screen=consult had no planned tap 4 times`
- Recommendation: `wait_shop` — `campaign forecast unavailable: invalid produce config: future deck: illegal or unaffordable option`
- Evidence: `20261231-042049-初-legend-紫雲清夏_Tame-Lie-One-Step_.jsonl` (steps 124–126) and `/tmp/speedrun_paused59.{jpg,json}`

## 2. Commit SHA

`pending` (branch `t3/wave-74d-consult-future-deck`, local commit prior to amend: `ce69b8492493953b595e2134fb6318bbb6947ccc`)

## 3. Root Cause & Key Changes

On Week 8 `相談` (`plan=センス`, `p_points=520`, 3/3 drinks full), the tile icon classifier misclassified shelf card #2 at low confidence (`score=0.474`) as `おまもりミラクル` (`plan=ロジック`), which is impossible on a `センス` idol run. Unlike `delete_pick` and `upgrade_pick`, `consult` in `server/gk/agent/produce.py` did not filter `avail_cards` through `_filter_plan_legal_candidates`, and `terminal.shop()` in `server/gk/agent/terminal.py` only checked `_is_unique_card` (missing plan legality, unknown-card, and masterdata `max_legend_card_count` checks). Passing the off-plan card into `produce_terminal` caused `crates/gk-produce/src/future_deck.rs::Action::apply` to fail with `invalid produce config: future deck: illegal or unaffordable option`.

- **`server/gk/agent/produce.py`**: Reuse `_filter_plan_legal_candidates(avail_cards, st.resolve_plan(), rulelang.card_db(), require_known=True)` in `consult` (matching `delete_pick` and `upgrade_pick`) and record `result["parsed"]["incompatible_tiles"]` for diagnostics.
- **`server/gk/agent/terminal.py`**: Extract `_card_buy_legal(state, name, card_db)` mirroring `future_deck::Action::legal` (known catalog card, `slot20.plan_allows`, `_is_unique_card`, and masterdata `max_legend_card_count` cap) and guard `terminal.shop()` with it.
- **`server/tests/agent/test_terminal.py`**: Add unit tests for `_card_buy_legal`, `terminal.shop()` off-plan filtering + fail-closed price/offer raises, and a `tmp_path`-isolated replay of `/tmp/speedrun_paused59_scene.json` with `ProduceGuard().check_tap == "allow"` and unverified-preview fail-closed check.

Pure Python fix (zero Rust changes, zero hardcoded card/idol names or pixel coordinates, zero weakened fail-closed guards).

## 4. Verification / CRN Results

- **Saved-frame replay (`/tmp/speedrun_paused59.{jpg,json}` + `campaign_state.restore(..., expected_id="20261231-042049-初-legend-紫雲清夏_Tame-Lie-One-Step_")`):**
  - `screen="consult"`, `incompatible_tiles=['おまもりミラクル']`
  - `recommendation.best`: `upgrade 存在感` (`price=100`, `delta_vs_base=+671.5`, `terminal=True`)
  - `planned_tap`: `☃ 強化 100 @ [0.2806, 0.75735]`
  - `ProduceGuard().check_tap`: `decision == "allow"`
- **Automated checks:** targeted `pytest` (`test_terminal.py`, `test_shop_journey.py`, `test_shop_target.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## 5. Next Steps

Integrate `t3/wave-74d-consult-future-deck` and resume Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`) through the guarded controller.
