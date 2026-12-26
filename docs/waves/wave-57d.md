# Wave 57D: Fix `completed_grid` / `_restore_training_menu` Zero-Cost Preview Verification (`存在感+`, Run #16 W9)

## Goal

Diagnose and fix Live Run #16 W9 `特別指導` (`consult`) card-selection list stopping safely at step 9 with `screen=consult had no planned tap 4 times` (`wait_training_grid`: `"unverified training menu context"`).

## Commit SHA

Committed locally on branch `t3/fix-consult-card-selection` (see `git log -1`).

## Root Cause

Read-only replay of `campaign_state.restore("20261226-174520-初-legend-葛城リーリヤ_Agitato_")` and steps 1–9 of `20261226-174520-初-legend-葛城リーリヤ_Agitato_.jsonl` against `/tmp/run16_agitato_w9_scene.json` and `/tmp/run16_agitato_w9_end.jpg` pinpointed a pure-Python verification gap (no Rust changes needed):

1. After step 1 confirmed `存在感+` → `好調コスト値-` (`40P`, `150 → 110`), step 2 acknowledged `存在感+をカスタマイズしました`, and step 5 tapped `一覧に戻る`, the card-selection list (`consult`) kept `存在感+` selected in the top preview pane with both customization slots dimmed (`カスタマイズ上限`), `カスタマイズ` dimmed, `カスタマイズ可能スキルカード あと1枚`, `P=110`, and 4 customizable cards visible in row 1 (`シュプレヒコール+`, `成功への道筋+`, `魅惑の視線+`, `軽い足取り+`).
2. `produce.py` checks `training.completed_grid(v, cs, st)` before `training.plan_menu(...)` so that returning from `一覧に戻る` is recognized as the card-selection grid rather than an unverified menu context.
3. Because `存在感+` had been customized to `好調消費0ターン`, the game omitted the `好調消費0ターン` text line from the top preview pane (showing only `集中+5`, `スキルカード使用数追加+1`, `重複不可`) and rendered the `0` cost glyph in the bottom-right corner of the card tile.
4. `training.completed_grid()` (and `training.plan_menu()` line 488) called `_preview_matches(...)` directly instead of `_verified_current(view, frame, tile, name, expected, bottom)` (which verifies `zero_cost_glyph(frame, tile)` + `_preview_matches(..., expected[1:], cost_icon=True)` when `expected[:1] == ["好調消費0ターン"]`), so `completed_grid()` returned `False` and `plan_menu()` returned `wait("unverified training menu context")`.
5. Similarly, `produce._restore_training_menu()` called `training.completed_grid(v, parse_consult_screen(v), state)` without forwarding the captured `(first_frame, later_frame)`, which would also reject resuming on a zero-cost completed grid (`ValueError("unverified completed training grid")`).

## Key Changes

- **[server/gk/agent/training.py](../../server/gk/agent/training.py):**
  - Updated `completed_grid(view, cs, st, *, frame=None)` to verify the top preview via `_verified_current(view, frame, previews[0], name, expected, headers[0].box[1])` (strictly fail-closed when `frame` is `None`, blank, or missing the `0` glyph).
  - Updated `plan_menu()`'s current-level preview check to also use `_verified_current(v, frame, preview[0], name, current["lines"], header.box[1])` so re-selecting a multi-customizable card after a zero-cost first customization verifies cleanly.
- **[server/gk/agent/produce.py](../../server/gk/agent/produce.py):**
  - Passed `frame=frame` from `scout_scene()` to `training.completed_grid(v, cs, st, frame=frame)`.
  - Added optional `frames=None` to `_restore_training_menu(data_dir, state, source, views, *, frames=None)`, forwarded `frame=f` into `training.completed_grid(...)`, and captured/passed `(first_frame, later_frame)` whenever `hasattr(r, "frame")` and `カスタマイズメニュー` is present.
- **[server/tests/agent/test_training.py](../../server/tests/agent/test_training.py):**
  - Added self-contained `test_completed_grid_and_restore_verify_zero_cost_preview` covering positive `completed_grid` + `scout_scene` + `ProduceGuard.check_tap`, positive `_restore_training_menu(..., frames=(frame, frame))`, and fail-closed negative cases (`frame=None`, blank frame without `0` glyph, mutated remaining effect line, and `_restore_training_menu` with missing/blank frames).
- **Rust changes:** None.

## Verification

- **Read-only Run #16 W9 replay (`/tmp/run16_agitato_w9_scene.json` + `/tmp/run16_agitato_w9_end.jpg`, zero game taps):**
  - Post-restore (`_restore_training_menu` + `scout_scene`, `deals=16`): restored `tokubetsu_customize_count = 1`, planned `select_custom_card` → `軽い足取り+` (`パラメータ+ Lv1`, `40P`, `+458.44` Eval, `planned_tap`: `軽い足取り`), `ProduceGuard.check_tap` → `allow`.
  - Live-in-session (`scout_scene`, `deals=16`): planned identical `select_custom_card` → `軽い足取り+` (`パラメータ+ Lv1`, `40P`, `+458.44` Eval).
  - Fail-closed negative checks: `completed_grid(..., frame=None)` and `completed_grid(..., frame=blank)` both return `False`; `_restore_training_menu(..., frames=None)` and `frames=(blank, blank)` both raise `ValueError("unverified completed training grid")`.
- **Targeted pytests:** `test_training.py` + `test_training_debit.py` + `test_training_guard.py` (`142 passed`).
- **Policy & hygiene:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Coordinator integrates branch `t3/fix-consult-card-selection`, restarts `gk-gateway` if needed, and resumes Live Run #16 through the guarded controller.
