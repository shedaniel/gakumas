# Wave 57B: Fix P-Drink Reveal Overlay with Centered Bottle Tile over `card_pick` (Run #16 W7)

## Goal

Diagnose and fix Live Run #16 (`20261226-162901-初-legend-葛城リーリヤ_Agitato_`) W7 `Da.レッスン` (SP) steps 167–173, where a P-drink acquisition reveal popup (`フレッシュビネガー`) overlaid on the dimmed `card_pick` screen (`受け取る` dim, `カード除去` dim, `再抽選` secondary) alternated between `card_pick` (`wait_reward_tiles`: `no verified skill card tile`) and `popup_reward` (`wait_reward_transition`, `planned_tap=None`) until stopping safely after 4 `card_pick` waits, and verify clean read-only resume (zero game taps).

## Commit SHA

`pending` (branch `t3/fix-drink-reveal-over-card-pick`)

## Root Cause

Replaying `/tmp/run16_agitato_w4_scene.json` (`seq=183108`) and Run #16 W7 steps 164–173 (`20261226-162901-初-legend-葛城リーリヤ_Agitato_.jsonl`) exposed a single strict gate in `server/gk/agent/produce.py::_card_pick_drink_overlay`:

1. After confirming P-drink overflow (`残す`) at step 166, the P-item trigger (`好調効果のスキルカード獲得時、ダンスが200以上の場合`) displayed the P-drink acquisition reveal popup for `フレッシュビネガー` on top of the dimmed W7 `card_pick` screen.
2. On `/tmp/run16_agitato_w4_scene.json`, the tile detector emitted the centered P-drink bottle artwork directly above the `フレッシュビネガー` text banner as a single unnamed tile with `class="card"` (`box=[0.4296, 0.4781, 0.1407, 0.124]`, `text=""`, `detected=0.696`), while `parse_card_offers` returned `candidates=[]`, `supply.drink_titles` matched `フレッシュビネガー`, and `supply.drink_effects` verified both rule lines (`手札をすべてレッスン中強化`, `体力回復3`) as `True`.
3. `_card_pick_drink_overlay(v, cp)` rejected the frame unconditionally via `any(e.tile_class == "card" for e in v.all("tile"))`.
   - When OCR read `"スキルカード獲得時"` from the fading top support toast (steps 168, 170, 171), the early branch in `plan_produce_step` (`card_pick`) fell through to `popup_reward` + `wait_reward_transition` (`planned_tap=None`).
   - When OCR missed `"スキルカード獲得時"` (steps 167, 169, 172, 173), `plan_produce_step` fell through to `card_pick` + `wait_reward_tiles` (`no verified skill card tile`), triggering the 4-wait safe stop.

## Key Changes

Pure Python change — **no Rust crates were modified**.

- **`server/gk/agent/produce.py` (`_card_pick_drink_overlay`):**
  - Replaced the blanket `any(e.tile_class == "card" for e in v.all("tile"))` rejection with anchor-relative single-artwork verification (zero hardcoded pixel coordinates or drink/card/item names):
    - Rejects any multi-tile screen (`len(card_tiles) > 1` or `len(body_tiles) > 1` above `cp.confirm_el`) and any picker/overflow prompt (`選んでください`, `Pドリンク所持上限`, `保持しておく`, `残す`).
    - When a single unnamed tile (`card` or `drink`) appears above `cp.confirm_el`, requires `not _clean(tile.text)`, `tile.box[1] + tile.box[3] <= title.box[1] + 0.02`, horizontal alignment with both `title` (`abs(tile.centre[0] - title.centre[0]) <= max(title.box[2] * 0.5, tile.box[2])`) and `cp.confirm_el` (`abs(tile.centre[0] - cp.confirm_el.centre[0]) <= cp.confirm_el.box[2] * 0.5`), while preserving all existing `v.dialog`, dimmed `受け取る`, unique catalog drink title, verified `rulelang.drink_db()` effect lines, and spend/modal button guards.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_card_pick_drink_reveal_overlay_centered_tile_run16_w7` replaying exact Run #16 W7 `/tmp/run16_agitato_w4_scene.json` (with support toast = steps 168/170/171, without support toast = steps 167/169/172/173, and `tile_class="drink"`), self-contained `campaign_state.restore` + `_scout_live_scene` + `ProduceGuard.check_tap` + `produce_play(resume_campaign=...)`, plus fail-closed negative tests (named/multi/off-center/below-banner tiles, real 3-choice `card_pick`, real 3-choice `drink_pick`, real `drink_overflow`, `v.dialog`, spend/confirm buttons, and missing effect lines).

## Verification

- **Read-only live Run #16 resume verification** (`campaign_state.restore("20261226-162901-初-legend-葛城リーリヤ_Agitato_")` + `_scout_live_scene` + `ProduceGuard.check_tap`, zero game taps):
  - Exact `/tmp/run16_agitato_w4_scene.json` (steps 168/170/171) and no-toast variant (steps 167/169/172/173) both return `screen="popup_reward"`, `parsed={"drink": "フレッシュビネガー"}`, `recommendation={"action": "dismiss_popup", "drink": "フレッシュビネガー"}`, `planned_tap={"label": "フレッシュビネガー", "point": [0.50375, 0.6807], ...}`, `ProduceGuard.check_tap` → `decision="allow"`, and `drinks` unchanged (`['フレッシュビネガー', '厳選初星マキアート', 'リカバリドリンク']`).
- **Pytests** (`GK_DATA=/home/shedaniel/.t3/projects/gakumas/data`, `GK_PY_SO=.../libgk_py.so`):
  - `server/tests/agent/test_produce.py -k "drink_reveal or drink_overlay or card_pick_drink"`: **7 passed**
  - `server/tests/agent/test_reward_transitions.py -k "drink"`: **8 passed**
  - `server/tests/agent/test_produce_screen_rust.py`: **57 passed**
- **Policy tags & formatting:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean

## Next Steps

- Integrate `t3/fix-drink-reveal-over-card-pick` into `main` and resume Live Run #16 through the guarded controller so `フレッシュビネガー` dismisses cleanly back to W7 `card_pick`.
