# Wave 72W: Fix Split-Button P-Drink Effect Row Matching on `おでかけ` Reveal

## Goal
Diagnose and fix the live Speedrun Idol #3 (`篠澤広【光景】`) W11 `おでかけ` pause (`step 13: stopped safely: screen=popup_reward had no planned tap 4 times`, `action="dismiss_popup"`, `cues=["pitem_popup"]`, `planned_tap=null`) immediately after picking P-drink `厳選初星ブレンド` (`受け取る`).

## Commit SHA
`pending` (amended onto branch `t3/wave-72w-outing-drink-reveal`)

## Root Cause
On the post-`drink_pick` P-drink acquisition reveal banner (`/tmp/speedrun_paused22.{jpg,json}`, `20261230-173946-初-legend-篠澤広_光景_.jsonl`), the white effect strip directly below the golden `厳選初星ブレンド` (`kind="button", state="primary"`) banner was split by the inline やる気 icon into two horizontally aligned `kind="button", state="secondary"` elements:
- `以降、ターン終了時、` (`box=[0.1019, 0.7031, 0.3722, 0.0469]`)
- `やる気+1` (`box=[0.4741, 0.7031, 0.4259, 0.0469]`)

Because `supply.drink_effects()` in `server/gk/agent/supply.py` only grouped `e.kind == "text"` elements into horizontal rows (to prevent background `終了` buttons on `相談` screens from corrupting `text` rows), the two side-by-side secondary-button fragments were never joined into `"以降、ターン終了時、やる気+1"`. As a result, `_standalone_drink_reveal()` failed closed and returned `None`, leaving `popup_reward` with `planned_tap=None`.

## Key Changes
- **`server/gk/agent/supply.py` (`drink_effects`)**: Extracted a DRY local `_add_grouped_rows(els)` helper and preserved the existing `text`-only row grouping untouched (so background `終了` buttons still never corrupt `text` rows), while additionally grouping non-primary, non-dim, non-disabled `button` strip fragments aligned within the drink title banner's horizontal span (`[tx - 0.05, tx + tw + 0.05]`). Pure Python, zero Rust changes, zero hardcoded drink/idol names or pixel coordinates.
- **`server/tests/agent/test_produce.py`**: Added `test_wave72w_supply_drink_effects_split_button_row_and_fail_closed` and `test_wave72w_outing_drink_reveal_and_saved_paused22_replay` covering split secondary-button row matching, text-row isolation against background `終了`, fail-closed negatives (`dim`/`disabled`/`primary` buttons, out-of-span buttons, mismatched effect numbers, picker `受け取る` button), and isolated `campaign_state.restore()` + `produce_play(resume_campaign=...)` replay of `/tmp/speedrun_paused22_scene.json`.

## Verification / CRN Results
- Targeted tests (`test_produce.py -k "wave72w or wave72k"`): passed (`test_wave72w_supply_drink_effects_split_button_row_and_fail_closed`, `test_wave72w_outing_drink_reveal_and_saved_paused22_replay`, `test_wave72k_consult_drink_receipt_event_choice_dismisses_and_resumes`).
- Saved-frame `/tmp/speedrun_paused22_scene.json` replay with `campaign_state.restore()` + `produce.scout_scene()` + `ProduceGuard().check_tap()`: plans anchored `dismiss_popup` on `厳選初星ブレンド` (`[0.50005, 0.6818]`) with `ProduceGuard == "allow"`, and `produce_play(resume_campaign=...)` dismisses cleanly.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps
- Critic review and push `t3/wave-72w-outing-drink-reveal` to `origin/main` alongside live Speedrun Idol #3 (`篠澤広【光景】`) W11 continuation.
