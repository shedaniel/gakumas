# Wave 70M — Fix passive `メモリー変換` false `destructive_action` on generated Memory A screen (Run #28)

## Goal

Prevent `produce-memory` (`mode=reroll` / `mode=finish`) from aborting with `GUARD BLOCKED [destructive_action]: produce-memory aborted on dangerous screen (destructive_action): メモリー変換 | プロデュース | ステージ | 中間試験/1次オーディション後に獲得 | センスのみ` on a verified, dialogless generated-memory result screen when PP-OCR drops or misreads `次へ` (e.g. `次` / `次ヘ` or mid-slide-in) while the passive `メモリー変換` button is already visible.

## Commit SHA

`pending` (branch `t3/wave-70m-memory-convert-passive-guard`, local commit before integration)

## Root Cause

1. At `06:29:54` in Live Run #28 (`20261229-212503-初-legend-氷渡香名江_メタモルフォーゼ_`), `produce-memory` tapped `TAP` (`advance post-memory screen`) to reveal the generated Memory A detail screen.
2. On the next frame (`06:29:56`), `produce_guard.classify_danger(v)` called Rust `guard_classify_danger`, whose `is_generated_memory_detail_screen()` in `crates/gk-produce-ui/src/guard.rs` hard-required an exact bottom `norm_text == "次へ"` (`y >= 0.82`) before exempting the passive secondary `メモリー変換` button (`y ≈ 0.3156`).
3. Because `次へ` was absent during slide-in or misread by PP-OCR (e.g. `次` / `次ヘ`, as seen 40s earlier on photo selection `tap 「次」`), Rust `is_generated_memory_detail_screen()` returned `false` and flagged the passive `メモリー変換` button as `destructive_action`, aborting `produce-memory` immediately before `/tmp/run28_meta_paused13_scene.json` settled with `次へ` present.

## Key Changes

- [server/gk/agent/memory_finish.py](../../server/gk/agent/memory_finish.py):
  - Added DRY helpers `_is_pixel_box()`, `_is_passive_memory_convert_item()` (reused by `_has_active_memory_convert_prompt()`), `_is_verified_memory_result_items()`, `is_memory_result_screen()`, and `sanitize_passive_memory_convert_items()` (pure Python, zero Rust changes, zero hardcoded pixel coordinates or idol/card names).
  - Strictly fail-closed: omits passive `メモリー変換` items before Rust scene evaluation **only** when zero `dialog` items and zero modal/confirm/cancel/spend/danger/destructive disqualifiers are present, every `メモリー変換`/`変換` item is strictly passive (non-primary `button`/`text`, below top-bar title, strictly above the `プロデュース`/`ステージ` tab row), both `プロデュース` and `ステージ` tabs sit on the same horizontal row, and at least one footer anchor (`次へ`/`次`/`次ヘ` or `再生成` below the tabs, or `メモリー一覧`) is present.
- [server/gk/agent/produce_guard.py](../../server/gk/agent/produce_guard.py):
  - Wired `sanitize_passive_memory_convert_items()` into `_guard_items()` alongside `sanitize_wednesday_ticket_items()`, never touching `label_raw` in `check_tap()` so tapping `メモリー変換` / `変換` / `変換する` / `削除` / `売却` always remains strictly blocked (`GuardBlocked [destructive_action]`).
- [server/tests/agent/test_memory_finish.py](../../server/tests/agent/test_memory_finish.py):
  - Added `test_wave70m_passive_memory_convert_guard_and_replay` covering `/tmp/run28_meta_paused13_scene.json` (full, `次へ`-dropped, `次`, `次ヘ`, and simplified-kanji `メモリー変换`), `check_tap` allow on `次へ`/`ステージ`, `GuardBlocked [destructive_action]` on `メモリー変換`/`変換`/`変換する`/`削除`/`売却`, end-to-end `run_auto_memory(mode="finish")` replay starting on the `次へ`-dropped frame, and 10 fail-closed negative cases (confirm dialog, dialogless confirm text, `確認`, primary/top-bar/below-tabs `メモリー変換`, missing tabs/footer, jewel cue).

## Verification / CRN Results

- **Targeted pytest**: `server/tests/agent/test_memory_finish.py` + `server/tests/agent/test_produce_guard.py`: `86 passed, 1 skipped`.
- **Checks**: `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` clean.

## Next Steps

- Integrate and resume Live Run #28 `produce-memory`.
