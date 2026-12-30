# Wave 72J — Fix `カスタマイズ実行確認` icon-prefixed header OCR (`9 カスタマイズ実行確認`)

## 1. Goal

Diagnose and fix `GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation (matched='実行する')` on Speedrun Idol #1 (`花海咲季【Agitato】`) W9 `特別指導` (`カスタマイズ実行確認` modal for `えいえいおー+` `やる気分パラメータ追加` `70P`, `130 → 60`, run `20261230-130514-初-legend-花海咲季_Agitato_`, `/tmp/speedrun_paused7.{jpg,json}`).

## 2. Commit SHA

- Branch: `t3/wave-72j-training-confirm-ocr`
- Commit: `pending` (amended single commit on `t3/wave-72j-training-confirm-ocr`)

## 3. Root Cause & Key Changes

- **Root cause:** On the live W9 `カスタマイズ実行確認` modal, 1x PP-OCR merged the small left header icon into the header bar text as `"9 カスタマイズ実行確認"`. Because `training_debit.present()` and `_only(view, HEADER)` in `server/gk/agent/training_debit.py` required exact `norm(e.text) == "カスタマイズ実行確認"`, the controller failed to recognize the training confirmation modal and fell through to generic `setup_modal` (`confirm_dialog`, `tap='実行する'`), tripping `ProduceGuard`'s `blind_confirm` guard.
- **Changes (`server/gk/agent/training_debit.py`, pure Python, zero Rust changes, zero hardcoded names/coords):**
  - Added fail-closed `_is_header_el(el)` and `_header_el(view)` matching `カスタマイズ実行確認` with at most one leading non-Japanese, non-currency icon-glyph misread (`_HEADER_PREFIX_FORBIDDEN_RE = r"[\u3040-\u30ff\u4e00-\u9fff¥￥$+\-−*×Pp]"`) strictly on non-primary `button`/`text` elements (rejecting `primary` buttons, `dialog`, `tile`, multi-char/Japanese/currency/sign prefixes, and trailing text).
  - Updated `present(view)` to use `_is_header_el(e)` (keeping `present() == True` even on duplicate headers so it never falls through to `confirm_dialog` while `_header_el()` fails closed to `None`).
  - Updated `receipt_lines(view)`, `_incomplete_debit(view, state)`, and `enrich_view(...)` to locate the modal header via `_header_el(view)`, and normalized the verified unique header text to exact `HEADER` inside `receipt_lines(view)` so downstream `verify()`, `cancel_control()`, and Rust `guard_check_training` receive the exact canonical header.
- **Tests (`server/tests/agent/test_training.py`):**
  - Added `test_wave72j_training_confirm_icon_prefixed_header_unit` (positive icon-prefixed headers + 17 fail-closed negative cases + duplicate-header check).
  - Added `test_wave72j_saki_w9_confirm_modal_icon_prefixed_header_replay` (`tmp_path`-isolated Saki W9 replay for both `"9 カスタマイズ実行確認"` and clean `"カスタマイズ実行確認"` through `_restore_training_menu()`, `verify()`, and Rust `guard_check_training`, plus fail-closed negative tests and optional real-frame `/tmp/speedrun_paused7.{jpg,json}` replay).

## 4. Verification

- Stage 1 fix verified live on Speedrun Idol #1 (`花海咲季【Agitato】`) W9 `特別指導`.
- Targeted pytest (`server/tests/agent/test_training.py`, `server/tests/agent/test_training_menu.py`), `python3 tools/check_policy_tags.py`, and `git diff --check` all pass.

## 5. Next Steps

- Independent Critic review and merge/push to `origin/main` by the orchestrator.
