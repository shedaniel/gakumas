# Wave 71H — Fix Passive `[gacha]` Guard False Positive on `rental_picker` User-Generated Names/Bios (Run #30)

## Goal
Fix Live Run #30 Step 44/45 (`20261230-032423-初-legend-藤田ことね_ガラクタロード_`, `/tmp/run30_kotone_paused5.{jpg,json}`) where `ProduceGuard.classify()` raised `GUARD BLOCKED [gacha]` on a friend's bio (`ガチャ禁ができそうでできない`) inside `rental_picker`, and verify fresh `produce-play` (no `resume_campaign`) starting directly on `rental_picker` cleanly continues searching for `s_card-3-0105` (`私を楽しませろ`). Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or player/card/idol names).

## Commit SHA
`pending` (branch `t3/wave-71h-rental-picker-bio-gacha`)

## Root Cause
- In Live Run #30 Step 45 (`events.jsonl` `scene-075.jpg`), after `scroll 5` in `rental_picker`, the partially scrolled top friend row (`あち`) had its `PLv 70` label clipped at the top edge and OCR'd as `"PLV /U"` (no digits), directly above bio `"ガチャ禁ができそうでできない"` at `y=0.4562`.
- Rust `crates/gk-produce-ui/src/guard.rs::is_passive_rental_friend_bio()` only exempted a `text` element when a `PLv <digits>` anchor (`has_plv_token`) was detected directly above it within `[py + 0.5*ph, py + 3.5*ph]` and `|ix - px| <= 0.6*pw`. Any scrolled/OCR-clipped `PLv`, wrapped bio line, or user-generated player name on the left containing `ガチャ`/`ガシャ` missed that per-row check and tripped `ProduceGuard.classify()` (`category="gacha"`), which then caused `produce_play`'s immediate scene danger gate to log `GUARD BLOCKED [gacha] tap='ガチャ禁ができそうでできない' (scene danger gate (gacha))` and abort.
- `inspect_produce_screen()` also called Rust `inspect_produce_screen()` directly without Python passive-gacha sanitization, so such frames were classified as `"danger"` instead of `"setup_wizard"` (`rental_picker`).

## Key Changes
- **`server/gk/agent/produce_guard.py`**:
  - Added DRY, strictly fail-closed `_verified_rental_picker_list_bounds()`, `_is_passive_rental_gacha_text()`, `_sanitize_passive_gacha_text()`, `sanitize_rental_picker_passive_gacha_items()`, and `sanitize_rental_picker_passive_gacha_view()`, wired into `_guard_items()`.
  - Verifies an unmistakable, non-dialog `rental_picker` screen purely from detected structural anchors (zero hardcoded pixel coordinates): `PLv\d+` rows, bottom `キャンセル`/`決定` (or `編成詳細` + `キャンセル`/`決定`) strictly below `PLv`, `>= 2` rental-picker structural cues (`レンタルサポート`/`レンタルカード`/`フレンド`/`リスト更新`/`プラン適正`/`スキルカードサポート`/`フォロー` button/top stat bar/`編成詳細`), zero gacha/spend/jewel/AP/destructive buttons, and zero real gacha/spend/jewel/AP/destructive screen cues or real-money prices anywhere on screen.
  - Strips ONLY `ガチャ`/`ガシャ` tokens from non-button `text` elements strictly inside the anchor-derived `[list_top_y, bottom_bar_y]` friend list region (preserving all other text so any non-gacha danger in the same text still blocks, and never sanitizing `label_raw` in `check_tap()`).
- **`server/gk/agent/produce.py`**:
  - Wired `sanitize_rental_picker_passive_gacha_view()` into `inspect_produce_screen()` so verified `rental_picker` frames with passive friend `ガチャ`/`ガシャ` text classify as `setup_wizard` (`rental_picker`), not `danger`.
  - Added `_safe_rental_tap_label()` and used it across all 3 `select_rental_card` branches in `_plan_rental_picker()` so raw user-generated names/bios matching `FORBIDDEN_TAPS` are never emitted as `planned_tap["label"]`.
- **`server/tests/agent/test_rental_picker.py`**:
  - Added `test_wave71h_rental_picker_passive_gacha_bio_and_name_fail_closed` (exact Step 45 `PLV /U` + `ガチャ禁ができそうでできない` bio, player-name `ガチャ禁ができそうでできない`, `_plan_rental_picker` tap-label safety, and 7 negative fail-closed checks: forbidden tap label, dialog, `ガシャを引く`/`10連`/`提供割合`/`有償ジュエル`/`購入` cues, `ガチャ` button, header `ガチャ` text, non-gacha danger in bio, real gacha screen).
  - Added `test_wave71h_run30_paused5_and_step45_replay` replaying `/tmp/run30_kotone_paused5_scene.json` and Run #30 Step 45 evidence with fresh `ProduceState` (`s_card-3-0105` `私を楽しませろ`).

## Verification
- `pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce_guard.py -q`: **`81 passed`**.
- `pytest server/tests/agent/test_produce.py -k rental -q`: **`13 passed`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Rust modified: **No**.

## Next Steps
- Review and integrate Wave 71H into `main`, then start fresh `produce-play` directly on the parked `rental_picker` screen to continue searching for `s_card-3-0105` (`私を楽しませろ`).
