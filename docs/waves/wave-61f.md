# Wave 61F — Fix `popup_reward` (`class_card_receipt`) `planned_tap: null` on Icon-Prefixed Card Reveal Under Fading P-Item Banner (Run #21 W6)

## Goal

Fix Run #21 (`20261228-110403-初-legend-葛城リーリヤ_Agitato_`) W6 step 337–340 stop (`stopped safely: screen=popup_reward had no planned tap 4 times`) when a confirmed skill-card acquisition reveal (`エキサイト+`) appears under a fading challenge P-item banner (`【高難易度】` / `授業終了時、`) and OCR prefixes the lower card-header banner with the card-type icon glyph (`田エキサイト+`).

## Commit SHA

`pending` (branch `t3/wave-61f-card-reveal-pitem-banner`)

## Root Cause

1. On `/tmp/run21_agitato_scene.json` (`/tmp/run21_agitato_end.jpg`), the `授業` HUD + fading `【高難易度】` / `授業終了時、` P-item banner + single card tile (`エキサイト`) causes Rust `classify.rs` to classify the screen as `popup_reward` with cue `class_card_receipt`.
2. Immediately below the card tile, OCR reads the upper card plate as `"エキサイト+"` (`button`, secondary) and the lower description header bar (which has a small card-type icon glyph) as `"田エキサイト+"` (`text`).
3. Because `"田エキサイト+"` carries the 1-char icon prefix, Rust `classify.rs` did not match it in `catalog.card_entries`, leaving `info.acquired_card = None` while still emitting `cues = ("class_card_receipt",)`.
4. In `server/gk/agent/produce.py`, `_class_card_receipt_match()` only trusted `info.acquired_card` for `"class_card_receipt" in info.cues`, returned `(None, [], True)`, and immediately returned `planned_tap=None` via `if explicit_cue: return result`. Its `pitem_popup` fallback branch also required exact `resolve.rules_canonical("card", e.text)` on the lower banner.

## Key Changes

- **`server/gk/agent/produce.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or card/item names):
  - Extracted shared `_centered_class_card_pair(tile, *, require_tile_text)` inside `_scout_live_scene` and reused it in both the `"class_card_receipt" in info.cues` branch (when `info.acquired_card is None`, guarded by `len(tiles) == 1`, `not v.dialog`, and `not _is_blocked_reward_view(v)`) and the `pitem_popup` fallback branch (eliminating duplicated centered-title matching).
  - Resolves a unique centered `(upper, lower)` pair below the single card tile where `upper` canonically resolves to a card matching `tile`'s base name (when present) and `lower` strictly below `upper` matches via exact canonical resolution or `_matches_banner_title(lower.text, cand)` (allowing 1–2 char OCR icon prefixes while rejecting `+` upgrade mismatches).
  - Preserves all existing fail-closed invariants: still requires confirmed prior `card_pick` (`confirm_card`) history matching the exact card, `st.deck.count(name) == before.count(name) + 1`, `v.ts > prior["ts"]`, no dialog/danger/blocked reward controls, and no card-action announcement.
- **`server/tests/agent/test_reward_transitions.py`**:
  - Added `test_run21_w6_class_card_receipt_with_icon_prefix_and_pitem_banner` covering the exact Run #21 W6 scene replay (positive `dismiss_popup` + `receipt_only=True` + `ProduceGuard.check_tap == "allow"`) and 7 fail-closed negative cases (no history, wrong deck count, mismatched prior pick, `+` suffix mismatch, tile mismatch, `受け取る` button present, danger dialog).

## Verification / Replay Results

- **Saved Scene Replay (`/tmp/run21_agitato_scene.json`):**
  - `produce.inspect_produce_screen(v)`: `kind='popup_reward'`, `cues=('class_card_receipt',)`
  - `produce.scout_scene(v, restored_state)`: `recommendation={'action': 'dismiss_popup', 'receipt_only': True, 'acquired_card': 'エキサイト+'}`, `planned_tap={'label': '田エキサイト+', 'point': [0.50465, 0.68015], 'reason': 'advance confirmed class card receipt'}`
  - `ProduceGuard().check_tap(v, '田エキサイト+', 'advance confirmed class card receipt')`: `decision == 'allow'`
  - `produce_play(dry_run=True, resume_campaign="20261228-110403-初-legend-葛城リーリヤ_Agitato_")`: `'dry_run: matching campaign checkpoint'`
  - Without prior `confirm_card` history: `planned_tap is None` (fail-closed)
- **Tests & Checks:**
  - `pytest server/tests/agent/test_reward_transitions.py -k "pitem or card_popup or passive or run21 or class_card_receipt" -q`: passed
  - `python3 tools/check_policy_tags.py`: passed
  - `git diff --check`: clean

## Next Steps

- Resume Run #21 (`20261228-110403-初-legend-葛城リーリヤ_Agitato_`) through the guarded controller.
