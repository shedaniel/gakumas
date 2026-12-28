# Wave 62E — Fix Post-Popup Dimmed Speaker Transition Stall Before `change_pick` (Run #23 W2)

## Goal

Unblock Live Run #23 (`20261228-182039-初-legend-葛城リーリヤ_Agitato_`, W2 Steps 114–117) where `produce_play` stopped safely with `screen=event_choice had no planned tap 4 times` right after dismissing the `眠気` reward popup and immediately before the `二 チェンジ` (`change_pick`) screen opened.

## Commit SHA

- Branch: `t3/wave-62e-icon-prefixed-change-pick` (local commit; not pushed)
- Rust modified: **No** (pure Python; zero hardcoded coordinates or card/character names)

## Root Cause

1. **`/tmp/run23_agitato_scene.json` (`二 チェンジ`, captured at `03:28:09`, 31s after the stop) already classifies as `change_pick`:**
   - Rust `classify.rs` (`is_change_header_text("二チェンジ")`) already matches `change_pick`, `parse_change_pick(v)` parses all 11 tiles (10 selectable + `眠気` trouble) and dim `チェンジ` CTA, `scout_scene()` plans a legal tile tap (`ステップの基本`, `point=[0.3991, 0.35675]`), and `ProduceGuard.check_tap()` returns `"allow"`.
2. **Actual stop cause at W2 Steps 114–117 (`03:27:35`–`03:27:38`, 2.78s):**
   - Immediately after Step 113 dismissed the `眠気` card popup (`03:27:33.861`), `あさり先生`'s post-choice reaction dialogue (`ビジョンがしっかりしてるなら、大丈夫そうですね♪`) stayed on screen while the `チェンジ` picker faded in.
   - During those 4 frames, `parse_event_choices` emitted a single disabled (`state="dim"`) choice (`target="あさり先生"`, `available=False`) because the dimmed speaker nameplate merged with the dialogue box frame exceeded Rust `is_speaker_zone`'s width/height threshold (`w < 0.55 || (dim && h <= 0.045)`).
   - That lone disabled choice caused `classify.rs` to return `event_choice` (`cues=("event_choice",)`), `_review_event()` to return `action="no_available_choice"` (`planned_tap=None`), and `produce_play` to exhaust `NO_PLANNED_TAP_MAX_STREAK = 4` in 2.78s right before `チェンジ` finished opening.

## Key Changes

- **`server/gk/agent/produce.py`**:
  - Added strictly fail-closed `_is_lone_dimmed_speaker_choice(v, choices)` (reusing `_EVENT_TOOLTIP_HINTS` + `_EVENT_SIGNED_DELTA_RE`): matches only a single (`len(choices) == 1`) dimmed (`state == "dim"`) left-aligned lower-zone (`x < 0.25`, `0.64 <= cy <= 0.80`) short (`<= 10` chars) non-effect, non-chevron button, and clears it in `parse_event_screen(scene)`.
  - In `inspect_produce_screen(scene)`: when `not danger.dangerous`, `kind == "event_choice"`, `cues == ("event_choice",)` (zero `早送り`/`スキップ`/`SKIP`/`オート`/`AUTO`/`ログ` controls), `v.dialog is None`, no `選択肢`/signed delta text, and `parse_event_screen(v).choices` is empty, demotes the frame to `unknown` (`cues=("in_produce_transition",)`, `summary="transient dimmed dialogue speaker"`).
  - Wired `"in_produce_transition" in cues` into `is_hud_transition` in `produce_play()` so the transition waits safely with frame-diff gating (`IN_PRODUCE_TRANSITION_MAX_RETRIES = 54`, zero taps) instead of aborting after 4 frames.
  - Genuine 2–3 choice menus (including all-dimmed 3-choice menus), active (`secondary`/`primary`) single buttons, effect/delta buttons, and dialogue screens with `早送り`/`スキップ` controls remain untouched (the latter now cleanly taps `早送り`/`スキップ` instead of returning `no_available_choice`).
- **Tests (`server/tests/agent/test_produce.py`)**:
  - Added `test_wave62e_run23_icon_prefixed_change_pick_and_dimmed_speaker_transition` covering the inlined Run #23 `二 チェンジ` fixture (`change_pick`, 11 tiles / 10 selectable / `眠気` trouble, `ProduceGuard.check_tap == "allow"`), dimmed wide speaker transition (`unknown` / `in_produce_transition`), end-to-end 5-frame transition → `change_pick` `produce_play` replay, dimmed speaker + `早送り` fast-forward, and fail-closed negatives (all-dimmed 3-choice menu, real 2-choice `event_choice`, active single button, delta single button).

## Verification

- Live replay of `/tmp/run23_agitato_scene.json` against an isolated `tmp_path` copy of `20261228-182039-初-legend-葛城リーリヤ_Agitato_`: `screen="change_pick"`, `planned_tap="ステップの基本"` (`[0.3991, 0.35675]`), `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`test_produce.py -k "wave62e or dialogue_speaker or disabled_choices or live_week6_commu"` + `test_produce_screen_rust.py -k "parse_event_choices_parity"`): `4 passed` + `1 passed`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate into `main`, restart `gk-actions`, and resume Live Run #23 via `produce-play` with `resume_campaign="20261228-182039-初-legend-葛城リーリヤ_Agitato_"`.
