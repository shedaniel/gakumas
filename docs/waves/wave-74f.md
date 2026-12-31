# Wave 74F — Fix Detached Header on Memory Photo Save Dialog

## 1. Goal

Resolve the Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`, Sense, `初 レジェンド`) post-Final-Evaluation (`Rank S / 14,454`) `produce-memory (mode=finish)` guard pause on the end-of-produce memory photo save confirmation dialog:
- Run ID: `20261231-045206-初-legend-紫雲清夏_Tame-Lie-One-Step_`
- Stop reason: `GUARD BLOCKED [unexpected_popup] tap='決定' (confirm end-of-produce memory photo save) matched='' reason=refusing confirm tap '決定' on unexpected dialog 「」 scene=dialog 「」`
- Evidence: `/tmp/speedrun_paused61.jpg` and `/tmp/speedrun_paused61_scene.json`

## 2. Commit SHA

`pending` (branch `t3/wave-74f-memory-save-dialog`, Stage 1 commit prior to amend: `66eff9137c7133f3169c1110d61f1c88f340aaad`)

## 3. Root Cause & Key Changes

On the end-of-produce memory photo save confirmation modal, the photo preview image visually splits the `確認` header bar (`[0.037, 0.3635, 0.7667, 0.049]`) from the lower white text/button region (`[0.037, 0.7125, 0.9259, 0.1938]`). The `dialog` detector boxed only the lower region (`text=""`), leaving `確認` detached `0.349` above `dialog.y0`. Rust `crates/gk-produce-ui/src/guard.rs::resolve_dialog_header` only searches within `|ey - dy| <= 0.05` of `dialog.y0`, so it missed `確認` and blocked `決定` as `unexpected_popup` (`dialog 「」`), even though Rust's `is_memory_photo_save_confirm` and `is_exempt_photo_delete_notice` already recognized the modal.

- **`server/gk/agent/produce_guard.py`**:
  - Extracted shared `MEMORY_PHOTO_SAVE_PROMPT_TOKENS` and `has_memory_photo_save_prompt()`.
  - Added strictly fail-closed `sanitize_memory_photo_save_dialog_items()` wired into `_guard_items(scene)` before Rust `guard_classify_danger` / `guard_check_tap`.
  - Attaches `"確認"` onto the single untitled `dialog` box ONLY when all anchor-relative structural checks pass: single untitled `dialog`, horizontally aligned `確認` header bar strictly above it (with no intervening aligned header button), memory-photo-save prompt `text` inside the dialog box, `キャンセル` and `決定`/`決定する` buttons aligned at/below the dialog, and zero jewel/money/AP/gacha/error/follow/destructive/spend disqualifiers anywhere on screen. Never bypasses Rust `guard_check_tap`.
- **`server/gk/agent/memory_finish.py`**:
  - Updated `is_photo_save_confirm()` to reuse `produce_guard.has_memory_photo_save_prompt()` (DRY).
- **`server/tests/agent/test_produce_guard.py` & `server/tests/agent/test_memory_finish.py`**:
  - Added `tmp_path`-isolated `/tmp/speedrun_paused61_scene.json` replay, scale-invariance test, 10 negative fail-closed tests (untitled non-memory dialog, jewel, real-money, rental `フォロー確認`, generic `確認`, missing header, intervening header, prompt outside dialog, error cue, forbidden label), and end-to-end `produce_memory (mode=finish)` flow test through real `ProduceGuard`.

Pure Python fix (zero Rust changes, zero hardcoded idol/card names or pixel coordinates, zero weakened fail-closed guards).

## 4. Verification / CRN Results

- **Saved-frame replay (`/tmp/speedrun_paused61_scene.json`):**
  - `memory_finish.is_photo_save_confirm(v) == True`, planned button `決定`
  - `ProduceGuard().check_tap(v, "決定", "confirm end-of-produce memory photo save")` → `decision == "allow"`, `screen_summary == "dialog 「確認」"`
  - Negative fail-closed replays (`untitled_non_memory`, `jewel_dialog`, `money_dialog`, `rental_follow_dialog`, `wrong_screen_no_memory_body`) all return `GuardBlocked`.
- **Automated checks:** targeted `pytest` (`test_produce_guard.py`, `test_memory_finish.py`), `python3 tools/check_policy_tags.py`, and `git diff --check HEAD~1..HEAD`.

## 5. Next Steps

Integrate `t3/wave-74f-memory-save-dialog` and complete Speedrun Idol #9's `produce-memory (mode=finish)` flow through the guarded controller.
