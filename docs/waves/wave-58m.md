# Wave 58M — Fix 5-card overlapping hand slot OCR for generated clipped cards (Run #17 W14 T1)

## Goal

Diagnose and fix Live Run #17 (`20261227-034733-初-legend-葛城リーリヤ_Agitato_`) stopping safely on W14 `Vo.レッスン` T1 (`turns_left=8`) with `Failed: battle observation unresolved without further input: hand not stable` after two `初星スペシャル青汁` expanded the hand to 5 overlapping cards (`静かな意志`, `静かな意志`, `ステージングの基本`, `バズワード+`, `叶えたい夢+`).

## Commit SHA

Pending local commit on branch `t3/fix-overlapping-hand-ocr` (pure Python, zero Rust modifications).

## Root Cause

Replaying `road._read_lesson_hud`, `road.card_slots`, and `road._read_hand_slots` against the saved W14 T1 evidence frames (`hud-070.png`–`hud-076.png`) and `/tmp/run17_agitato_w10_end.jpg` isolated three interacting causes:

1. **Static battle candidate list missed drink-generated cards:** At lesson start, `names` (`sorted(set(deck) | {"眠気"})`) and `r.road_tracked_deck` only held the starting 23-card deck. When the first `初星スペシャル青汁` generated `バズワード+` into slot 3 and the second generated `叶えたい夢+` into slot 4, `バズワード+` became right-occluded (`バズワー` on PNG, `バズワ` on JPEG). Although `card_slots` detected all 5 slots cleanly (`[(14, 106), (106, 202), (202, 294), (294, 384), (384, 526)]`) and per-slot OCR separated every title, `_read_hand_slots` could not match `バズワー` against `deck` and aborted (`[], []`), falling back to legacy full-row OCR where slots 1+2 merged (`静かな意ステーング`), `exact_slots` stayed `False`, and `hud-075.png` dropped `バズワード` entirely (`hand not stable`).
2. **Tall lesson slot crop included the card-type badge above the label strip:** `_read_hand_slots` used `ly0 = hy + round(0.35 * hh)` on the 66 px lesson `hand_box`, admitting the `A`/`M` icon above the dimmed slot-2 label strip (`ステージングの基本`), which degraded JPEG slot-2 OCR to `スージク`.
3. **3-char exact prefix floor:** `_match_clipped_slot_card` rejected 3-character prefixes (`len(q) < 4`), dropping `バズワ` on JPEG frames even when uniquely matching a single card.

## Key Changes

- **`server/gk/agent/road.py`** (pure Python, zero hardcoded card/idol names or pixel coordinates):
  - Extracted `_clipped_slot_matches` and extended `_match_clipped_slot_card` to accept 3-character prefixes only on an exact folded prefix match (`q_fold == sub_fold`) with a strictly unique winner (`>= 0.08` margin), keeping `len < 3` and ambiguous prefixes fail-closed.
  - Tightened `_read_hand_slots` vertical cropping on tall lesson `hand_box` (`hh > round(0.095 * hw)`) to `0.43..0.97 * hh` (matching `card_bands`'s label strip and excluding the `A`/`M` badge) while preserving full height on compact exam `hand_box`.
  - Updated `_read_hand_slots` resolution for right-occluded non-exact slots to check `narrow` first (preserving exact `+` variants and failing closed whenever `narrow` is ambiguous between `X` and `X+`), and only when `narrow` is a tracked deck with **zero** matches, resolve against strictly unique base card names in `CATALOGUE`.
  - Updated `road.play` and `resume_from_trace` to append observed hand cards (and resumed trace `"hand"` cards) into `names` and `r.road_tracked_deck` so dynamically generated cards keep their exact `+` variant when later occluded.
- **`server/tests/agent/test_road.py`**:
  - Added `test_five_card_hand_slot_ocr_generated_clipped_card_and_fail_closed` covering 5-card overlapping hands with generated clipped cards (`バズワー` / `バズワ`, dakuten-dropped `ステージンク`, tracked `バズワード+`, startup `CATALOGUE` + `road_tracked_deck`) and fail-closed negatives (ambiguous `X`/`X+` deck, ambiguous 3-char catalogue prefix `アピー`, 2-char `バズ`, non-exact 3-char `バズア`, `SELECT`, and unoccluded clipped slot 4).

## Verification

- **Read-only replay on all 8 saved W14 T1 5-card frames** (`hud-070.png`–`hud-076.png` + `/tmp/run17_agitato_w10_end.jpg`): **24/24 passed** across `deck`, `CATALOGUE + road_tracked_deck`, and `deck + ["バズワード+"]` — all returning `exact_slots=True`, `turns_left=8`, `select=False`, `['静かな意志', '静かな意志', 'ステージングの基本', 'バズワード', '叶えたい夢+']` (and `'バズワード+'` when tracked).
- **Read-only recovery check on Run #17 (`20261227-034733-初-legend-葛城リーリヤ_Agitato_`)**:
  - `produce._resume_stopped_lesson` → `True` (W14, `stamina=45`, `stats={'vo': 617, 'da': 1073, 'vi': 1232}`).
  - `campaign_state.restore(..., interrupted_battle=True)` → `'20261227-034733-初-legend-葛城リーリヤ_Agitato_'` (W14, 23-card deck).
  - `road.restore_state_snapshot` on `葛城リーリヤ【Agitato】-produce-lesson-1798343982.jsonl` → `2` rows restored (`turn=1`, `turns_left=8`, `drinks=['初星水', None, None]`, 5-card hand).
- **Targeted pytests**: `cd server && GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_road*.py tests/agent/test_resume_lesson.py -q` → `215 passed`.
- **Policy & hygiene**: `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## Next Steps

- Resume Run #17 through the guarded controller on W14 `Vo.レッスン` T1 (`turns_left=8`).
