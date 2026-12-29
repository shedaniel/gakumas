# Wave 67E — Sanitize Challenge P-Item Slot-Badge `$30` OCR Misread

## Goal
Fix the Live Run #26 Step 10 (`20261229-071343-初-legend-氷渡香名江_メタモルフォーゼ_`) `slot20` Challenge P-item scrape abort (`unexpected screen during the inventory scrape: 「氷渡香名江メタモルフォーゼ」 通常・SPレッスン上限 | ④30 | $30 | 30 | 合計④）+90`) and ensure re-enqueuing `produce-play` while parked on `チャレンジPアイテム選択` cleanly dismisses the picker back to `step2_support` without manual input. Pure Python only (zero Rust changes, zero hardcoded coordinates or item names).

## Commit SHA
`pending` (branch `t3/wave-67e-slot20-challenge-item-scrape`)

## Root Cause
On the `チャレンジPアイテム選択` screen (`/tmp/run26_meta_paused2_scene.json`), OCR read the `チャレンジPアイテム選択` heading cleanly (`score: 0.993`), and `slot20.challenge_picker()` already parsed the picker. However, OCR misread the circled-up-arrow icon `↑` on equipped slot 2's bonus badge (`↑30`) in the top pink Challenge P-item banner as `$30` (`box=[0.4574, 0.1875, 0.0926, 0.026]`). `ProduceGuard` (`crates/gk-produce-ui/src/guard.rs::price_jpy`) flagged `$30` as `real_money`:
1. `inventory.Scraper.read()` (called by `slot20.Writer.read()`) hit 3 consecutive strikes on the static header and aborted with `unexpected screen during the inventory scrape`.
2. `produce.inspect_produce_screen()` classified the parked picker as `kind="danger"` (`real_money`) instead of `kind="setup_wizard"` (`challenge_item_picker`), blocking `produce-play` from dismissing it via `cancel_setup_picker` (`Y キャンセル`).

## Key Changes
- **`server/gk/agent/slot20.py`**:
  - Added pure, strictly fail-closed `sanitize_challenge_badge_scene()` / `sanitize_challenge_badge_view()` backed by anchor-derived `_challenge_badge_misread_band()` and `_challenge_badge_currency_replacement()`: rewrites ONLY `text`/`icon` elements matching `^[$＄¥￥](10|20|30|40|50)$` inside the anchor-derived Challenge P-item banner band (left of `通常・SPレッスン上限` + `合計 +N` on `challenge_picker`, or right of `challenge_anchor` on setup steps) to `↑N`, and refuses to sanitize whenever any `dialog` or billing/shop/gacha/jewel cue (`購入`, `課金`, `ショップ`, `ガシャ`, `ジュエル`, `円`, etc.) is present.
  - Added `_ChallengeBadgeGuardProxy` for `slot20.Writer` (`inv.Scraper`, `Writer.tap()`, `Writer._cancel_picker()`) and wired `sanitize_challenge_badge_scene()` into `_equipped_challenge_slots()`.
- **`server/gk/agent/produce.py`**:
  - Applied `slot20.sanitize_challenge_badge_view()` in `inspect_produce_screen()`, `guarded_tap()`, and the main-loop scene-level danger gate so a parked `チャレンジPアイテム選択` screen with a `$30` slot badge classifies cleanly as `setup_wizard` (`challenge_item_picker`) and dismisses via `cancel_setup_picker` (`Y キャンセル`).
- **`server/tests/agent/test_slot20.py`**:
  - Added Wave 67E unit tests covering the exact Live Run #26 `$30` replay in `slot20.Writer.read`/`tap`, `produce-play` startup dismissal of the parked picker (`inspect_produce_screen` + `scout_scene` + `guarded_tap`), and negative fail-closed guards (dialog, billing cues, non-bonus prices, out-of-band, button kind, unrelated screen).

## Verification
- Replayed `/tmp/run26_meta_paused2_scene.json`: `sanitize_challenge_badge_scene` rewrites `$30 → ↑30`, `ProduceGuard.classify` returns `dangerous=False`, `check_tap("決定")` and `check_tap("Y キャンセル")` return `allow`, and `produce.scout_scene` returns `setup_wizard` / `cancel_setup_picker` (`Y キャンセル`).
- Targeted pytest (`server/tests/agent/test_slot20*.py`): `75 passed` (`3/3` new Wave 67E tests passed; 1 unrelated pre-existing live-data failure in `test_live_hakusen_memories_resolve_to_logic_when_data_present` due to re-scraped `/media/gakumas/data/inventory/memories.json`).
- `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` (clean).

## Next Steps
- Resume live `produce-play` from the parked `チャレンジPアイテム選択` screen and follow up with a Rust-side parity port in `crates/gk-produce-ui/src/guard.rs` in a dedicated non-live-ops wave.
