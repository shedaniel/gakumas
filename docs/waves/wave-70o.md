# Wave 70O — Dismiss Home `お知らせ` Overlay on Fresh `produce-play` Entry (Run #29)

## 1. Goal

Allow a fresh `produce-play` (`not resume_campaign`, `not dry_run`) starting on a Home `お知らせ` (Notices) modal overlay (`/tmp/run29_meta_paused1_scene.json`) to safely dismiss `お知らせ` via its OCR-anchored non-primary `閉じる` button (`ProduceGuard.check_tap == "allow"`) and proceed cleanly to Home (`プロデュース`), instead of stopping with `stopped safely: ambiguous entry, preserving the previous checkpoint`, while strictly preserving fail-closed stops for `resume_campaign`, genuine in-produce/reopen screens, unknown screens, and spend/danger dialogs.

## 2. Commit SHA

`pending` (branch `t3/wave-70o-entry-notices-dismiss`, local commit only)

## 3. Root Cause & Key Changes

- **Root cause:** On `/tmp/run29_meta_paused1_scene.json` (`seq: 36536`), the Home screen was overlaid by the daily `お知らせ` dialog containing gacha-event news cards (yellow `ガシャ` category tags and `ことねガシャ開催!` / `佑芽ガシャ開催!` banners) and a single enabled secondary `閉じる` button at `[0.3222, 0.875, 0.3556, 0.0625]`. `ProduceGuard.classify()` flagged the passive `ガシャ` news tag as `DangerReport(dangerous=True, categories=('gacha',))`, so `inspect_produce_screen()` classified the opening scene as `danger` (and even without gacha news cards, an `お知らせ` dialog classifies as `unknown`/`setup_modal`). Fresh `produce_play` entry (`not campaign_id and not dry_run`) only invoked `day_reset.recover()` for title/login interruptions and never dismissed `お知らせ`, causing entry verification (`verify_entry` with prior run logs) to stop with `stopped safely: ambiguous entry, preserving the previous checkpoint`.
- **Pure-Python fix (`server/gk/agent/produce.py`, zero Rust changes, zero hardcoded coordinates or idol/card names):**
  - Added strictly fail-closed `_entry_notices_close_button(v, guard=guard)` reusing DRY `friends._find_notices_close_button(v)` (`v.dialog.text == "お知らせ"` + unique enabled non-primary `閉じる` in `v.dialog_buttons()`), rejecting `_campaign_reopen(v)`, rejecting any danger category outside passive `{"gacha"}` news banners, rejecting all spend/billing/jewel/AP/destructive/gacha-pull/in-produce/resume-campaign cues (`_ENTRY_NOTICES_FORBIDDEN_CUES`), and rejecting any enabled confirm/action/pull button (`_ENTRY_NOTICES_FORBIDDEN_BUTTONS`).
  - Added bounded `_dismiss_entry_notices_overlay(r, guard, first_view, state=state, data_dir=data_dir)` tapping the anchored `閉じる` button via `guarded_tap(..., allow_cancel=True)` (enforcing `ProduceGuard.check_tap == "allow"`) and waiting for a fresh non-loading post-dismissal frame (`max_attempts=2`).
  - Wired dismissal exclusively into the fresh-entry `if not campaign_id and not dry_run:` block right after `day_reset.recover(...)` so `resume_campaign` and `dry_run` never dismiss `お知らせ` and all downstream entry/reopen/checkpoint guards remain intact.
- **Tests (`server/tests/agent/test_produce.py`):**
  - Added `test_wave70o_fresh_entry_dismisses_notices_overlay_and_replays_live_frame` (isolated `tmp_path` replay of both clean synthetic `お知らせ` and `/tmp/run29_meta_paused1_scene.json` verifying `ProduceGuard.check_tap == "allow"`, anchored `閉じる @ [0.5, 0.90625]`, and transition to Home `プロデュース`).
  - Added `test_wave70o_entry_notices_fail_closed_negatives` covering `resume_campaign` on clean & live `お知らせ`, spend/jewel/AP/gacha-pull/retire/resume-modal/in-produce/confirm-button cues, dimmed/primary `閉じる`, non-`お知らせ` modals, and persistent `お知らせ` modals.

## 4. Verification Results

- Targeted pytest (`GK_DATA=/media/gakumas/data` + `GK_PY_SO=.../libgk_py.so` on `test_produce.py -k "wave70o or wave70l"`): `4 passed` (including live `/tmp/run29_meta_paused1_scene.json` replay and fail-closed negatives).
- `python3 tools/check_policy_tags.py`: PASS.
- `git diff --check`: PASS.

## 5. Next Steps

- Run Critic review and push once verified by the orchestrator; resume Live Run #29 via the guarded controller.
