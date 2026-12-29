# Wave 67K — Reconcile phantom `unique` cards on multi-tile `card_pick` (Run #26 W15)

## Goal

Fix the Live Run #26 W15 `card_pick` pause (`20261229-092156-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 44–47), where `produce_terminal` returned `invalid produce config: future deck: illegal or unaffordable option` on Challenge P-item `プロデュース本（紫）`'s `card_pick` (`鳴り止まない拍手+`, `軌道修正`, `情熱ターン+`), while keeping all Rust and Python legality/affordability/legend-cap guards strictly fail-closed.

## Commit SHA

Committed locally on branch `t3/wave-67k-w15-card-pick-future-deck` (not pushed).

## Root Cause

1. On W6 of the parent segment (`20261229-083237-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 140–143), `card_pick` offered `[エキサイト, 深呼吸, 鳴り止まない拍手]` and selected `エキサイト` (step 140), but step 141 `confirm_card` OCR-misread the previewed card as `鳴り止まない拍手` and added a phantom `"鳴り止まない拍手"` copy to `state.deck` before step 143 `popup_reward` recorded the actual `"エキサイト"` receipt.
2. On W15 `授業` → `英語`, Challenge P-item `プロデュース本（紫）` opened a fresh `card_pick` offering `鳴り止まない拍手+` (`flags: ["once", "unique"]`), `軌道修正`, and `情熱ターン+` (`受け取る` dim). Because Gakuen Idolmaster excludes held `重複不可` (`unique`) cards from `card_pick` offers, the live game only offered `鳴り止まない拍手+` because the real deck did **not** hold `鳴り止まない拍手`.
3. `produce.scout_scene()` passed `鳴り止まない拍手+` to `terminal.rewards()` alongside `state.deck` containing the phantom `"鳴り止まない拍手"`, and Rust `crates/gk-produce/src/future_deck.rs:51,78` (`Action::Take::legal`) rejected the duplicate `unique` card with `future deck: illegal or unaffordable option`.

## Key Changes

Pure Python, zero Rust changes (`Rust modified: No`), zero hardcoded card names or coordinates:

- [`server/gk/agent/terminal.py`](../../server/gk/agent/terminal.py):
  - Extracted DRY helpers `_card_info()` and `_is_unique_card()` and reused `_is_unique_card()` in `terminal.shop()` (keeping shop's skip-held-unique behavior intact).
  - Added fail-closed `reconcile_offered_unique_cards(state, offered_names, *, card_db=None)` to drop stale/phantom uncustomized non-Legend `unique` copies from `state.deck` **only** when a multi-offer `card_pick` (`>= 2` distinct base card names) visibly offers that `unique` card. Explicitly refuses to prune on single-tile reveal overlays (`< 2` distinct bases), Legend cards (`rarity == "Legend"`, preserving `max_legend_card_count`), verified 特別指導 customized cards (`custom_cards` / `custom_card_slots` / `custom_receipts`), non-unique or unknown cards, or 1-card decks.
- [`server/gk/agent/produce.py`](../../server/gk/agent/produce.py):
  - Called `terminal.reconcile_offered_unique_cards(st, cand_names)` on multi-offer `card_pick` before `terminal.rewards()` / `_card_offer_decision()` and recorded any reconciled names in `result["parsed"]["reconciled_unique_cards"]` for auditability.
- [`server/tests/agent/test_terminal.py`](../../server/tests/agent/test_terminal.py):
  - Added `test_reconcile_offered_unique_cards_positive_and_fail_closed_guards` and `test_wave67k_w15_card_pick_reconciles_phantom_unique_and_plans_legal_tap` covering the exact Run #26 W15 `card_pick` case, `terminal.shop()` skip-held-unique behavior, and all negative fail-closed guards.

## Verification / Replay Results

- **Isolated `tmp_path` Run #26 replay (`campaign_state.restore` + real Rust `produce_terminal` via `GK_PY_SO`, `/tmp/run26_meta_paused8_scene.json`):**
  - Restored `20261229-092156-初-legend-氷渡香名江_メタモルフォーゼ_` (W15, `deck len=30`, `鳴り止まない拍手` present).
  - `scout_scene()` reconciled `reconciled_unique_cards: ['鳴り止まない拍手']`, evaluated all legal options via real Rust `produce_terminal` (`鳴り止まない拍手+` `18070.69` vs `軌道修正` `17908.09`, `delta=-162.59`), and planned `select_card` tap `鳴り止まない拍手 @ [0.3074, 0.6906]`.
  - `ProduceGuard.check_tap` returned `"allow"`.
- **Tests & Checks:**
  - Targeted `pytest` (`server/tests/agent/test_terminal.py -k "wave67k or reconcile_offered_unique_cards or shop_uses_paired or rewards_card_pick"`): `4 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps

- Review via Critic and resume Live Run #26 on W15 `card_pick`.
