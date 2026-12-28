# Wave 61P — Battle Pile-Picker `allow_base_match` Candidate Matching & Two-Direction Scrolling

## Goal

Fix `初星黒酢: target ('飛躍', (0, 0, 0, 0)) not found or unverified in pile picker` on Live Run #21 (`20261228-151332-初-legend-葛城リーリヤ_Agitato_`, W18 Final Exam Attempt 2 Turn 1) and enable clean `resume_exam` recovery from a mid-scrolled open `手札へ移動` modal (`/tmp/run21_agitato_retry_scene.json`).

## Commit SHA

`pending` (see `git log -1` on branch `t3/scroll-battle-pile-picker`)

## Root Cause

1. **`allow_base_match` omitted in `pile_picker_candidates()`:** The deck contained a single upgraded copy (`飛躍+`), which `read_piles` OCR'd as `飛躍` (so `_pile_target_allows_base_match(s, "飛躍") == True`). Although `pile_picker_selection_matches()` already accepted `allow_base_match=True`, `pile_picker_candidates()` in `server/gk/agent/battle_targets.py` did not accept `allow_base_match` and rejected the art tile `飛躍+` on Row 0 because `tile_canon.endswith("+") and not want_plus`.
2. **One-way (down-only) scrolling on resumed open modals:** After rejecting `飛躍+` on Row 0, `_pick_pile_drink_card()` scrolled down with `r.wheel(*anchor, 6)` from Rows 0–4 to Rows 1–5 (the 19 bottom tiles in `/tmp/run21_agitato_retry_scene.json`), scrolling `シュプレヒコール+`, `飛躍+`, `祝福+`, and `エキサイト+` off the top. On `resume_exam` (`_maybe_recover_open_pile_picker(..., initial_modal=view)`), a down-only scan immediately hits the bottom (`page_sig` unchanged) and never scrolls back up to Row 0.

## Key Changes

- **`server/gk/agent/battle_targets.py`** (pure Python, zero Rust changes, zero hardcoded coordinates):
  - Added `allow_base_match: bool = False` to `pile_picker_candidates()`: keeps strict `+` parity by default, and when `allow_base_match=True` (only enabled when `s.deck + s.discard` has a single `+` variant of the target), includes base-matched tiles as `label_exact=False` candidates so post-tap preview verification still runs before confirming `決定`/`移動`.
  - Added `pile_picker_scroll_drag(view, *, down=True)` deriving normalized `(start, end)` drag points strictly from detected tile bounding boxes and `confirm.y0`.
- **`server/gk/agent/road.py`** (pure Python, zero hardcoded coordinates):
  - Passed `allow_base_match=allow_base_match` into `battle_targets.pile_picker_candidates()` inside `_pick_pile_drink_card()`.
  - Factored `_try_page()` and `_scroll_step()` helpers inside `_pick_pile_drink_card()` (using `r.wheel` with `pile_picker_scroll_anchor()`, falling back to `r.drag` with `pile_picker_scroll_drag()` if `wheel` is absent), tracking `seen_sigs` across pages, updating `modal` on every settled scroll, and scanning upward (`notches = -6`, up to `max_scrolls + down_steps`) after hitting the bottom when `initial_modal is not None` (mid-modal `resume_lesson` / `resume_exam` recovery).
  - Preserved all fail-closed guards: stops when page signatures stop changing, fails closed if `pile_picker_modal(next_modal)` disappears mid-scroll, and never taps an unverified or wrong card.
- **`server/tests/agent/test_road_drink_targets.py`**:
  - Added `test_pile_picker_base_match_and_drag_scroll_down_on_19_tile_grid` (strict vs `allow_base_match=True`, tile-derived `pile_picker_scroll_drag`, and downward drag scroll on a 19-tile Run #21 grid).
  - Added `test_resume_exam_pile_picker_scrolls_up_from_bottom_and_fail_closed` (exact Run #21 mid-modal bottom-scrolled `resume_exam` recovery via `_maybe_recover_open_pile_picker`, plus fail-closed checks for target absent at both ends and modal lost mid-scroll).

## Verification

- **Isolated Run #21 replay (read-only):** `exam_resume.verify(dry_run=True)` against `/tmp/run21_agitato_retry_scene.json` and `run_id="20261228-151332-初-legend-葛城リーリヤ_Agitato_"` returned `None` (0 taps), `is_battle_pile_picker == True`, `pile_picker_op == "hand_pick"`, all 19 visible tiles verified in snapshot pile, `allow_base_match("飛躍") == True`.
- **Targeted pytest:** `tests/agent/test_road_drink_targets.py` + `tests/agent/test_battle_targets.py` — `96 passed` (`test_exam_resume.py` — `43 passed`, 1 pre-existing unrelated Run #3 `test_live_trace_1797917540_ev03_to_ev05_preserves_pct_buffs` failure unchanged from `HEAD`).
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Resume Run #21 W18 Final Exam Attempt 2 via `resume_exam` with `run_id`: `20261228-151332-初-legend-葛城リーリヤ_Agitato_`.
