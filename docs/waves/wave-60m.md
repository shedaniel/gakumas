# Wave 60M — Fix OCR icon-prefixed pile-picker title & background hand-card exclusion (Run #20 W4)

## Goal

Fix `battle_targets._is_pile_picker_title()` rejecting OCR icon-prefixed headers (`'口 手札へ移動'`) on the `初星黒酢` battle pile-picker modal (Run #20 W4 `Vi.レッスン` T1), and exclude much larger background hand cards visible behind shorter pile-picker grids from `battle_targets.pile_picker_modal()` so `resume_lesson` pile-subset verification succeeds.

## Commit SHA

`pending` (recorded on `t3/fix-pile-picker-modal-detection`; pure Python, zero Rust changes).

## Key Changes

- **[server/gk/agent/battle_targets.py](../../server/gk/agent/battle_targets.py):**
  - Replaced ad-hoc `_PILE_PICKER_TITLE_RE` with `_PILE_PICKER_TITLES` + `_pile_picker_title_op()` reusing the shared Rust-backed `ocr_norm.strip_picker_icon_prefix()` helper (strictly requiring `el.kind in ("button", "text")`, `el.box[1] < 0.15`, and at most one leading OCR icon glyph such as `口`/`□`/`◇`/`ニ` before exact pile-picker titles `手札へ移動`/`手札に移動`/`保留へ移動`/`保留に移動`/`山札(?:の上)?(?:へ|に)移動`). Body/description clauses, multi-char prefixes, alphanumeric/regular-kanji prefixes, and elements at `y >= 0.15` remain strictly rejected.
  - Added geometry-derived `_is_background_hand_row(row, ref_row)` (`t.w >= 1.25 * ref_w and t.h >= 1.40 * ref_h` for every tile in a trailing row) in `pile_picker_modal()` to exclude trailing rows of larger blurred battle hand cards (`w≈0.269, h≈0.173`) visible behind shorter `< 4`-row pile grids (`w≈0.166, h≈0.093`), while guarding the top preview-thumbnail check with `not _is_background_hand_row(rows[1], rows[0])` so 1-card pile grids with visible hand cards are never dropped.
- **[server/tests/agent/test_road_drink_targets.py](../../server/tests/agent/test_road_drink_targets.py):**
  - Added Run #20 W4 live-layout positive replay (`'口 手札へ移動'`, 10 grid tiles, top preview thumbnail, 3 larger background hand cards, `pile_picker_op`, `pile_picker_selection_matches`, `produce.inspect_produce_screen`, 1-card pile edge case, and end-to-end `_maybe_recover_open_pile_picker` recovery) plus parametrized negative fail-closed tests.

## Verification

- **Live Run #20 W4 replay (`/tmp/run20_agitato_done_scene.json` + Run #20 W4 trace snapshot):**
  - `battle_targets.pile_picker_modal(v)` → `confirm=('移動', 'primary')`, `len(tiles) == 10` (all 10 deck cards; top preview thumbnail + 3 hand cards `タイミングの基本`/`ステップの基本`/`エキサイト` excluded)
  - `battle_targets.pile_picker_op(v)` → `'hand_pick'`
  - `battle_targets.pile_picker_selection_matches(v, "ひと呼吸")` → `confirm` (`True`)
  - `produce.inspect_produce_screen(v)` → `lesson_or_exam`, `cues=('pile_picker',)`
  - Snapshot subset check against Run #20 W4 `.state.json` → `matching_slots=[1]` (`['初星黒酢']`), `missing=[]`
- **Targeted pytest:** `server/tests/agent/test_road_drink_targets.py` + `server/tests/agent/test_drink_recovery.py` → `97 passed`.
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Restart `gk-actions.service` if needed and resume Run #20 W4 via guarded `resume_lesson`.
