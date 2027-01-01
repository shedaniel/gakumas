# Wave 77B — Trim circular stat icons and guard local `week_schedule` stat crops

## Goal

Fix the W11 `incomplete week_schedule HUD` safe pause (`20270101-070617-初-legend-藤田ことね_ガラクタロード_`, `/tmp/live_paused20.jpg`, steps 44–53) where whole-frame OCR missed `Vo 646` and `Da 503` (leaving only `Vi 985` and cap labels `3000` / `13000`) and local crop rereads produced a spurious leading-digit jump (`1646` vs prior `566`).

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77b.md`.

## Root Cause

1. **Stat-crop left edge sliced into the circular stat icons:** In `growth.missing_map_stats`, the anchor-derived crop started at `xs[i] - 0.26 * gap` (chosen so 4-digit stats wouldn't clip on the left). For 3-digit stats (`Vo 646`, `Da 503`), the `[icon + digits]` cluster is centered in each column, so `xs[i] - 0.26 * gap` landed directly inside the pink Vo microphone circle (`x=139..142`) and blue Da shoe circle (`x=240..250`). Local multi-scale OCR read the Vo icon edge + bright sleeve rim as a leading `1` (`1646` in 4/6 crops) and the Da shoe lines as `5503` on masked crops.
2. **Missing-stat local crop consensus lacked the `StatFilter` jump-limit gate:** When `parsed.stats["vo"]` was `None`, `missing_map_stats` returned `{'vo': 1646}` without checking `state._stat_filter.exceeds_jump_limit("vo", 1646)` (`+1080 > 950`). `apply_map_stats` injected `1646` into the view, which `StatFilter` immediately rejected as `pending_jump` and flagged `state.stats_suspect["vo"]`, locking `incomplete_schedule_hud` for steps 44–46 and 48–52.
3. **Single `text` cap row dropped reread on Steps 47 and 53:** On Steps 47 and 53 (`scene-078.jpg`, `scene-084.jpg`), remote OCR absorbed two of the three `/3000` labels into `kind="icon"` boxes, leaving a single `kind="text"` cap (`13000` at `y=0.5604`). `missing_map_stats` required `len(caps) in (2, 3)` and returned `{}` without attempting local crop recovery.

## Key Changes

- **`server/gk/agent/growth.py`:**
  - Added anchor-derived HSV icon detector `_detect_stat_icon` (Vo pink/magenta, Da blue, Vi yellow/orange circular components inside `[cx - 0.65*gap, cx - 0.02*gap] × [top - 0.30*gap, top + 0.02*gap]`) and `_stat_crop_box`, which starts each stat crop strictly past its own circular icon (`icon_right + 1`) and clamps its right edge strictly before the next column's icon (`next_icon_left - 2`)—adapting cleanly across 2-, 3-, and 4-digit stats with zero hardcoded coordinates, and falling back to the anchor box when no icon is detected.
  - Extracted `_consensus_stat` and added a fail-closed `not state._stat_filter.exceeds_jump_limit(AXES[i], chosen)` gate on recovered missing-stat reads so a spurious crop jump can never be injected into `view` or poison `stats_suspect`.
  - Allowed `len(caps) in (1, 2, 3)` when the 3 growth-rate badges share a horizontal band and `0.25 * gap <= rate_bottom - top <= 0.65 * gap`, recovering single-text-cap frames (Steps 47 and 53) while rejecting misaligned caps fail-closed.
  - Updated `apply_map_stats` to also drop bare `str(cap)` (`"3000"`) on the cap row when replacing it with `f"/{cap}"`.
- **`server/tests/agent/test_growth_handoff.py`:** Added hermetic regression tests for 3-digit/4-digit icon-trimmed crops, `/tmp/live_paused20` W11 recovery (`Vo=646, Da=503, Vi=985` + `ProduceGuard`/`AccountGuard` allow), Step 53 single-text-cap recovery, misaligned-cap fail-closed rejection, and extreme-jump crop fail-closed rejection.
- **`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-77b.md`:** Documented the circular stat-icon crop contamination and Wave 77B fix.

## Verification

- **Live-OCR crop check across 5 saved frames:** `/tmp/live_paused20.jpg` (`Vo 646` 6/6, `Da 503` 6/6, `Vi 985` 6/6), `/tmp/live_paused6.jpg` (`259/482/635` 6/6 each), 4-digit `scene-254.jpg` (`521/1206/1045`), `scene-466.jpg` (`770/1270/1642`), and `scene-336.jpg` (`472/1155/1046`).
- **Offline replays on `/tmp/live_paused20.jpg` + `/tmp/live_paused20_scene.json` against `20270101-070617-初-legend-藤田ことね_ガラクタロード_.json`:**
  - In-session `_scout_live_scene`: recovered `Vo=646, Da=503, Vi=985` (`stats_suspect={}`), planned W11 `おでかけ` (`outing`, mean final evaluation `12214.5`), `ProduceGuard=allow`, `AccountGuard=allowed`.
  - Full `produce_play(resume_campaign="20270101-070617-初-legend-藤田ことね_ガラクタロード_", dry_run=0, max_steps=1)` on an isolated copy of the campaign chain: restored checkpoint, recovered `Vo=646, Da=503, Vi=985`, passed post-simulation verification + guards, and executed tap on `おでかけ` (`[0.3852, 0.8427]`).
  - Step 53 (`scene-084.jpg`, single `text` cap `13000`): recovered `Vo=646, Da=503, Vi=985` and planned `おでかけ`.
- **Unit tests & checks:** `pytest -q server/tests/agent/test_growth_handoff.py server/tests/agent/test_stat_filter.py server/tests/agent/test_produce_guard.py`, `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

Resume the paused W11 campaign through the guarded controller once merged and deployed by the main orchestrator.
