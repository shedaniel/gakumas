# Wave 44D: Fix `slot20` Header Page 1/2 Read Timeout & Predicate on `step3_memory`

## 1. Goal

Diagnose and fix the Run #13 Ume (`step3_memory`) setup stop:
`slot 20 setup: waited 6 s for header page 1, saw 「ボーカルダンス105-10192-5A33.3%A31.9%」`
while the game had already flipped back to header page `1/2` (`獲得可能スキルカード`, `開始時に獲得`, `手拍子+`, `1/2`), and verify `produce-play` parked-picker recovery on the live parked `所持メモリ` screen.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-44d.md` (committed on branch `t3/fix-slot20-header-page-detection`).

## 3. Root Cause & Key Changes

- **Root Cause (verified from Run #13 `events.jsonl` seq `1487–1495` + live `/api/scene`):**
  - `Writer._identify_memory` was the only caller in `slot20.py` hardcoding `timeout=6.0` (half of `Writer.read`'s standard `12.0 s` budget) when flipping `1/2 → 2/2 → 1/2`.
  - When `‹` was tapped (`seq=1488`, `ts=1798198061.231`), an in-flight pre-tap perception read (`observed_at=1798198061.156`) finished at `1798198062.327` (`stale < ready_at`), and the subsequent post-tap 46-element memory-picker OCR/tile read did not complete within the remaining `~5.3 s` (Run #13 `events.jsonl` recorded dense memory-picker perception latencies up to `5.86 s`, `4.68 s`, `3.81 s`).
  - `Run._scene` therefore timed out at `6.0 s` while still holding the stale pre-tap `View`, whose `View.name` (`「ボーカルダンス105-10192-5A33.3%A31.9%」`) is the concatenated top stat bar, even though the game had already settled on header page `1/2`.
- **[server/gk/agent/slot20.py](../../server/gk/agent/slot20.py):**
  - Added `HEADER_PAGE_TIMEOUT_S = 12.0` and used it for both `"header page 2"` and `"header page 1"` reads in `Writer._identify_memory`, matching the standard `12.0 s` budget used across `slot20.py`.
  - Added pure anchor-based predicates `is_header_page_1(scene)` (accepts `memory_header(scene)` or `page_indicator(scene)` starting with `"1"`, resilient to transient OCR drops on `獲得可能スキルカード`) and `is_header_page_2(scene)`.
- **[server/tests/agent/test_slot20.py](../../server/tests/agent/test_slot20.py):**
  - Added `test_run13_ume_memory_picker_header_page_predicates_timeout_and_parked_recovery` replaying the exact live parked Run #13 Ume `所持メモリ` scene (`GET /api/scene`) and page-2 scene (`seq=1487`), verifying `memory_header`, `is_header_page_1`/`is_header_page_2` (including dropped-heading fallback), `HEADER_PAGE_TIMEOUT_S >= 12.0` in `_identify_memory`, and clean parked-picker recovery via `_scout_live_scene` (`cancel_setup_picker` → `×キャンセル`).

## 4. Verification / CRN Results

- **Live parked scene replay (`GET /api/scene`, read-only):**
  - `memory_header(raw)` → `{'card': '手拍子+', 'upgraded': True, 'phase': 'ProduceStart', 'plan': 'ロジック'}`
  - `page_indicator(raw)` → `1/2`, `is_header_page_1(raw)` → `True`, `list_band(raw)` → `(0.4302, 0.6854)`
  - `produce._scout_live_scene` → `setup_wizard` / `memory_picker` / `cancel_setup_picker` → `×キャンセル` at `[0.3046, 0.90625]`, `ProduceGuard().check_tap` passes cleanly.
- **Unit tests:** `pytest server/tests/agent/test_slot20.py` → `58 passed`.
- **Policy & hygiene checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Orchestrator integrates `t3/fix-slot20-header-page-detection` and resumes Run #13 through the guarded controller (which will cancel the parked `所持メモリ` picker and complete `step3_memory` setup).
