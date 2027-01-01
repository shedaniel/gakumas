# Wave 76V — Tolerate blurred top-HUD P-points on verified `特別指導終了確認`

## Goal and commit

Fix `screen=consult had no planned tap 4 times` on `特別指導終了確認` (`終了する`) when exiting W9 `特別指導` after a scored `no positive training gain` decision (`20270101-035659-初-legend-葛城リーリヤ_白線_`, steps 220–224, `/tmp/live_paused15.jpg`, `/tmp/live_paused15_scene.json`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76v.md`.

## Root cause

At step 220, the controller evaluated the W9 `特別指導` grid at `p_points=430`, decided `no positive training gain` (`best={"kind": "exit", "scored": True}`), and tapped `×終了`, setting `tokubetsu_pending_confirm=("exit_scored", ts, 430)`. When the game opened `特別指導終了確認`, Unity blurred the entire backdrop behind the bottom modal, including the top-center `P 430` HUD. PP-OCR misread the blurred `430` as `text: "630"` (`score=0.705`, `box=[0.5278, 0.0896, 0.0704, 0.0198]`), so `parse_consult_screen` returned `cs.p_points=630`:

1. **In-session (`server/gk/agent/produce.py::scout_scene`):** Because step 220 was a `training` action (`training_debit.last_training_action(st)` truthy) and `cs.p_points (630) != st.p_points (430)`, `scout_scene` returned `wait_training_grid: training balance conflicts with the latest transaction` four consecutive times before `_plan_tokubetsu_shido` could confirm `終了する`. Even without `last_training_action`, assigning `st.p_points = cs.p_points` would have corrupted `st.p_points` to `630` and broken `pending[2] == budget`.
2. **Resume (`server/gk/agent/produce.py::_restore_training_menu`):** Resuming directly onto `特別指導終了確認` required `cs.p_points in (None, state.p_points)` and raised `ValueError("unverified training exit confirmation")` whenever the blurred top HUD produced a misread integer (`630 != 430`).

## Key changes

- **Shared anchor-relative exit-confirm balance helper (`server/gk/agent/training.py`):** Added `exit_confirm_balance_ok(view, cs, expected_p_points)` (plus `_matches_ppoints_token`) accepting `cs.p_points is None` or `cs.p_points == expected_p_points`, and tolerating a mismatching `cs.p_points` on `cs.is_exit_confirm` **only** when:
  - neither `cs.is_exchange_confirm` nor `cs.is_customize_confirm` is set,
  - no element on screen contains explicit `Pポイント` / `Ppt` text,
  - an unambiguous non-`primary` exit-confirm header/prompt anchor sits strictly above `cs.confirm_el`, and
  - every element encoding `cs.p_points` is non-state `kind == "text"` strictly above the modal header, above any card tiles, and in the upper half above the modal header (`centre[1] < modal_top * 0.5`; zero hardcoded coordinates or card names).
- **DRY reuse across live & resume paths (`server/gk/agent/produce.py`):**
  - `scout_scene()` preserves `st.p_points` and skips the transaction-conflict / truncation waits when `cs.is_exit_confirm and training.exit_confirm_balance_ok(v, cs, st.p_points)`.
  - `_restore_training_menu()` checks `(info := inspect_produce_screen(v)).kind == "consult" and not info.danger.dangerous` and `training.exit_confirm_balance_ok(v, cs, state.p_points)` on both verification captures.
- **Hermetic regression tests (`server/tests/agent/test_training.py`):** Added `test_wave76v_exit_confirm_blurred_hud_ppoints_and_fail_closed` covering `exit_confirm_balance_ok` (positive + shifted layout + explicit `Pポイント`/button/in-modal negatives), in-session step-220→221 replay, full `produce_play` `resume_campaign` replay with `GK_ACCOUNT_GUARD=enforce`, and fail-closed negatives (unrequested exit modal, unscored exit with `まだカスタマイズ可能`, explicit `所持Pポイント 630`, jewel/purchase/memory-delete/retire dialogs, and standalone `スキルカード削除確認`).
- **Docs (`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-76v.md`):** Documented the Unity backdrop-blur `特別指導終了確認` HUD OCR artifact and wave summary.

## Verification

- **Offline live replay (`/tmp/live_paused15_scene.json` + `/tmp/live_paused15.jpg` + `20270101-035659-初-legend-葛城リーリヤ_白線_.json`):**
  - In-session right after step 220: `confirm_exit` plans `終了する` at `[0.6972, 0.90625]`, preserves `st.p_points == 430`, `ProduceGuard -> allow`, `AccountGuard -> allowed` (`capability={'kind': 'exit_visit'}`, `lease='in_produce'`).
  - Full `produce_play` `resume_campaign` (`GK_ACCOUNT_GUARD=enforce`): `_restore_training_menu` succeeds, step 1 taps `終了する` (`ProduceGuard -> allow`, `AccountGuard -> allowed`), saved checkpoint keeps `p_points == 430`.
- `pytest -q server/tests/agent/test_training.py`: **64 passed**.
- `pytest -q server/tests/agent/test_produce.py -k "test_training_exit_confirm_resume"`: **2 passed**.
- `pytest -q server/tests/agent/test_produce_guard.py server/tests/agent/test_account_guard.py`: **219 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main`, restart `gk-actions` if required by the orchestrator, and resume the guarded live run `20270101-035659-初-legend-葛城リーリヤ_白線_` from W9 `特別指導終了確認`.
