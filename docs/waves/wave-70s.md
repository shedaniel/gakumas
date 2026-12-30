# Wave 70S — Fix Blank-Tile Pile Picker Probe & `resume_campaign` Open Pile-Picker Resume (Run #29)

## Goal

Fix Live Run #29 W14 Turn 1 (`20261229-234637-初-legend-氷渡香名江_メタモルフォーゼ_`, `/tmp/run29_meta_paused5.{jpg,json}`) failing inside the `初星黒酢` `手札へ移動` pile picker with:

`Failed: 初星黒酢: target ('ひと呼吸+', (0, 0, 0, 0)) not found or unverified in pile picker`

and ensure `produce_play(resume_campaign="20261229-234637-初-legend-氷渡香名江_メタモルフォーゼ_")` can safely resume directly from the open `手札へ移動` pile picker.

## Commit SHA

`pending` (branch `t3/wave-70s-pile-picker-blank-tile`, pure Python, zero Rust changes)

## Root Cause

1. **Unclassified blank-text card tile in `pile_picker_candidates()`:** On `/tmp/run29_meta_paused5.jpg`, the customized `ひと呼吸+` tile (`元気+9`, green custom `3` badge, `+`, `-7` stamina) at `[0.3167, 0.6458, 0.1648, 0.0927]` was detected by perception as `kind="tile", tile_class="card", detected=0.98`, but its icon matcher left `text=""` and `ref=None` due to the overlaid custom/genki badges. `battle_targets.pile_picker_candidates()` only emitted tiles with matching OCR labels or non-empty `tile.text`, so it returned `[]` and never probed the blank card tile.
2. **Overly strict tile membership check in `road._maybe_recover_open_pile_picker()`:** `_maybe_recover_open_pile_picker()` rejected both blank-text card tiles (`t.text == ""`) and isolated low-confidence perception icon mislabels (`ポーズの基本`, `score=0.591` for a basic mental card when 17/18 labelled tiles matched the snapshot pile).
3. **`produce_play(resume_campaign=...)` gap on an open lesson pile picker:** In `produce.py`, `opening == "lesson_or_exam"` only called `_verify_pending_campaign_battle_entry()`, which expects a pre-handoff `week_schedule` entry and returns `None` after `handoff_battle` is already recorded. In addition, `_run_battle()` did not hydrate `r.args["idol"]` from `state.idol` when `resume_campaign` was invoked without an explicit `idol=` argument, which caused `_maybe_recover_open_pile_picker()`'s `cur.get("idol") != r.args.get("idol")` check to fail.

## Key Changes

- [`server/gk/agent/battle_targets.py`](../../server/gk/agent/battle_targets.py): In `pile_picker_candidates()`, append detected `card` tiles with empty `tile.text` and no nearby OCR card labels (and no `_ref_mods_mismatch`) as a third fallback tier (`blank_hits`, ordered after `exact_hits` and `art_hits`) with `label_exact=False`. Tapping a pile-picker tile only populates the preview sheet; `_pick_pile_drink_card()` still requires `pile_picker_selection_matches(..., label_exact=False)` to verify the exact card name in the preview panel and enabled `移動`/`決定` before confirming.
- [`server/gk/agent/road.py`](../../server/gk/agent/road.py): In `_maybe_recover_open_pile_picker()`, skip blank-text card tiles during snapshot membership verification (still failing closed if `verified_tiles == 0`), and tolerate isolated low-confidence (`score < 0.65`) icon-classifier mismatches only when `verified_tiles >= 8` and `len(low_conf_mismatches) <= max(1, verified_tiles // 8)` (failing closed on any confident mismatch, synthetic/unscored mismatch, or small-grid mismatch).
- [`server/gk/agent/produce.py`](../../server/gk/agent/produce.py):
  - In `produce_play()` `resume_campaign` opening handling for `lesson_or_exam`, when `battle_targets.is_battle_pile_picker(first_view)` is True, verify and restore the interrupted lesson via `_resume_stopped_lesson(data_dir, state, campaign_id)` (wiring `state.resume_lesson` with `trace_windows` and setting `opening = "verified_battle_entry"`, failing closed otherwise).
  - In `_run_battle()`, hydrate `r.args["idol"] = state.idol` when `state.idol` is known and `r.args.get("idol")` is empty.
- [`server/tests/agent/test_road_drink_targets.py`](../../server/tests/agent/test_road_drink_targets.py): Added positive + fail-closed negative unit tests (`test_pile_picker_blank_tile_probe_and_fail_closed` and `test_resume_campaign_open_lesson_pile_picker_and_tile_verification`).

## Verification / Replay Results

- **Isolated Run #29 `tmp_path` replay** (`/tmp/run29_meta_paused5_scene.json` + Run #29 campaign segments + W14 `produce-lesson-1798588092.{config,state}.json` + `current.json`):
  - `battle_targets.pile_picker_candidates(paused_view, "ひと呼吸+", allow_base_match=True)` → `[('', (0.3167, 0.6458, 0.1648, 0.0927), False)]`
  - `produce_play(resume_campaign="20261229-234637-初-legend-氷渡香名江_メタモルフォーゼ_", dry_run="1")` (without explicit `idol=`) → `"dry_run: matching campaign checkpoint"`
  - `road._maybe_recover_open_pile_picker(...)` → `True`; ignored 1 low-confidence icon mismatch (`ポーズの基本`, 17 verified tiles), tapped blank tile `(0.3167, 0.6458, 0.1648, 0.0927)` → verified `ひと呼吸+` preview → tapped `移動`, updated `.state.json` hand to include `ひと呼吸+` and consumed `初星黒酢` (slot 2).
- **Targeted pytest:** `server/tests/agent/test_road_drink_targets.py` (`98 passed`).
- **Policy tags & diff check:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## Next Steps

Resume Live Run #29 W14 via `produce_play(resume_campaign="20261229-234637-初-legend-氷渡香名江_メタモルフォーゼ_")` after integration.
