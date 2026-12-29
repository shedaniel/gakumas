# Wave 65H — Fix Unlabeled In-Produce Earned Skill-Card Receipt Overlay (Run #25 W15)

## Goal
Fix Live Run #25 (`20261229-024538-初-legend-葛城リーリヤ_Agitato_`) W15 post-`授業` Step 86 abort (`In-produce transition limit reached (54/54) · unclassified scene (最終まで 3週 | 審查基準 950 | 夏夜に咲く思い出+ | 36/36 | 125)`) in pure Python (no Rust changes, no hardcoded card names or coordinates) while keeping `card_pick`, `event_choice`, `week_schedule`, dialogs, and danger screens strictly fail-closed.

## Commit SHA
`pending` (branch `t3/wave-65h-unlabeled-event-card-receipt`)

## Key Changes
- **Shared DRY card-receipt layout helper (`server/gk/agent/produce.py`):**
  - Generalized Wave 63D's `_consult_card_receipt_layout()` into a shared `_card_receipt_overlay_layout(v, *, cs=None, expected_name=None, require_consult_header=True)` (reusing `_resolve_card_from_banner_text()`, `_matches_banner_title()`, `_card_reveal_effects_match()`, `parse_event_screen()`, and `supply.effect_matches()`).
  - Kept `_consult_card_receipt_layout()` as a thin wrapper (`require_consult_header=True`) and added `_unlabeled_card_receipt_layout(v)` (`require_consult_header=False`) with strict fail-closed guards:
    - Rejects `v.dialog`, consult modals, `_CONSULT_RECEIPT_FORBIDDEN_WORDS`, and `_is_blocked_reward_view(v)`.
    - Requires exactly 1 card tile on screen (`tile_class == "card"`) centered in the reveal band, 1 matching resolved masterdata card title banner in the lower-mid band, no other `primary` button, no actionable non-dim buttons (`決定`, `選択`, `交換`, `削除`, `強化`, `終了`, `再挑戦`, `再抽選`, `スキップ`, `キャンセル`, `受け取`, schedule activities, etc.), no event controls/choices, corroborating below-banner effect text from `rulelang.card_db()`, and at least one produce HUD (`最終まで`/`中間まで`/`審査基準`/`審查基準`/`<N>週`) or `NEW` badge cue.
- **Classifier promotion (`inspect_produce_screen()` in `server/gk/agent/produce.py`):**
  - Promotes non-dangerous, non-dialog, non-consult `unknown` / `event_choice` views matching `_unlabeled_card_receipt_layout(v)` to `popup_reward` with `cues = ("card_popup",)` and `acquired_card = canonical_name`, so existing `popup_reward` handling records the gained card once and plans a guarded dismiss tap via `_reward_line()` / `_single_card_popup_match()`.
- **Tests (`server/tests/agent/test_reward_transitions.py`):**
  - Added `test_wave65h_run25_w15_unlabeled_event_card_receipt_replay` (positive Run #25 W15 `夏夜に咲く思い出+` replay including icon-prefixed banner, unlabeled glowing tile, `ProduceGuard.check_tap == "allow"`, and isolated `tmp_path` `resume_campaign` dry/live replay) and `test_wave65h_unlabeled_card_receipt_fail_closed_negatives` (`card_pick`, actionable buttons, `event_choice`, `week_schedule`, dialogs, danger, and `unknown` without tile/effects/HUD-or-`NEW`).

## Verification / CRN Results
- **Rust modified:** No (pure Python only).
- **Isolated `tmp_path` Run #25 replay** (`resume_campaign="20261229-024538-初-legend-葛城リーリヤ_Agitato_"` against `/tmp/run25_agitato_paused5_scene.json` + `/tmp/run25_agitato_paused5.jpg`):
  - `inspect_produce_screen` → `popup_reward`, `cues=('card_popup',)`, `acquired_card='夏夜に咲く思い出+'`.
  - `scout_scene` → `dismiss_popup`, records `夏夜に咲く思い出+` (`deck_len 25 → 26`), plans tap `夏夜に咲く思い出+` at `[0.4991, 0.6255]`, `ProduceGuard.check_tap == "allow"`.
  - `produce_play` `dry_run=1` → `dry_run: matching campaign checkpoint` (`0` taps); `dry_run=0` → sends 1 guarded tap `夏夜に咲く思い出+`.
- **Targeted pytest:** `server/tests/agent/test_reward_transitions.py -k "wave65h or consult_card_receipt or unlabeled"` — `5 passed, 78 deselected`.
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` passed.

## Next Steps
- Restart `gk-actions` and resume Run #25 (`20261229-024538-初-legend-葛城リーリヤ_Agitato_`) after Critic review.
