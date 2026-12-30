# Wave 72V — Fix dimmed unaffordable `おでかけ` event choices (`p_points=0`)

1. **Goal**
   Root-cause and fix the live pause on Speedrun Idol #3 (`篠澤広【光景】`) W11 `おでかけ` (`stopped safely: screen=event_choice had no planned tap 4 times`, `wait_event_effects`, `reason="Event does not match the scheduled activity"`, `/tmp/speedrun_paused21.{jpg,json}`, `20261230-171805-初-legend-篠澤広_光景_.jsonl`).

2. **Commit SHA**
   Pending commit on branch `t3/wave-72v-outing-dim-choices` (Stage 1 code-fix commit `d3578611ae2f2b426e44ac82fd19bf27adbaa11b`, amended with Stage 2 tests & docs).

3. **Root Cause & Key Changes**
   - **Root cause:** On W11 `おでかけ`, Hiro had `p_points=0`, so the top two `-80 P` outing choices (`白`, `青`) were dimmed/disabled. Perception dropped `白` completely (emitting only its dimmed right-aligned `"80"` cost badge) and emitted `青` as a 1-char `text` alongside `"P"` / `"-80"`, which Rust `parse_event_choices` filtered (`ct.chars().count() < 2`). That left `len(ev.choices) == 1` (`ハチミツ色`), causing Rust `produce_event_decision` (`event.rs:225`) to fail closed with `"Event does not match the scheduled activity"` because scheduled `activity` events require `n == 3`.
   - **Pure-Python fix (`server/gk/agent/produce.py`):**
     - Added fail-closed `_reconcile_dim_activity_choices(v, ev, st, prior)` called inside `_review_event()` before `_reconcile_short_primary_choice()`.
     - Strictly requires a scheduled `activity` week in `produce_hajime_legend.json`, `1 <= len(ev.choices) < 3`, wide left-aligned parsed choice pills, a fast-forward control, and exact masterdata-validated unaffordable (`cost > st.p_points`) right-aligned cost badges whose vertical stack spacing matches the 3-choice layout (`0.060 <= dy <= 0.110`), synthesizing deterministic `state="dim"` placeholder pills anchored to the detected choice pill geometry (zero hardcoded coordinates or idol/choice names; synthesized pills are strictly `state="dim"` and can never be tapped).
     - Preserves reconciled `state="dim"` slots across the 2nd-tap preview frame when the selected choice's tooltip occludes the dimmed `-80 P` badges above it, gated on exact `prior` review week/enabled/label continuity.
     - Extracted DRY `_event_choice_label_matches()` shared between `_reconcile_short_primary_choice()` and `_reconcile_dim_activity_choices()`.
   - **Tests (`server/tests/agent/test_event_review.py`):** Added 2-step preview + occluded-tooltip confirm test, 6 fail-closed negative tests (affordable P-points, non-activity week, non-masterdata cost, wrong badge count, bad vertical spacing, non-dim cost button), and live saved-frame replay of `/tmp/speedrun_paused21_scene.json` + `campaign_state.restore`.

4. **Verification**
   - Targeted `pytest` on `server/tests/agent/test_event_review.py`: all tests pass (including `test_wave72v_*`).
   - `python3 tools/check_policy_tags.py`: passed.
   - `git diff --check`: clean.

5. **Next Steps**
   - Critic review and push via parent orchestrator; resume Speedrun Idol #3 W11 `おでかけ` → Idols #4–#9.
