# Wave 76U — Fix `popup_reward` class card receipt with icon-noisy `授業` header and icon-prefixed banner

## Goal and commit

Fix `PopupRewardHandler` (`server/gk/agent/handlers/popup_reward.py`) returning `planned_tap=None` 4 consecutive times on the W2 confirmed `励まし` card acquisition reveal popup under the fading `【高難易度】授業終了時、` Challenge P-item banner (`20270101-032652-初-legend-葛城リーリヤ_白線_`, steps 129–132, `/tmp/live_paused14.jpg`, `/tmp/live_paused14_scene.json`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76u.md`.

## Root cause

After step 127 confirmed `励まし` (`card_pick`, `action="confirm_card"`, `pick="励まし"`, `deck.count("励まし")` incremented `0 -> 1`) and step 128 waited on the pre-reveal Challenge P-item banner (`wait_reward_transition`, `passive P-item trigger toast`), steps 129–132 (evidence frames `ev[825]..ev[850]` and `/tmp/live_paused14_scene.json`) displayed the `励まし` card reveal under the fading `【高難易度】授業終了時、` banner:
- Top-left HUD activity badge was OCR'd as `button: "授業 三"` (`state="secondary"`, `[0.0444, 0.0292, 0.2222, 0.0917]`), merging the purple classroom-whiteboard icon below `授業` as trailing `三` (`授業 。三` on step 127).
- Lower card title strip was `button: "因 励まし"` (`state="secondary"`, `[0.1056, 0.6594, 0.7889, 0.0448]`) with `text: "励まし"` (or `button(secondary): "励まし"` on `ev[850]`) directly below `tile(card): "励まし"`.

Because both Rust `classify.rs` (`clean_text(&e.text) == "授業"`) and Python `PopupRewardHandler._class_card_receipt_match()` (`p._clean(e.text) == "授業"`) required exact `"授業"` on the header button:
1. Rust missed `class_card_receipt` and fell back to `popup_reward` with `cues=("pitem_popup",)`, `acquired_item=None`, `acquired_card=None`.
2. Every guard in `_class_card_receipt_match()`'s `pitem_popup` fallback passed except `p._clean(e.text) == "授業"`, so it returned `None`.
3. Downstream `_single_card_popup_match()` required a `primary` button (whereas blue Mental card banner `"因 励まし"` is `secondary`), `_reward_line()` had no `acquired_card` or passive word, and `is_passive_trigger_toast` was false because `tile: "励まし"` was visible — stalling with `planned_tap=None` 4 times.

## Key changes

- **Anchor-relative `授業` header pill recognition (`server/gk/agent/handlers/popup_reward.py`):** Added `_is_class_header_label(text)` (accepting exact `授業` or whitespace-separated `授業` followed by 1–2 non-kana icon-glyph tokens with at most 1 CJK character, rejecting clauses/compounds like `授業終了時、`, `授業 終了`, `授業 確認`, `授業 を`) and `_has_class_header_button(view, tile)` verifying a non-`primary`/non-`dim`/non-`disabled` header button strictly above and left of the centered card `tile` and row-aligned left of the `審査基準` HUD pill when present (folded via `p.ocr_norm.fold_jp_ocr`, zero hardcoded coordinates or card names).
- **DRY banner card lookup (`server/gk/agent/handlers/popup_reward.py`):** Updated `_centered_class_card_pair()` to reuse `p._resolve_card_from_banner_text(lower.text) == cand` alongside `p._matches_banner_title(lower.text, cand)` for icon-prefixed card banners (`因 励まし`, `田エキサイト+`) while preserving strict `+` upgrade parity and `confirm_card` + `offer_deck` count +1 + timestamp monotonicity checks.
- **Fail-closed follow guard (`server/gk/agent/produce.py`):** Added `"フォロー"` to `_REWARD_BLOCKED_WORDS` so follow controls (`フォローする`, `フォロー確認`) remain strictly blocked across all reward popups.
- **Hermetic regression tests (`server/tests/agent/test_reward_transitions.py`):** Added `test_wave76u_class_card_receipt_icon_header_and_icon_banner` covering `_is_class_header_label` unit checks, exact W2 `励まし` replays (`授業 三`, `授業 。三`, `授業 0三`, `授業終了時、` as button, upper `励まし` as button, scale/shift invariance) with `ProduceGuard` and `AccountGuard` authorization checks, step 128 pre-reveal toast wait, and fail-closed negatives (missing/mismatched `confirm_card`, wrong deck count, stale ts, `+` mismatch, tile mismatch, non-header text/state/geometry, and modal/confirm/purchase/delete/follow/picker controls).
- **Docs (`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-76u.md`):** Recorded the top-left `授業` whiteboard-icon OCR artifact and wave summary.

## Verification

- Offline replay of `/tmp/live_paused14_scene.json` and all 11 live evidence frames `ev[821..850]` (steps 128–132) against `20270101-032652-初-legend-葛城リーリヤ_白線_.json`:
  - `ev[821]` (step 128 toast): `wait_reward_transition`, `planned_tap=None`.
  - `ev[825..850]` (steps 129–132) & `/tmp/live_paused14_scene.json`: `screen=popup_reward`, `recommendation={'action': 'dismiss_popup', 'receipt_only': True, 'acquired_card': '励まし'}`, `planned_tap={'label': '因 励まし', 'point': [0.50005, 0.6818]}`, `_anchored_tap=True`, `deck.count('励まし') == 1`, `ProduceGuard == "allow"`, `AccountGuard == allowed (authorized, cap={'kind': 'advance_reward'}, lease='in_produce')`.
- `pytest -q server/tests/agent/test_reward_transitions.py server/tests/agent/test_produce_guard.py server/tests/agent/test_account_guard.py`: **306 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main`, restart `gk-actions` if required by the orchestrator, and resume the guarded live run of **葛城リーリヤ【白線】** from W2.
