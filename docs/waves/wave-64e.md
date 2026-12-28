# Wave 64E — Bounded `Pドリンク詳細` `使う` Retry & Mid-Modal `resume_lesson` Cancel Recovery (Run #24 W7)

## 1. Goal

Fix the Live Run #24 (`20261228-222347-初-legend-葛城リーリヤ_Agitato_`) W7 Vo Lesson T3 failure (`Failed: 初星ホエイプロテイン: P-drink detail still open after 使う`) and allow `resume_lesson` / `resume_exam` to cleanly dismiss an already-open `Pドリンク詳細` modal via `× キャンセル` (never `使う`) and continue Turn 3, in pure Python only (zero Rust edits so `gk-actions` can restart immediately without rebuilding `libgk_py.so`).

## 2. Commit SHA

- Branch: `t3/wave-64e-pdrink-use-retry-and-resume`
- Commit: local commit (see `git log -1`)
- Rust modified: **No**

## 3. Root Cause & Key Changes

- **Root Cause (`use_drink()`):** In Run #24 evidence (`events.jsonl` `seq=264–267`), `confirm_view` was read `0.68s` after `poke` while the bottom-sheet `Pドリンク詳細` modal was still sliding up (`使う` at `box=[0.518, 0.941, 0.356, 0.059]`, centre `y=0.970`). When `r.tap(use_btn)` fired `0.64s` later, the sheet had finished sliding up (`使う` settled at `box=[0.522, 0.877, 0.352, 0.058]`, bottom edge `y=0.935`), so the tap missed below the button and `post` saw `Pドリンク詳細` still open.
- **Root Cause (`resume_lesson`):**
  1. `produce_play(resume_lesson=...)` only handled open lesson inventory overlays (`_interrupted_inventory_close`), not an open `Pドリンク詳細` / `Pドリンク使用確認` modal, causing `inspect_produce_screen()` (`setup_modal`) to abort with `cannot resume a lesson without a live lesson HUD`.
  2. When a resumed campaign segment begins directly on `week_schedule` with a 1-step `confirm_selected` (`planned_tap={"label": "Vo.レッスン"}`, as in Run #24 after Wave 64D), `_confirmed_lesson()` required `end >= 2` and returned `None`, rejecting `_resume_stopped_lesson()`.
- **Changes (pure Python, zero hardcoded coordinates/names):**
  - `server/gk/agent/road.py` (`use_drink()`): When `post` after the first `使う` tap still shows the exact same verified `Pドリンク詳細` modal (`not post.dialog`, no `決定`/`選択`, active primary `使う`, and `_drink_modal_matches(post, drink_name)`), perform one bounded re-tap of `使う` on the settled button (re-checked via `guard.check_tap`) and re-verify fail-closed. Mismatched drinks, dialogs, missing/dim `使う`, or modals still open after the single retry continue to fail closed.
  - `server/gk/agent/exam_resume.py`: Extracted shared DRY helpers `is_open_drink_modal()`, `_resolve_interrupted_drink()`, and `cancel_interrupted_drink()` (reusing `interrupted_drink()` and `drink_cancel()`) and refactored `exam_resume.verify()` to call them.
  - `server/gk/agent/produce.py`:
    - Wired `elif exam_resume.is_open_drink_modal(first_view):` into `produce_play()`'s `resume_lesson` entry path using `exam_resume.cancel_interrupted_drink()` to verify two consecutive frames, dismiss via `× キャンセル` (`allow_cancel=True`, never `使う`), and wait for the lesson HUD (`lesson_or_exam`) before handing off to battle.
    - Extended `_confirmed_lesson()` to recognize a verified 1-step `confirm_selected` lesson entry (`end == 1`, non-merged `Vo/Da/Vi` `レッスン` label, excluding `追い込み`) on a resumed campaign segment.
  - `server/tests/agent/test_road_drink_targets.py`: Added focused unit tests for `use_drink()` bounded 1-retry & fail-closed mismatch/stuck guards and `resume_lesson` mid-modal `Pドリンク詳細` cancel recovery (`dry_run=1`, `dry_run=0`, and mismatched-drink fail-closed).

## 4. Verification

- **Isolated `tmp_path` replay of Run #24** (`20261228-222347-初-legend-葛城リーリヤ_Agitato_` + `/tmp/run24_agitato_paused3_scene.json` + `/tmp/run24_agitato_paused3.jpg`): `produce_play(resume_lesson=..., dry_run=1)` returned `"dry_run: verified open lesson P-drink modal"` and planned `[dry_run] would tap 「× キャンセル」 @ (0.304,0.906)` (zero taps, never `使う`).
- **Targeted pytest:**
  - `server/tests/agent/test_road_drink_targets.py -k "drink or resume" -q`: **96 passed**
  - `server/tests/agent/test_drink_recovery.py -q`: **27 passed**
- **Checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## 5. Next Steps

- Merge / restart `gk-actions` (no Rust rebuild needed) and resume Live Run #24 via `resume_lesson="20261228-222347-初-legend-葛城リーリヤ_Agitato_"`.
