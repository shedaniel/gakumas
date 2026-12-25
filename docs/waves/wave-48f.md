# Wave 48F: Allow Unpaid Preview Option Switch When `特別指導` Ranking Changes on `カスタマイズメニュー`

## 1. Goal

Unblock Run #13 W9 resume (`20261225-141614-初-legend-花海佑芽_The_Rolling_Riceball_`), where the game was parked on the **unpaid** `カスタマイズメニュー` preview for `本番前夜+` with `やる気+` (`40P`) highlighted, and re-evaluation on resume ranked `好印象+ Lv1` (`+2,272.38`, `mean 13,372.06`) ahead of `やる気+ Lv1` (`+1,679.06`, `mean 12,778.75`). Previously, `training._picker` refused to switch the unpaid preview highlight (`wait("training ranking changed")`) and looped until stopping.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-48f.md` (committed on branch `t3/allow-unpaid-preview-switch`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - `server/gk/agent/training.py` (`_picker`) unconditionally returned `wait("training ranking changed")` whenever `st.tokubetsu_target_option` was set and differed from the newly winning `step["option_label"]`, even when parked on the unpaid `カスタマイズメニュー` preview screen (zero P-points spent).
  - Additionally, `server/gk/agent/produce.py` (`_scout_live_scene`) blocked any consecutive action with the same `kind` as `training_debit.last_training_action(state)` (`await transition after training action`), which would have blocked a legitimate `select_custom_option` switch from `やる気+` to `好印象+` on the same card.
- **[server/gk/agent/training.py](../../server/gk/agent/training.py):**
  - Extracted `_can_switch_picker_option(v, frame, el, hits)` to verify an unselected legal option target on the unpaid `カスタマイズメニュー` (reused by both the post-cancel/post-ack switch path and the ranking-change switch path).
  - In `_picker`, when `st.tokubetsu_target_option` is set and differs from `step["option_label"]`, allow planning `select_custom_option` for the new #1 option (`好印象+`) with its verified `cost` and `variant` **strictly** when:
    - `not v.dialog` and `not training_debit.present(v)` (never on `カスタマイズ実行確認`),
    - `execute[0].state == "primary"` and `len(previews) == 2` (active unpaid preview),
    - `st.tokubetsu_pending_variant is not None` and `st.tokubetsu_pending_cost is not None` and `fees == [st.tokubetsu_pending_cost]`,
    - `not preview_matches_new` (the new option is not already previewed), and
    - `_can_switch_picker_option(v, frame, el, hits)` confirms the new option is a unique verified unselected control.
  - Otherwise remains fail-closed (`wait("training ranking changed")`, `planned_tap = None`). `実行する` (`tap_customize_confirm`) is still only planned on a subsequent frame after `_changed_preview` and `_picker_option_selected` verify the new preview and debit.
- **[server/gk/agent/produce.py](../../server/gk/agent/produce.py):**
  - Updated `_scout_live_scene`'s duplicate-training-action guard to allow a `select_custom_option` transition when switching to a different verified `option` on the same `target` card (while still blocking same-option repeats and all other repeated training actions).
  - Updated `_restore_training_menu` to collapse consecutive superseded unpaid `select_custom_option` actions in `raw_steps` so a subsequent resume after an unpaid preview switch restores cleanly.
- **[server/tests/agent/test_training_guard.py](../../server/tests/agent/test_training_guard.py):**
  - Added `test_unpaid_preview_switches_option_when_ranking_changes_and_fails_closed` covering:
    - Positive unpaid `カスタマイズメニュー` switch (`やる気+` → `好印象+`, `select_custom_option` targeting `"好印象+ ?"`, never `実行する`, `ProduceGuard.check_tap` `allow`),
    - Negative fail-closed when `"好印象+"` button is missing, duplicated, text-only without a verified column, already selected, or pending preview state is absent,
    - Negative fail-closed on `カスタマイズ実行確認` confirmation modal (`planned_tap = None` and `ProduceGuard.check_training` raises `GuardBlocked`).

## 4. Verification / CRN Results

- Read-only live-scene replay (`/tmp/run13_ume_w9_scene.json` + `/tmp/run13_ume_w9_end.jpg` with Run #13 state `20261225-141614-初-legend-花海佑芽_The_Rolling_Riceball_.json`, `GK_TERMINAL_EFFORT=balanced`, via `produce._restore_training_menu` + `produce._scout_live_scene`):
  - Restored: `本番前夜+`, `slot=[4, 7]`, `tokubetsu_target_option="やる気+"`, `tokubetsu_pending_cost=40`.
  - Ranked: `好印象+ Lv1` (`mean 13,372.06`, `delta_vs_base +2,272.38`) #1 over `やる気+ Lv1` (`mean 12,778.75`, `delta_vs_base +1,679.06`).
  - `recommendation.best`: `{"kind": "select_custom_option", "option": "好印象+", "step_label": "好印象+ Lv1", "cost": 40, "variant": {"pick_counts": [0, 0, 1], ...}, "delta_vs_base": 2272.38}`
  - `planned_tap`: `{"label": "好印象+ ?", "point": [0.80375, 0.6635], "reason": "preview 本番前夜+ 好印象+ for 40P"}` (NOT `実行する`).
  - `ProduceGuard.check_tap`: `allow`.
- Targeted pytest (`/usr/bin/python3 -m pytest` with `GK_DATA=/media/gakumas/data`, `PYTHONPATH=<worktree>/server`, `GK_PY_SO=.../libgk_py.so`):
  - `server/tests/agent/test_training_guard.py`: `30 passed`
  - `server/tests/agent/test_training_menu.py`: `42 passed` (4 unrelated failures due to `websockets` absent from system `/usr/bin/python3`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/allow-unpaid-preview-switch` into the live checkout and resumes Run #13 through the guarded controller.
