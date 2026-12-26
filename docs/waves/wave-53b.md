# Wave 53B — Fix `week_schedule` Missing Single Stat OCR When `growth_reading` Is Unset

## Goal

Diagnose and fix Live Run #14 W2 (`20261226-070234-初-legend-葛城リーリヤ_Agitato_`) stalling on `week_schedule` with `recommendation={"kind": "wait_activity", "reason": "incomplete week_schedule HUD"}` when `Da=275` is dropped by full-frame OCR over the bright classroom whiteboard, without introducing hardcoded pixel coordinates or idol/card names and while preserving all fail-closed safety guards.

## Root Cause

Read-only inspection of `/tmp/run14_agitato_w_end.jpg`, `/tmp/run14_agitato_w_scene.json` (`seq=173846`), and `/media/gakumas/data/produce/runs/20261226-070234-初-legend-葛城リーリヤ_Agitato_.{json,jsonl}` established two facts:

1. **Full-frame OCR dropped `Da=275` over the bright whiteboard**, leaving `parse_week_status` with `stats={'vo': 115, 'da': None, 'vi': 340}` while all 3 growth percentages (`20.1%`, `22.8%`, `28.0%`) and all 3 `/3000` cap anchors (`73000`, `13000`, `石3000`) were cleanly detected.
2. **`growth.missing_map_stats()` exited immediately because `state.growth_reading` was `None`:** Although `growth.missing_map_stats()` already derives the missing stat crop strictly from the detected growth-% and `/3000` anchors (and reads `275` cleanly in 5/6 multi-scale/mask crops via `road.ocr_regions` on `/tmp/run14_agitato_w_end.jpg`), its entry guard required `validated(state.growth_reading, state.idol)` to be non-`None`. Whenever `_verify_growth` had not yet locked in a two-frame full-row growth reading (as in Run #14 W2), `missing_map_stats()` returned `{}` without attempting crop-OCR, leaving `growth.incomplete_schedule_hud()` stuck `True` until the stall guard stopped the run.

## Key Changes

- **`server/gk/agent/growth.py` (`missing_map_stats`):**
  - Removed the hard early-exit requiring `state.growth_reading` to be pre-populated. When `validated(state.growth_reading, state.idol)` is present, the exact-match check against `state.growth_reading["growth_pct"]` is preserved unchanged. When it is `None`, the 3 observed `%` anchors are validated fail-closed via `validated({"source": "week_schedule", "idol_id": info.id, "growth_pct": parsed_rates}, state.idol)` against the idol's masterdata growth-rate bounds before any crop-OCR is run.
  - Enforced strict stat monotonicity (`v >= state.stats[axis]`) on `week > 1` so clipped/misread digits below the prior observed stat can never corrupt `state.stats` downward (while still allowing W1 initial-stat reads below the default `100` placeholder when unanimous or `>=3` agreeing reads).
- **`server/tests/agent/test_growth_handoff.py`:**
  - Added `test_missing_map_stats_recovers_da_without_growth_reading_and_plans_class` replaying the exact Run #14 W2 scene elements with `growth_reading=None` and a synthetic bright-background frame: verifies anchor-derived `Da` crop OCR recovers `state.stats == {"vo": 115, "da": 275, "vi": 340}`, clears `incomplete week_schedule HUD`, plans tapping `授業`, and passes `ProduceGuard.check_tap` with `decision == "allow"`.
  - Added `test_missing_map_stats_fails_closed_on_nonmonotonic_or_invalid_growth` verifying fail-closed rejection of decreasing W2+ reads (`75 < 243`), out-of-cap reads (`3501 > 3000`), below-base idol growth rates (`5.0%`), and verified `growth_reading` disagreements.

## Verification

- **End-to-end read-only dry run on Run #14 W2** (`campaign_state.restore("20261226-070234-初-legend-葛城リーリヤ_Agitato_")` + `/tmp/run14_agitato_w_scene.json` + `/tmp/run14_agitato_w_end.jpg` + live `Reader()`):
  - `campaign_state.restore` cleanly restored `葛城リーリヤ【Agitato】`, `week=2`, `growth_reading=None`, `terminal_version=1`; `_campaign_week_matches` returned `True`.
  - `_scout_live_scene` recovered `state.stats == {'vo': 115, 'da': 275, 'vi': 340}` and planned `授業` at `[0.4991, 0.8427]` (`score=18809.0`).
- **Targeted pytests** (worktree `PYTHONPATH=server`, read-only masterdata):
  - `server/tests/agent/test_growth_handoff.py`: `10 passed`.
  - `server/tests/agent/test_final_visit.py` + `server/tests/agent/test_legend_reward.py`: `31 passed`.
- **`python3 tools/check_policy_tags.py`:** `81 policy IDs match the decision policy`.
- **`git diff --check`:** clean.

## Next Steps

- Integrate `t3/fix-week-schedule-stat-ocr`, restart `gk-actions` if needed, and resume Run #14 via `resume_campaign=20261226-070234-初-legend-葛城リーリヤ_Agitato_`.
