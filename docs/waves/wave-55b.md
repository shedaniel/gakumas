# Wave 55B: Fix W11 `week_schedule` `incomplete week_schedule HUD` on Split Stamina & Polluted Stat (`Run #15`)

## Goal

Diagnose and fix Live Run #15 (`20261226-115924-初-legend-花海佑芽_The_Rolling_Riceball_`) W11 `week_schedule` emitting `{"kind": "wait_activity", "reason": "incomplete week_schedule HUD"}` on steps 76–85 even though all HUD fields (`最終まで 7週`, `22/44`, `470`, `Vo 887 / Da 540 / Vi 612`) and activities (`おでかけ`, `活動支給`, `休む`) are cleanly visible.

## Commit SHA

`pending` (branch `t3/fix-w11-week-schedule-hud`)

## Root Cause

Two interacting bugs caused the W11 pause:

1. **Split top-HUD stamina OCR (`"22"` + `"/44"`):** On `/tmp/run15_ume_w9_scene.json`, PP-OCR split `22/44` into two horizontally adjacent text boxes (`"22"` at `[0.4574, 0.0406, 0.0704, 0.026]` and `"/44"` at `[0.5093, 0.0448, 0.0889, 0.0219]`). `crates/gk-produce-ui/src/screen/week.rs::parse_stamina_from_elements` only matched single-element `cur/max` or slash-misread tokens, returning `(None, None)`, and `produce._reread_week_stamina` did not match split tokens either. This immediately triggered `growth.incomplete_schedule_hud` on steps 76–77 even when all three stats matched `887/540/612`.
2. **Single-frame upward OCR misread (`Da 540 → 640`) stuck in `state.stats`:** On step 78, a single-frame OCR misread bumped `da` from `540` to `640` (`+100 <= 450`, accepted immediately by `StatFilter`). On subsequent frames and on resume from the saved checkpoint (`da: 640`), full-frame OCR and all three unmasked multi-scale crops (`2x/3x/4x`) in `growth.missing_map_stats` unanimously read `540`, but `missing_map_stats` discarded all `v < cur` candidates on `week > 1`, leaving `StatFilter` in `pending_drop` (`stats_suspect = {"da": 540}`) and `growth.incomplete_schedule_hud` returning `True`.

## Key Changes

- **`crates/gk-produce-ui/src/screen/week.rs`:**
  - Added anchor-relative `parse_split_stamina_from_elements` (zero hardcoded coordinates; gated by `is_top_hud_bar_item(..., true)` and box-relative vertical/horizontal adjacency, failing closed on conflicting readings) handling `"22"` + `"/44"`, `"22/"` + `"44"`, and `"22"` + `"/"` + `"44"`.
  - Wired `parse_split_stamina_from_elements` into `parse_stamina_from_elements` (before slash-misread fallback), `parse_ppoints_from_elements` (`stamina_anchor` so the left stamina token is never mistaken for P-points), and `visit_budget` (strictly below the split stamina row for W17).
- **`server/gk/agent/growth.py` & `server/gk/agent/produce.py`:**
  - Extended `growth.missing_map_stats` to allow a verified downward correction of a stale `state.stats` axis on `week > 1` **only** when full-frame OCR explicitly reads `parsed_val < cur`, `parsed_val` is neither a prefix nor suffix digit truncation of `cur`, `>= 3` independent multi-scale/mask crops read `parsed_val` with strict majority, and zero crops read `cur`.
  - Updated `growth.apply_map_stats` to skip injecting duplicate stat/`/cap` elements when the matching text is already present in the column.
  - Updated `_scout_live_scene` in `produce.py` to re-seed `state.stats[axis]` / `state._stat_filter` and clear `state.stats_suspect[axis]` when `missing_map_stats` returns a verified downward correction.
- **Tests:**
  - `crates/gk-produce-ui/tests/screen_tests.rs`: `test_w11_split_stamina_top_hud_parses_stamina_ppoints_and_stats` (exact Run #15 W11 scene, `"22/"`+`"44"` W17 `visit_budget`, `"22"`+`"/"`+`"44"`, plus negative fail-closed tests for body-row numbers and distant tokens).
  - `server/tests/agent/test_growth_handoff.py`: `test_run15_w11_split_stamina_and_corroborated_da_drop_plans_activity` and `test_missing_map_stats_downward_correction_fails_closed_on_truncation_or_disagreement`.

## Verification

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **179 passed, 0 failed, 0 warnings** (`21` unit + `52` guard + `81` screen + `25` training_receipt).
- `cargo build --profile dev-release -p gk-py`: built cleanly (`0 warnings`).
- **Read-only Run #15 W11 resume verification** (`campaign_state.restore` + `_scout_live_scene` with real `Reader()` on `/tmp/run15_ume_w9_scene.json` + `/tmp/run15_ume_w9_end.jpg`, zero game taps):
  - `BEFORE`: `week=11, stamina=22/44, p_points=470, stats={'vo': 887, 'da': 640, 'vi': 612}`
  - `AFTER`: `week=11, stamina=22/44, p_points=470, stats={'vo': 887, 'da': 540, 'vi': 612}, stats_suspect={}`
  - `recommendation`: `allowance` (`活動支給`, score `18403.0`, ahead of `rest` `15522.25` and `outing` `15225.25`)
  - `planned_tap`: `{'label': '活動支給', 'point': [0.6111, 0.8438]}`
  - `ProduceGuard.check_tap`: `decision == "allow"`
- Targeted pytests (`test_growth_handoff.py`, `test_campaign_state.py`, `test_produce.py` HUD/stamina filters): all passed.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Rebuild `gk-py` on the live box (Rust `gk-produce-ui` was modified), restart `gk-gateway`, and resume Live Run #15 from W11.
