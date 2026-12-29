# Wave 70H — Fix W11 `week_schedule` HUD Recovery on Occluded Prompt (Run #28)

## 1. Goal

Fix Live Run #28 (`20261229-195107-初-legend-氷渡香名江_メタモルフォーゼ_`, W11 `week_schedule`, steps 66–75) pausing 10× with `wait_activity: incomplete week_schedule HUD` and safely stopping on `/tmp/run28_meta_paused7.jpg`, in pure Python with zero Rust changes and zero hardcoded coordinates or idol/card names.

## 2. Commit SHA

`pending` (branch `t3/wave-70h-w11-hud-recovery`)

## 3. Root Cause & Key Changes

- **Root cause:** On Run #28 W11 step 75 (`/tmp/run28_meta_paused7_scene.json` + `/tmp/run28_meta_paused7.jpg`), `growth.missing_map_stats()` + `growth.apply_map_stats()` already recovered all three stats cleanly (`Vo=770, Da=395, Vi=1022`) from the clipped/merged full-frame boxes (`70`, `3951022`), and `parse_week_status()` already read `week=11` and `stamina=24/30`. However, full-frame OCR dropped the single-digit `0` P-points pill (`ws.p_points=None`), AND the white prompt `行動を選択してください` was partially occluded on the left by the idol's apron and read as `を選択してくだ`. While `_reread_week_banner()` and `growth.missing_map_stats()` already used `_is_week_schedule_view(v)`, both `_reread_week_stamina()` and `_week_p_points_crop_plan()` still checked a duplicated literal cue tuple containing `"行動を選択"`. Consequently `_week_p_points_crop_plan()` returned `None`, skipping the stamina-anchored crop re-OCR (which reads `'0'` cleanly at `scale=3`), leaving `ws.p_points=None` so `growth.incomplete_schedule_hud()` stayed `True` and `_week_hud_fallback_info()` held fail-closed for 10 frames.
- **Changes (`server/gk/agent/produce.py`):**
  - Extracted DRY `_TOP_HUD_REREAD_CUES` + `_has_top_hud_reread_context(v)` combining `not v.dialog` with `_is_week_schedule_view(v)` and the picker/consult cues (`受け取る`, `特別指導`, `特别指導`, `相談`, `カスタマイズメニュー`).
  - Wired `_has_top_hud_reread_context(v)` into both `_reread_week_stamina()` and `_week_p_points_crop_plan()`, preserving all fail-closed guards (dialogs, non-HUD screens, and unparseable crop OCR remain rejected).
- **Tests (`server/tests/agent/test_produce.py`):**
  - Added `test_wave70h_occluded_prompt_week_schedule_recovers_p_points_and_stamina` (positive regression for occluded `を選択してくだ` prompt recovering `p_points=0` at `scale=3` and clipped `/30` stamina).
  - Added `test_wave70h_top_hud_reread_context_fail_closed_negatives` (dialog overlay, non-HUD `unknown` screen, and unparseable crop OCR `"O"`/`""` all remain strictly fail-closed).

## 4. Verification Results

- **Isolated Live Run #28 saved-frame replay** (`/tmp/run28_meta_paused7_scene.json` + `/tmp/run28_meta_paused7.jpg` + `20261229-195107-初-legend-氷渡香名江_メタモルフォーゼ_.json` in-memory with real `Reader()` + `scout_scene()`):
  - Recovered complete W11 HUD: `week=11`, `stats={'vo': 770, 'da': 395, 'vi': 1022}`, `stamina=24/30`, `p_points=0`, `growth.incomplete_schedule_hud == False`.
  - Planned anchored tap: `活動支給 @ [0.61105, 0.8427]` (`allowance`, mean final eval `17,419.9`, `_anchored_tap == True`, `ProduceGuard.check_tap == "allow"`).
- **Targeted pytest:** `test_produce.py -k "wave70h or reread_week"` — verified passing.
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` — both clean.

## 5. Next Steps

Resume Live Run #28 from W11 through the guarded controller and run full test suite + Critic review before pushing to `origin/main`.
