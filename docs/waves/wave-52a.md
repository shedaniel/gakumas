# Wave 52A — Fix `slot20.py` Challenge P-item Mixed Rows & `icon` Detail Title

## Goal

Diagnose and fix `server/gk/agent/slot20.py` failing to select `ポータブルスピーカー` during Live Run #14 setup (`葛城リーリヤ【Agitato】`, parked on `チャレンジPアイテム選択`), without adding hardcoded coordinates or item names and while keeping all fail-closed safety guards intact.

## Root Cause

Read-only inspection of `/tmp/run14_agitato_end.jpg`, `/tmp/run14_agitato_scene.json` (`seq=172885`), `/media/gakumas/data/produce/runs/20261226-063424-初-legend-葛城リーリヤ_Agitato_.jsonl`, and `gk-actions.service` logs (`15:42–15:45`) confirmed that Wave 50A (`7f32a818`) did **not** cause the regression; instead, two pre-existing DMM/x11 perception-shape gaps in `slot20.py` compounded on the bottom page of the Challenge P-item picker:

1. **Mixed `button` + `text` rows dropped in `_challenge_picker_rows()`:** Perception emitted only the currently-selected (orange-bordered) row (`ボイスレコーダー`, `y=0.5625..0.6458`) as `kind="button"`, while emitting the two unselected rows below it (`ダンス上昇` = `ポータブルスピーカー`, `y=0.6781..0.7334`, and `ピュアル上昇` = `メイクアップミラー`, `y=0.7802..0.8355`) as `kind="text"`. Because `_challenge_picker_rows` returned immediately whenever `btn_rows` was non-empty (`if btn_rows: return btn_rows`), rows 2 and 3 were dropped completely, so `_select_challenge` could never tap `ポータブルスピーカー` on the bottom page.
2. **Detail-panel title emitted as `kind="icon"` missed in `challenge_picker()`:** Perception emitted the selected item title (`ボイスレコーダー`, `box=[0.3185, 0.1469, 0.337, 0.1115]`) as `kind="icon"` (merged with the slot strip above it). Because `challenge_picker` searched only `els(scene, ("text",))` in the detail panel, it fell through to the description line (`スキルカード獲得時、所持スキルカードが17`) and returned `selected=None`.

## Key Changes

- **`server/gk/agent/slot20.py`:**
  - `_challenge_picker_rows(scene, heading, cancel)`: Always collects `btn_rows` **and** clusters any non-overlapping left-column `text` rows (`not any(b.y0 - 0.015 <= e.cy <= b.y1 + 0.015 for b in btn_rows)`, `e.y1 <= cancel.y0 - 0.02`), returning `sorted(btn_rows + text_rows, key=lambda e: e.cy)`.
  - `challenge_picker(scene)`: Inspects `("text", "icon")` (with `e.w < 0.8` and the existing anchor bounds above `heading.y0`), preferring the topmost element whose `snap_challenge_name(e.text)` matches a known Challenge P-item (with a snapped `("button",)` fallback that naturally rejects top-bar slot buttons like `"3"` or `"④20 2 ×"`), and falling back to `first(panel)` when no item is selected (`…選択されていません`).
- **`server/tests/agent/test_slot20.py`:**
  - Added `test_challenge_picker_mixed_button_and_text_rows_and_icon_title_wave52a` embedding the exact `/tmp/run14_agitato_scene.json` payload: verifies all 3 rows are recovered, `selected == "ボイスレコーダー"`, `Writer._select_challenge` taps row 2 (`ダンス上昇`) and verifies `ポータブルスピーカー` even as `kind="icon"`, and `produce._scout_live_scene` recovers from the parked `チャレンジPアイテム選択` modal via `cancel_setup_picker` (`キャンセル`).

## Parked-Modal Recovery Audit

- **Fresh `produce` (no `resume_id`/`campaign_id`):** Cleanly recovers without manual input — `produce._scout_live_scene` classifies the parked `チャレンジPアイテム選択` modal as `setup_wizard` (`step="challenge_item_picker"`), plans `cancel_setup_picker` (`キャンセル` at `[0.3037, 0.90625]`, accepted by `ProduceGuard`), and returns to `step2_support` to re-run `write_slot20`.
- **`resume` (`resume_id`/`campaign_id`):** Refuses `setup_wizard` by design (`cannot resume a lesson on setup_wizard`), since Run #14 stopped during setup before Week 1.
- **`Run.home()`:** Raises `no way home` from `チャレンジPアイテム選択` (no `home`/`back`/`close`/`menu` icon or `確認` dialog), so fresh `produce` is the clean automated recovery path.

## Verification

- `test_slot20.py` + `test_produce_guard.py` + `test_produce_screen_rust.py` (with worktree `PYTHONPATH=server` and read-only masterdata): `166 passed`.
- `test_produce.py -k "slot20 or challenge or setup_wizard"` (with worktree `PYTHONPATH=server` and read-only masterdata): `7 passed` (`293 deselected`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate `t3/fix-slot20-challenge-pitem`, restart `gk-actions` if needed, and start a fresh `produce` run for `葛城リーリヤ【Agitato】` (which will cancel the parked `チャレンジPアイテム選択` modal and complete Challenge P-item + Slot 20 setup cleanly).
