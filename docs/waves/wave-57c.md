# Wave 57C: Fix W9 `カスタマイズ実行確認` Half-Pixel Zero-Cost Glyph & Tall `重複不可` Icon (`存在感+`, Run #16)

## Goal

Diagnose and fix `training_debit.verify()` returning `None` (`"fresh training receipt required"`) and `ProduceGuard.check_training()` blocking on the Live Run #16 W9 `特別指導` `カスタマイズ実行確認` modal (`存在感+` → `好調コスト値-`, `40P`, `150 → 110`).

## Commit SHA

Committed locally on branch `t3/fix-w9-sonzaikan-training-debit` (see `git log -1`).

## Root Cause

Read-only inspection of `/tmp/run16_agitato_w7_end.jpg`, `/tmp/run16_agitato_w7_scene.json`, and `20261226-170358-初-legend-葛城リーリヤ_Agitato_.jsonl` (steps 34–40) identified two independent bugs, both in Python (no Rust changes needed):

1. **`server/gk/agent/training.py::zero_cost_glyph()` — Half-pixel phase shift on 108px tile dropped template correlation below `0.90`:**
   - `存在感+` → `好調コスト値-` changes `好調消費1ターン` → `好調消費0ターン`. The modal omits the `好調消費0ターン` text line and displays a `0` cost glyph in the bottom-right corner of the card tile.
   - On the 540×960 Run #16 W9 frame (`108×108` px tile at `(42, 387)`), the 13×15 px `0` glyph sits at half-pixel offset `(82.5, 84.5)` inside the tile crop rather than integer `(83.0, 84.0)` (as on W17 `presence3`). Integer-grid `cv2.matchTemplate` (`TM_CCOEFF_NORMED`) scored `0.8377 < 0.90`, causing `zero_cost_glyph()` → `_measured_cost()` → `None`.
   - Without `_measured_cost()`, `verify()` required all 3 lines (`['好調消費0ターン', '集中+5', 'スキルカード使用数追加+1']`) as OCR text, failing `_preview_matches()` and returning `None` (`"fresh training receipt required"`).
2. **`server/gk/agent/training_debit.py::receipt_lines()` — Tall `icon` `"重複不可"` spanning effect rows not normalized to `text`:**
   - Perception emitted `重複不可` as `{"kind": "icon", "box": [0.2907, 0.424, 0.1389, 0.0854], "text": "重複不可", "badge": true}` spanning vertically from `集中+5` down to `重複不可` (raw `cy = 0.4667 <= last_y = 0.4693` of `スキルカード使用数追加+1`).
   - `receipt_lines()` converted `icon` fragments matching `effects` (via `trim_tall_icon_box`) and split `"重複不可レッスン中1回"`, but left single-tag `icon` `"重複不可"` / `"レッスン中1回"` unconverted, causing Rust `training_receipt::verified` (`ProduceGuard.check_training`) to block.

## Key Changes

- **[server/gk/agent/training.py](../../server/gk/agent/training.py) (`zero_cost_glyph`):** When `min(w, h) < 160`, upsample both the tile crop and `free-cost.png` template by `up = 2` (`cv2.INTER_CUBIC`) to match at half-pixel resolution without relaxing the `>= 0.90` correlation threshold or corner geometry bounds. Restores Run #16 W9 correlation to `0.9283` (`1×`), `0.9297` (`1.5×`), and `0.9384` (`2×`), while all 45+ negative tiles in the W17 archive remain `<= 0.4655`.
- **[server/gk/agent/training_debit.py](../../server/gk/agent/training_debit.py) (`receipt_lines`):** Convert `icon` fragments with normalized text in `("重複不可", "レッスン中1回")` to `kind="text"` with `box=training.trim_tall_icon_box(first, normal_rows, typ_h)` (and apply `trim_tall_icon_box` when splitting an `icon` `"重複不可レッスン中1回"`). Rust `training_receipt::verified` continues to strictly enforce card flag membership (`unique`/`once`) and `el.cy > last_y`.
- **[server/tests/agent/test_training_debit.py](../../server/tests/agent/test_training_debit.py):** Added self-contained `test_run16_w9_sonzaikan_zero_cost_and_tall_unique_icon` covering half-pixel shifted `zero_cost_glyph`, tall `icon` `"重複不可"` trimming, live-step (`continue_review` → `plan` → `ProduceGuard.check_training`), post-`restore()` resume (`_restore_training_menu` → `authorize_async` → `_scout_live_scene` → `ProduceGuard.check_training`), stale/same-frame/blank-glyph rejection, and fail-closed payment/option/effect/flag negative mutations.
- **Rust changes:** None.

## Verification

- **Read-only Run #16 W9 resume:** Verified `campaign_state.restore("20261226-170358-初-legend-葛城リーリヤ_Agitato_")` + `_restore_training_menu` + `authorize_async` + `_scout_live_scene` + `ProduceGuard.check_training` on `/tmp/run16_agitato_w7_scene.json` + `/tmp/run16_agitato_w7_end.jpg` → `decision == "allow"`, `実行する` (`confirm verified training at 40P 存在感+ 好調コスト値- 1,0`), zero game taps.
- **Targeted pytests:** `test_training_zero.py` + `test_training_debit.py` (`84 passed`), `test_training_guard.py` + `test_training.py` (`68 passed`; `152 passed` total across all 4 files).
- **Policy & hygiene:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Coordinator integrates branch `t3/fix-w9-sonzaikan-training-debit`, restarts `gk-gateway` if needed, and resumes Live Run #16 cleanly through the guarded controller.
