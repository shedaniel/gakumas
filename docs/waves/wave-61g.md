# Wave 61G: Fix P-Drink Reveal Overlay with Support-Toast Icon Tile Over `card_pick` (Run #21 W7)

## Goal

Unblock Run #21 (`20261228-114021-初-legend-葛城リーリヤ_Agitato_`) W7 step 68, where a P-drink acquisition reveal overlay (`ミックススムージー`, OCR `ミックススムージ` + `手札をすべて入れ替える 体力回復2`) rendered on top of a dimmed `card_pick` screen (`受け取る` dim, `カード除去` dim, `再抽選` secondary) stalled 4 times as `card_pick` (`no verified skill card tile`).

## Commit SHA

Pending commit on branch `t3/wave-61g-drink-reveal-over-card-pick` (pure Python — zero Rust changes).

## Root Cause

Replaying `/tmp/run21_agitato_w6_scene.json` (and inspecting `/tmp/run21_agitato_w6_end.jpg`) showed:

1. `inspect_produce_screen(v)` classified the dimmed background as `card_pick` (`cues=('カード除去',)`), and `scout_scene()` routed to `_card_pick_drink_overlay(v, cp)` — which already matched `supply.drink_titles()` (`ミックススムージ` → `ミックススムージー`) and `_drink_effects_match()` (`True` for `['手札をすべて入れ替える', '体力回復2']`).
2. However, the tile detector emitted a single tiny unnamed false-positive `tile` (`class="card"`, `text=""`, `ref=None`, `box=(0.0593, 0.3646, 0.0889, 0.05)`) on the left-margin icon of the dimmed support-card trigger toast above the drink reveal banner (`アクティブスキルカード獲得時、ダンス上昇...`).
3. `_card_pick_drink_overlay()` rejected that tile because its horizontal-alignment check only permitted a centered P-drink bottle tile aligned with `title` and `confirm_el`.

## Key Changes

- [server/gk/agent/produce.py](../../server/gk/agent/produce.py):
  - In `_card_pick_drink_overlay()`, resolved the verified P-drink reveal `title` first and added a strictly fail-closed `_is_support_toast_icon_tile(tile)` filter that ignores only tiny unnamed, unreferenced left-margin support-toast icon tiles (`not _clean(tile.text)`, `tile.ref is None`, `box[0] <= 0.12`, `box[2] <= 0.11`, `box[3] <= 0.08`, strictly above `title.box[1] + 0.02`).
  - Preserved all existing fail-closed guards: dimmed `受け取る`, zero parsed `cp.candidates`, no dialog/picker/overflow/confirm/spend blockers, canonical P-drink title + verified effect text, and rejection of any named, ref-bearing, card-sized, off-center, or below-banner tiles.
  - Zero Rust changes, zero hardcoded coordinates or drink names.
- [server/tests/agent/test_reward_transitions.py](../../server/tests/agent/test_reward_transitions.py):
  - Added `test_w7_card_pick_drink_reveal_support_toast_icon_run21_smoothie`: exact Run #21 W7 `seq=27488` replay (`scout_scene` + `ProduceGuard.check_tap == "allow"` + stacked two-toast variant + `produce_play` `resume_campaign` dry-run and live 1-step tap) plus fail-closed negative tests (real 3-card `card_pick`, named/ref/card-sized tiles, missing effect text, dialog present, danger dialog).

## Verification

- Saved Run #21 W7 scene replay (`/tmp/run21_agitato_w6_scene.json` + restored `20261228-114021-初-legend-葛城リーリヤ_Agitato_`):
  - `scout_scene`: `screen="popup_reward"`, `parsed={"drink": "ミックススムージー"}`, `recommendation={"action": "dismiss_popup", "drink": "ミックススムージー"}`, `planned_tap={"label": "ミックススムージ", "point": [0.50005, 0.6818], ...}`.
  - `ProduceGuard.check_tap`: `decision == "allow"`.
  - Isolated `produce_play(dry_run=1, resume_campaign=...)`: `"dry_run: matching campaign checkpoint"`; `dry_run=0`: 1 tap on `ミックススムージ` at `(0.50005, 0.6818)`.
- Targeted pytest:
  - `server/tests/agent/test_reward_transitions.py -k "drink or pdrink or smoothie or run21" -q`
  - `server/tests/agent/test_produce.py -k "card_pick_drink_reveal" -q`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Resume Run #21 W7 via the guarded controller (`resume_campaign=20261228-114021-初-legend-葛城リーリヤ_Agitato_`).
