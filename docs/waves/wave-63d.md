# Wave 63D: Fix W13 `相談` Unlabeled-Tile Card Acquisition Receipt Misclassified as `event_choice` (Run #23)

1. **Goal**
   Eliminate Live Run #23 (`20261228-195653-初-legend-葛城リーリヤ_Agitato_`) W13 `相談` abort (`screen=event_choice had no planned tap 4 times`, `target="+ スタンドプレー+"`) after confirming `交換` for `スタンドプレー+`, while staying strictly fail-closed on genuine `event_choice` screens and live interactive `相談` shop grids, and enabling immediate `resume_campaign` recovery without `resume_shop`.

2. **Commit SHA**
   - `pending` (branch `t3/wave-63d-consult-card-receipt-plus`, local commit)

3. **Key Changes**
   - **Root Cause (Run #23 Steps 21–24 evidence `events.jsonl` lines 119/123/127/131 + `/tmp/run23_agitato_done_scene.json`):**
     - On all four aborted receipt frames (Steps 21–24, `ts=1798487963.6..1798487966.3`), the glowing card-reveal animation caused the catalogue tile matcher to fall below threshold on the centered reveal tile (`El("tile", (0.3648, 0.4365, 0.2722, 0.1708), text="", tile_class="card")`), leaving `reveal_tile.text == ""` (even 69s later in `/tmp/run23_agitato_done_scene.json` it barely matched `"スタンドプレ一"` at `score=0.45`).
     - While `_consult_card_receipt_layout(v, expected_name=...)` (called from `_consult_purchase_receipt()`) explicitly allowed `not _clean(t.text)`, the `expected_name=None` branch (called from `inspect_produce_screen(v)`) unconditionally ran `resolve.rules_canonical("card", _clean(reveal_tile.text))` and returned `None` whenever `reveal_tile.text` was empty.
     - As a result, `inspect_produce_screen(v)` failed to promote the overlay from `event_choice` to `consult ("相談", "card_receipt")`, so `scout_scene()` never reached `_consult_purchase_receipt_result()` and stalled on `wait_event_effects` (`target="+ スタンドプレー+"`) 4 times.
   - **Fixes (`server/gk/agent/produce.py`):**
     - Extracted DRY `_normalize_banner_text()` (shared by `_matches_banner_title()` and new `_resolve_card_from_banner_text()`), which resolves a canonical card name from a receipt title while tolerating a 1–2 char leading icon prefix (e.g. `"+ スタンドプレー+"`, `"} 軌道修正+"`).
     - In `_consult_card_receipt_layout()` when `expected_name is None` and `reveal_tile.text` is empty (`not _clean(reveal_tile.text)`): resolve the card strictly from a unique centered nameplate `text` at `reveal_tile`'s bottom edge (`tile_bottom - 0.04 <= cy <= tile_bottom + 0.05`, horizontally within `reveal_tile`'s width), falling back only when no nameplate is present to a unique wide receipt banner `button` (`w >= 0.45`, `0.55 <= cy <= 0.75`) via `_resolve_card_from_banner_text()`. Non-empty unrecognized tile text still fails closed immediately, and all downstream guards (top-left `相談` header, single centered reveal tile, single matching banner, zero other primary buttons, zero event controls/choices, and below-banner `card_db` effect-line verification) remain enforced.
   - **Tests (`server/tests/agent/test_reward_transitions.py`):**
     - Added `test_run23_w13_consult_card_receipt_unlabeled_tile_plus_banner` covering the inlined Run #23 `"+ スタンドプレー+"` receipt across unlabeled tile (Steps 21–24), unlabeled tile without nameplate, and labeled tile (`/tmp/run23_agitato_done_scene.json`), live `scout_scene` (`popup_reward`, `ProduceGuard.check_tap == "allow"`), isolated `resume_campaign` (`dry_run="1"` / `dry_run="0"`, no `resume_shop`), plus fail-closed negative tests (genuine `event_choice` with unlabeled tile, missing `相談` header, conflicting nameplate vs banner, non-empty unrecognized tile text, live interactive `相談` shop, and missing `confirm_exchange` history).

4. **Verification / CRN Results**
   - Isolated `tmp_path` replay of Run #23 full 4-run `campaign_parent` lineage (`20261228-182039` → `20261228-184321` → `20261228-193304` → `20261228-195653-初-legend-葛城リーリヤ_Agitato_`) against both `/tmp/run23_agitato_done_scene.json` and exact Step 24 unlabeled-tile evidence (`events.jsonl` line 131): `dry_run=1` returns `"dry_run: matching campaign checkpoint"`, `dry_run=0, max_steps=1` taps `"+ スタンドプレー+"` (`acknowledge confirmed 相談 card スタンドプレー+`) without `resume_shop`, and `ProduceGuard.check_tap` returns `"allow"`.
   - Targeted pytest: `test_reward_transitions.py -k "consult_card_receipt or consult_purchase_receipt"` (`2 passed`), full `test_reward_transitions.py` (`77 passed`, 3 pre-existing unrelated failures on `origin/main`).
   - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
   - `git diff --check`: clean.
   - Pure Python — zero Rust changes, zero hardcoded card names/coordinates.

5. **Next Steps**
   - Integrate into `main`, restart `gk-actions`, and resume Run #23 via `resume_campaign="20261228-195653-初-legend-葛城リーリヤ_Agitato_"` (no `resume_shop` needed).
