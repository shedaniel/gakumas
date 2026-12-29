# Wave 70Q — Fix W9 `特別指導` `unverified training menu context` on dropped `カスタマイズ上限` OCR (Run #29)

## Goal

Fix Live Run #29 (`20261229-225840-初-legend-氷渡香名江_メタモルフォーゼ_`, W9 steps 20–23) pausing 4× with `wait_training_grid: unverified training menu context` after returning via `一覧に戻る` (`510P`, `カスタマイズ可能スキルカードあと1枚`) from a maxed 3-option card (`深呼吸+` `好調+ Lv3`).

## Commit SHA

`pending` (branch `t3/wave-70q-training-menu-context`)

## Root Cause

On `/tmp/run29_meta_paused3_scene.json` (`/tmp/run29_meta_paused3.jpg`), after step 19 tapped `一覧に戻る` (`cancel_custom_picker`, `verified maximum levels on this card`), the returned `特別指導` grid displayed `深呼吸+` (`集中+3` / `集中が3以上の場合、好調 7ターン`), `カスタマイズ` (`dim`), `終了` (`secondary`), `カスタマイズ可能スキルカードあと1枚`, and all 3 horizontal option pills dimmed (`パラメータ追加 P 70`, `集中+ P 40`, `好調+`), each visually bearing a `カスタマイズ上限` badge. However, PP-OCR dropped the 3rd `カスタマイズ上限` text box under `好調+` (`cap_count == 2 != len(entry["options"]) == 3`).

`training.completed_grid()` in `server/gk/agent/training.py` required exact `sum(norm(e.text).count("カスタマイズ上限") for e in view.elements) == len(entry["options"])` for maxed cards. When that check returned `False`, `_plan_tokubetsu_shido()` fell through to `training.plan_menu()`, which had `st.tokubetsu_target_card is None` and `cs.customize_el.state == "dim"` and emitted `wait_training_grid: unverified training menu context`.

## Key Changes

- **`server/gk/agent/training.py`**: Added DRY, strictly fail-closed `_maxed_menu_verified(view, header, entry, grid_top)` and wired it into `completed_grid()` (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names):
  - Rejects any active/primary button (`state not in ("dim", "disabled")`) or `あと\d+回` label in the horizontal menu strip (`header.centre[1] < e.centre[1] < grid_top`).
  - Preserves the exact `cap_count == len(options)` fast path.
  - When `0 < cap_count < len(options)` (OCR dropped one or more `カスタマイズ上限` badges), corroborates every master option in `entry["options"]` against a distinct dimmed button in the menu strip via existing `option_label(ocr_norm.strip_icon_glyphs(btn.text))` and `_option_label_matches()`.
  - Strictly fails closed on `cap_count == 0`, `cap_count > len(options)`, missing/mismatched dimmed buttons, non-dim `カスタマイズ`, dialogs, or missing `cancel_custom_picker` history.
- **`server/tests/agent/test_training_menu.py`**: Added `test_wave70q_maxed_grid_with_dropped_cap_badge_verifies_and_fails_closed` covering the dropped-badge positive case, 8 fail-closed negatives (`カスタマイズ` primary, option button primary, `あと1回` present, `cap_count == 0`, missing 3rd dimmed button, mismatched option label, open dialog, missing `cancel_custom_picker` history), and an isolated `tmp_path` replay of `/tmp/run29_meta_paused3_scene.json` + `.jpg` + Run #29 state JSON.

## Verification / CRN Results

- **Unstubbed live saved-frame replay** (`/tmp/run29_meta_paused3_scene.json` + `/tmp/run29_meta_paused3.jpg` + Run #29 state JSON, read-only):
  - `training.completed_grid(v, cs, st, frame=frame) == True`
  - `produce.scout_scene(v, st, deals=4, guard=guard, training_frame=frame)` plans `select_custom_card` -> `ひと呼吸+ (元気追加)` (`70P`, `ΔEval +1851.75`, anchored tap `ひと呼吸 @ [0.1667, 0.67705]`) with `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest**:
  - `server/tests/agent/test_training_menu.py`: `48 passed`
  - `server/tests/agent/test_training.py -k "completed_grid or return_from or unverified or maxed"`: `7 passed`
- **Policy & hygiene**:
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean

## Next Steps

- Integrate onto `main` after review and resume Live Run #29 through the guarded controller.
