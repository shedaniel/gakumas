# Wave 66B — `rental_picker` Bottom Refresh Verification & Strict Fail-Closed on Missing `rental_support`

## Goal

Visually audit Run #24 and Run #25 saved `rental_picker` evidence frames to confirm the exact bottom refresh button behavior, increase bounded bottom-refresh retries with clean post-refresh settle, and make `rental_picker` **strictly fail-closed** when a required `rental_support` cannot be rented instead of silently substituting another card and burning a full produce run.

## Commit SHA

`pending` (branch `t3/wave-66b-rental-bottom-refresh-fail-closed`, pure Python — zero Rust changes)

## Visual & `events.jsonl` Findings (Run #24 & Run #25)

Inspected Run #24 `scene-000.jpg` (`/media/gakumas/data/produce/evidence/20261228-215021-初-legend-葛城リーリヤ_Agitato_/scene-000.jpg`, `540×960`) and Run #25 `scene-066.jpg`, `scene-068.jpg`, `scene-085.jpg`, `scene-086.jpg`, plus all 37 `rental_picker` scenes in `/media/gakumas/data/produce/evidence/20261229-003957-初-legend-葛城リーリヤ_Agitato_/events.jsonl`:

- **Bottom toolbar layout** (left-to-right, directly above `キャンセル` / `決定`):
  1. `[編成詳細]` (white pill, left)
  2. **`[↻]` refresh button** (grey pill with circular arrows, `x ∈ [0.4963, 0.6056]`, `y ∈ [0.8208, 0.8531]`, true center `(0.5509, 0.8370)` on `scene-066.jpg`)
  3. `[▽ Lv]` sort/filter pill (`x ∈ [0.6333, 0.8259]`)
  4. `[↓≡]` sort-direction toggle (far right, `x ≥ 0.85`)
- **Wave 65A `_rental_refresh_point()` accuracy:** Landed at `(0.5518, 0.8375)` on `scene-066.jpg` and `scene-085.jpg` (within `~0.5 px` of the true `[↻]` center), hitting inside `[0.4963, 0.6056] × [0.8208, 0.8531]` on **37/37** Run #25 `rental_picker` scenes with `ProduceGuard.check_tap == "allow"`. It did **not** tap `[↓≡]` or `[▽ Lv]`.
- **Both Run #25 refreshes genuinely re-rolled the friend list:**
  - Refresh 1/2 (Step 20, `scene-066.jpg` → `scene-068.jpg`): bottom of Pass 0 (`よッたんP`, `番組`) → brand-new Pass 1 top (`ひびの`, `holo`, `安楽椅子ニート`).
  - Refresh 2/2 (Step 30, `scene-085.jpg` → `scene-086.jpg`): bottom of Pass 1 (`ゴルドゥニーネ`, `よッたんP`) → brand-new Pass 2 top (`あいこすマン`, `M`, `りう`).
- **Root cause of Run #25 renting the wrong card:** After 2 refreshes without finding `s_card-3-0093` (`長旅おつかれさま！`), Wave 65C's fallback path silently substituted `s_card-3-0069` (`いつまでも続けばいいのに`) and confirmed `決定` (and without `rental_support_fallbacks`, Wave 62B-1 silently fell back to the top eligible card e.g. `0099`).

## Key Changes

- **`server/gk/agent/produce.py` (pure Python, zero Rust changes):**
  - Raised `RENTAL_PICKER_MAX_REFRESHES` from `2` to `3` and added `"refresh_rental_picker"` to `_post_tap_settle_s()`'s setup-transition settle tier (`SETTLE_SETUP_TRANSITION_S = 0.85s`) so each refreshed friend list finishes loading before scanning.
  - Added `ProduceState.setup_rental_allow_fallback: bool = False` (persisted in `to_dict()` / `from_dict()`), hydrated in `_hydrate_state_from_loadout()` **only** when `"allow_rental_fallback": true` is explicitly set in the loadout JSON.
  - Made `_plan_rental_picker()` **strictly fail-closed by default** when `rental_support` is configured and absent after exhausting bounded refreshes: emits `stop_rental_target_not_found` (`planned_tap = None`, zero `決定` tap, zero silent substitute) with actionable reason `required rental_support <id> (<name>) not found after <N> refreshes`.
  - Wired `stop_rental_target_not_found` into `produce_play()` to save state with `status = "stopped"` and return `stopped safely: required rental_support <id> (<name>) not found after <N> refreshes`.
  - Kept prioritized `rental_support_fallbacks` cleanly gated behind explicit `allow_rental_fallback: true` opt-in.
- **Docs:** Updated `docs/architecture.md`, `docs/decision-policy.md` (`POLICY[DESKTOP-08]`), `docs/waves/wave-66b.md`, and `docs/waves/README.md`.

## Verification

- `pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce.py -k rental -q`: **32 passed, 313 deselected** (includes Run #25 `scene-066.jpg`/`scene-068.jpg`/`scene-085.jpg`/`scene-086.jpg` `[↻]` coordinate + `ProduceGuard.check_tap == "allow"` check, 3-refresh fail-closed `produce_play` stop test with zero `決定` taps, target-found-after-refresh test, and opt-in `allow_rental_fallback: true` tests).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps

- On the next live produce run, if `s_card-3-0093` is absent after 3 bottom refreshes, the controller will stop safely with `stop_rental_target_not_found` instead of burning a run on a wrong rental card.
