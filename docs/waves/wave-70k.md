# Wave 70K — Recognize fragmented decimal-percentage asset-download progress screens as loading/transition (Run #28)

## Goal

Prevent Live Run #28 (`20261229-204707-初-legend-氷渡香名江_メタモルフォーゼ_`, W18 steps 164–167) and future first-time MV/asset downloads from tripping the 4-frame `Unknown screen limit reached (4/4)` stop when OCR fragments `データダウンロード中` around a decimal progress percentage (`タダ | 91.32% | ウンロ`).

## Commit SHA

`pending` (branch `t3/wave-70k-download-progress-loading`, local commit before integration)

## Root Cause

1. At W18 step 163 (`ts: 1798578636.90`), `event_choice` tapped `早送り` before entering the post-Final-Exam MV.
2. On steps 164–167 (`ts: 1798578637.74–1798578639.90`), the game displayed an in-game asset-download progress screen, whose OCR fragmented `データダウンロード中` into `タダ | 91.32% | ウンロ`.
3. `_is_download_progress()` in `server/gk/agent/produce.py` required an exact match in `_DOWNLOAD_LABELS` (`データダウンロード中`, `データダウロード中`, `セットアップ中`), and `_has_loading_text()` had no match for the fragmented text, so `_is_loading_or_transition_scene()` returned `False`.
4. All 4 frames fell through to `unknown screen`, hitting `Unknown screen limit reached (4/4) · unclassified scene (タダ | 91.32% | ウンロ)` in ~2.2 seconds.
5. Note on `/tmp/run28_meta_paused11_scene.json` / `.jpg` (`ts: 1798578657.77`, captured 18 seconds after step 167): by the time the paused screenshot was saved, the `91.32%` download had already completed and transitioned to the landscape `960x540` `TAP TO START` MV intro screen (`メタモルフォーゼ`).

## Key Changes

- [server/gk/agent/produce.py](../../server/gk/agent/produce.py):
  - Added `_is_decimal_download_pct()` (`^\d{1,3}\.\d{1,2}%$`, `0.0 <= val <= 100.0`) and `_is_fragmented_download_progress()` wired into `_is_loading_or_transition_scene()` alongside `_is_download_progress()`.
  - Reused `_BATTLE_ENTRY_TRANSITION_MARKERS`, `_LANDSCAPE_MV_NON_WATERMARK_CUES`, `_has_system_interrupt_text()`, `_is_android_status_bar_element()`, `classify_danger()`, and `_is_produce_hud_transition()` (DRY, pure Python, zero Rust changes, zero hardcoded pixel coordinates or idol/card names).
  - Strictly fail-closed: requires `v.dialog is None`, zero buttons/tiles/dialogs, zero danger/caution/system-interrupt cues, zero gameplay HUD/schedule/battle/action cues, exactly 1 standalone decimal percentage in `[0.0, 100.0]`, and minimal non-action text (`<= 4` items, `<= 24` total chars, `<= 16` chars/item).
- [server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py):
  - Added `test_wave70k_fragmented_download_progress_loading` covering positive fragmented/standalone decimal-percentage cases (`タダ | 91.32% | ウンロ`, `0.0%`–`100.00%`, loading emblem, Android status-bar coexistence), 20 fail-closed negative cases (buttons, tiles, dialogs, danger, system interrupts, HUD/schedule/battle/action cues, multi-percentage tables, out-of-range/non-decimal percentages, verbose text), a 5-frame `produce_play` end-to-end replay (`wait_kind="loading/transition"`, zero taps), and replay of `/tmp/run28_meta_paused11_scene.json` (confirming fail-closed `False` on the post-download `TAP TO START` landscape MV screen while `_is_landscape_mv_scene` remains `True`).

## Verification / CRN Results

- **Targeted pytest**:
  - `test_produce.py -k "wave70k or download or loading_emblem or now_loading_fragment"`: `5 passed`
  - `test_produce.py -k "loading or unknown or landscape or wave70k"`: `17 passed`
- **Checks**: `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` clean.

## Next Steps

- Integrate and resume Live Run #28 (`20261229-204707-初-legend-氷渡香名江_メタモルフォーゼ_`).
