# Wave 70G — Fix W9 `特別指導` Zero-Balance Pause (`unknown training balance`, Run #28)

## Goal

Unblock Live Run #28 (`20261229-193123-初-legend-氷渡香名江_メタモルフォーゼ_`, W9 step 86), which stopped safely with `screen=consult had no planned tap 4 times` (`wait_training_grid: unknown training balance`, `training.budget = 0`, `training.visible = []`), with a clean, fail-closed pure-Python root-cause fix (zero Rust changes, zero hardcoded pixel coordinates or card/idol names).

## Commit SHA

- `pending` (branch `t3/wave-70g-training-zero-balance`)

## Root Cause

Two compounding OCR/guard gaps caused W9 `特別指導` to pause when `p_points == 0` with `カスタマイズ可能スキルカードあと1枚` remaining:

1. **Top-bar OCR dropped both `29` from `29/30` (leaving `/30`) and the single-digit `0` P-point badge:** On `/tmp/run28_meta_paused6_scene.json` (steps 83–86 after step 80 `ack_custom_receipt` `balance=0` and step 82 `cancel_custom_picker` `一覧に戻る`), `_reread_week_stamina()` only matched `\d{1,3}[/|｜lI!]\d{1,3}` and skipped truncated `"/30"`. With `ws.stamina is None`, `_week_p_points_crop_plan()` returned `None`, so `_reread_week_p_points()` never ran and `cs.p_points` stayed `None`.
2. **Settled zero-balance grid rejected `cs.p_points is None` when `あと1枚` remained:** `exhausted_grid()` already accepted `verified_prior_balance(st)` when `visit_count == 2` (`あと0枚`), but `_plan_tokubetsu_shido()` and `completed_grid()` unconditionally failed closed on `cs.p_points is None` (`unknown training balance`), even when `st.p_points == 0` was just verified on the same visit and every non-dim grid card carried a `Pポイント不足` badge.

## Key Changes

- **`server/gk/agent/training.py`:**
  - Added strictly fail-closed `corroborated_zero_balance_grid(view, cs, st, *, frame=None)`: returns `True` only on a settled `特別指導` card grid (`not view.dialog`, not picker/confirm/exit modal, no `実行する`/`一覧に戻る` buttons, no active `tokubetsu_target_card`/`tokubetsu_selected_slot`, no enabled `upgrade_el`) when `cs.p_points is None`, `st.p_points == 0`, `verified_prior_balance(st)` is `True`, and every non-dim grid card (checked via `tile_evidence(frame, el)` when `frame` is present, failing closed on ambiguous brightness) carries `has_insufficient_pp_badge(view, el)` with at least one active card.
  - Updated `completed_grid()` to reuse `corroborated_zero_balance_grid()` (covering both `_plan_tokubetsu_shido()` and `_restore_training_menu()` on resume).
- **`server/gk/agent/produce.py`:**
  - Wired `training.corroborated_zero_balance_grid(v, cs, st, frame=frame)` into `_plan_tokubetsu_shido()` before `wait("unknown training balance")`.
  - Extended `_reread_week_stamina()` to also match truncated `[/|｜]\d{1,3}` stamina suffixes using an anchor-relative leftward crop bounded by left-side controls (zero hardcoded coordinates), recovering `29/30` and unblocking `_reread_week_p_points()` to read `0`.
- **`server/tests/agent/test_training_menu.py`:**
  - Added `test_wave70g_training_zero_balance_grid_exits_and_rereads_truncated_stamina` covering truncated-stamina + zero-P-point crop re-OCR, direct `scout_scene` exit with `ProduceGuard.check_tap == "allow"`, and fail-closed negatives (non-zero balance, empty/unverified history, pending cost, active target card, missing `Pポイント不足` badges, and open confirm modal).

## Verification / Replay Results

- **Isolated Run #28 saved-frame replay** (`/tmp/run28_meta_paused6_scene.json` + `/tmp/run28_meta_paused6.jpg` + `20261229-193123-初-legend-氷渡香名江_メタモルフォーゼ_.json`, read-only):
  - Direct `scout_scene(v, st, training_frame=frame, guard=ProduceGuard())` (with `cs.p_points is None`): `completed_grid == True`, `recommendation.best == {"kind": "exit", "reason": "all verified training prices exceed balance", "scored": False}`, `planned_tap == {"label": "終了", "point": [0.8963, 0.8479], ...}`, `ProduceGuard.check_tap == "allow"`.
  - Async crop re-OCR (`_reread_week_stamina` → `_reread_week_p_points` with RapidOCR): recovered stamina `29/30` (scale 2) and `p_points == 0` (scale 3), planning the same `終了` exit with `ProduceGuard.check_tap == "allow"`.
- **Unit tests & lint:** targeted pytest (`server/tests/agent/test_training_menu.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Resume Live Run #28 via the guarded controller and run full test suite + Critic review before pushing.
