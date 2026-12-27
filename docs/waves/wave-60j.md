# Wave 60J — Live `手札へ移動` Pile-Picker Matching & `resume_lesson` Mid-Modal Recovery

## Goal

Fix the Run #19 W16 `Vi SPレッスン` T4 pause (`Failed: 初星黒酢: unrecognized pile picker modal after 使う (waited 15 s for 初星黒酢 pile picker, saw 「手札へ移動」)`):

1. Match the real live `初星黒酢` `手札へ移動` / `移動` pile-picker modal (including post-tap card preview verification) in `server/gk/agent/battle_targets.py` and `server/gk/agent/road.py`.
2. Support strictly fail-closed `resume_lesson` recovery when paused inside an already-open `手札へ移動` modal, so the automated controller can cleanly finish the in-progress pile drink and continue the lesson with zero manual taps.

## Commit SHA

Pending commit (local branch `t3/pile-picker-resume-recovery`; not pushed).

## Key Changes

- **`server/gk/agent/battle_targets.py`**:
  - Generalized `_pile_picker_confirm()` to accept unique `移動` or `決定` confirm buttons (`_PILE_PICKER_CONFIRM_LABELS = frozenset({"移動", "決定"})`).
  - Added `_is_pile_picker_title()` (top header pill `手札へ移動` / `保留へ移動` / `山札の上へ移動`), `pile_picker_op()` (`hand_pick` / `hold_pick`), and `is_battle_pile_picker()` (requires a battle pile-picker title pill or `山札`/`捨札` zone header so non-battle modals never false-positive).
  - Updated `pile_picker_modal()` to anchor on the title pill after the placeholder `スキルカードが選択されていません` disappears on selection, and to exclude the lone top preview thumbnail tile from the selectable grid rows (derived purely from row geometry, zero hardcoded coordinates) so `pile_picker_selection_matches()` inspects the preview card name beside it.
  - Updated `pile_picker_selection_matches()` to read preview card names from `kind in ("text", "button", "icon")` above the grid tiles (excluding header pills/zone headers/tiles) and added `allow_base_match: bool = False` so unambiguous single-variant piles match `ひと呼吸` against `ひと呼吸+` while keeping strict `+` parity whenever both `X` and `X+` exist in the pile.
- **`server/gk/agent/road.py`**:
  - Added `_pile_target_allows_base_match()` (returns `True` strictly when the draw+discard pile contains a single `+` variant of the target base) and threaded `allow_base_match` through `use_drink()`, `_pick_pile_drink_card()`, and `_maybe_recover_open_pile_picker()`.
  - Extended `_pick_pile_drink_card()` with `initial_modal: View | None = None` to reuse the exact same candidate selection, post-tap preview verification, `移動`/`決定` confirmation, scroll fallback, and modal-close checks when resuming an already-open modal — and when `initial_modal` already has `confirm.state == "primary"` with a matching preview, proceed directly to tapping `移動` without re-tapping the tile.
  - Added fail-closed `_maybe_recover_open_pile_picker()` called at `play_battle()` entry strictly when `is_lesson and battle_spec and r.lesson_trace_windows`: validates `current.json`, lesson trace window, `.config.json`, and aligned `.state.json`, verifies the unique legal supported pile drink matching `pile_picker_op(view)` and that all visible modal tiles are a subset of the snapshot's `deck + discard`, selects the top unambiguous target via `search.evaluate_choices(..., objective="lesson")`, completes the modal via `_pick_pile_drink_card(..., initial_modal=view)`, and persists the post-drink state to `<trace>.state.json` before normal battle HUD/pile/trace resume.
- **`server/gk/agent/produce.py`**:
  - Classified `battle_targets.is_battle_pile_picker(v)` as `lesson_or_exam` (`cues=("pile_picker",)`) in `inspect_produce_screen()` so `resume_lesson` entry recognizes `手札へ移動` instead of `unknown`.
  - Skipped `sync_bottom_bar_drinks` / `_recover_visible_drinks` in `_run_battle_handoff()` when `view` is an open pile-picker modal (occluded background drink bar).
- **`server/tests/agent/test_road_drink_targets.py`**:
  - Added live `手札へ移動` / `移動` 4×4 modal replay + post-tap preview + negative guard tests (`test_live_move_to_hand_pile_picker_modal_and_selection_preview`).
  - Added end-to-end positive and fail-closed negative tests for `_maybe_recover_open_pile_picker` (`test_resume_lesson_recovers_open_move_to_hand_pile_picker`).

## Verification

- **Live saved frame & scene replay (`/tmp/run19_agitato_w16_end.jpg`, `/tmp/run19_agitato_w16_scene.json`)**:
  - `produce.inspect_produce_screen(v)` → `lesson_or_exam`, `cues=('pile_picker',)`.
  - `battle_targets.pile_picker_modal(v)` → `confirm=('移動', state='dim')`, `16` card tiles (background `厳選初星マキアート` drink tile excluded).
  - `battle_targets.pile_picker_candidates(v, ...)` → `なりきりデビル+` (1), `最高傑作` (1), `飛躍+` (2), `パンプアップ+` (1), `一発勝負` from `発勝負` (1), `覚醒+` (1).
  - `produce._resume_stopped_lesson(data_dir, state, "20261227-205945-初-legend-葛城リーリヤ_Agitato_")` → `True` (W16 `Vi SPレッスン`, `trace_windows` populated).
- **Live selected-preview replay (`/tmp/run19_agitato_w16b_end.jpg`, `/tmp/run19_agitato_w16b_scene.json`)**:
  - `battle_targets.pile_picker_modal(v)` → `confirm=('移動', state='primary')`, `16` grid tiles (preview thumbnail `ひと呼吸` excluded).
  - `battle_targets.pile_picker_selection_matches(v, "ひと呼吸", allow_base_match=True)` → `confirm` (`True`, matched via `kind="icon"` preview `"ひと呼吸+"`).
  - `battle_targets.pile_picker_selection_matches(v, "ひと呼吸", allow_base_match=False)` → `None` (`False`, strict `+` parity when ambiguous).
  - `battle_targets.pile_picker_selection_matches(v, "祝福", allow_base_match=True)` → `None` (`False`, wrong card rejected).
- **Tests & Checks**:
  - `pytest server/tests/agent/test_road_drink_targets.py server/tests/agent/test_drink_recovery.py -q`: `88 passed`.
  - `python3 tools/check_policy_tags.py`: passed.
  - `git diff --check`: clean.
  - Rust modified: **No** (pure Python).

## Next Steps

- Resume Run #19 via `produce-play` with `resume_lesson="20261227-205945-初-legend-葛城リーリヤ_Agitato_"` to complete the open `初星黒酢` modal on W16 `Vi SPレッスン` T4 and finish the run.
