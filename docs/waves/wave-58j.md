# Wave 58J — Fix `特別指導` `Pポイント不足` Badge OCR Drops on Zero-Budget Grid (Run #17 W9)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-023105-初-legend-葛城リーリヤ_Agitato_`) W9 step 35 stopping on the `特別指導` card-selection grid (`p_points=0`, all 5 customizable cards displaying `Pポイント不足` OCR'd as `Pポント不足` / `Pポイント不足` / `Pポイト不足`) with `{"kind": "wait_training_grid", "reason": "training balance conflicts with affordable cards on grid"}` instead of exiting cleanly via `×終了`, while preserving the strict fail-closed guard when any unbadged customizable card is present while `budget < min_cost`.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-training-badge-ocr`)

## 3. Root Cause & Key Changes

### Root Cause
- **`training.has_insufficient_pp_badge()` required an exact substring match (`"Pポイント不足" in norm(e.text)`):**
  - On Run #17 W9 step 35 (`/tmp/run17_agitato_w8_scene.json` + `/tmp/run17_agitato_w8_end.jpg`), all 5 non-dim customizable card tiles carried red `Pポイント不足` badges inside their tile bounds:
    - `シュプレヒコール+` → `"Pポント不足"` (dropped `イ`)
    - `存在感+` → `"Pポイント不足"` (exact)
    - `なりきりデビル+` → `"Pポイント不足"` (exact)
    - `スリリング+` → `"Pポイト不足"` (dropped `ン`)
    - `成功への道筋+` → `"Pポイト不足"` (dropped `ン`)
  - Spatial association (`x - 0.05*w <= cx <= x + 1.05*w`, `y - 0.15*h <= cy <= y + h`) matched all 5 badges, but exact substring matching missed the 3 tiles with single-char katakana drops (`Pポント不足`, `Pポイト不足`).
  - `produce.py` saw `budget (0) < min_cost (40)` with `not training.has_insufficient_pp_badge(v, card.el)` on those 3 tiles and failed closed with `wait_training_grid: "training balance conflicts with affordable cards on grid"`.

### Key Changes (Pure Python — Zero Rust Changes, Zero Hardcoded Names/Coords)
- **`server/gk/agent/training.py`:**
  - Added bounded regex `_INSUFFICIENT_PP_BADGE_RE = re.compile(r"(?:[Pp]?ホ(?:イ?ン?ト|イ?ント?|イン?ト?)|[Pp]?イント)不足")` applied to `ocr_norm.fold_jp_ocr(norm(e.text))` inside `has_insufficient_pp_badge(v, tile)`.
  - Recognizes minor dropped-char and dakuten OCR variants of `Pポイント不足` (`Pポント不足`, `Pポイト不足`, `Pポイン不足`, `Pイント不足`, `ポイント不足`, `ポント不足`, `ポイト不足`, cost-prefixed `5Pポイント不足`/`6Pポント不足`, `Pホイント不足`/`Pボイント不足`) while rejecting bare `"不足"`, `"P不足"`, `"Pポ不足"`, `"体力不足"`, `"スタミナ不足"`, `"元気不足"`, `"コスト不足"`, `"カスタマイズ中"`, and badges on neighbouring tiles (`0` hits across `/media/gakumas/data/master/*.json`).
  - Keeps spatial bounds and the fail-closed `budget < min_cost` guard in `produce.py` completely intact.
- **Tests (`server/tests/agent/test_training.py`):**
  - Added `test_has_insufficient_pp_badge_tolerates_ocr_drops_and_rejects_unrelated` (positive OCR-drop/dakuten/cost-prefixed variants, negative unrelated `不足` strings, and neighbouring-tile isolation).
  - Added `test_training_grid_zero_budget_ocr_dropped_badges_exits_and_missing_badge_fails_closed` (positive live-in-session & post-restore replay exiting via `×終了` + `ProduceGuard == "allow"`, plus fail-closed negatives when any tile's badge is removed or replaced with unrelated `不足` text).

## 4. Verification Results

- **Read-only Run #17 W9 replay (`/tmp/run17_agitato_w8_scene.json` + `/tmp/run17_agitato_w8_end.jpg`):**
  - All 5 non-dim customizable tiles (`シュプレヒコール+`, `存在感+`, `なりきりデビル+`, `スリリング+`, `成功への道筋+`) return `has_insufficient_pp_badge == True`; 3 dimmed tiles return `False`.
  - End-to-end `_reread_week_p_points` (real `Reader()`) recovered `p_points = 0`, and `scout_scene` (both live-in-session and post-`campaign_state.restore("20261227-023105-初-legend-葛城リーリヤ_Agitato_")`) planned `{"kind": "exit", "reason": "all verified training prices exceed balance", "scored": False}` on `×終了` with `ProduceGuard.check_tap == "allow"`.
  - Removing `"Pポント不足"` from the replayed scene still failed closed with `planned_tap=None` and `{"kind": "wait_training_grid", "reason": "training balance conflicts with affordable cards on grid"}`.
- **Unit tests & checks:**
  - `cd server && GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_training.py -q` — `41 passed`.
  - `tests/agent/test_produce.py -k "truncat or 5P"` — `3 passed`.
  - `python3 tools/check_policy_tags.py` — passed (`81 policy IDs match the decision policy`).
  - `git diff --check` — clean.

## 5. Next Steps

- Integrate `t3/fix-training-badge-ocr`, restart `gk-actions`, and resume Run #17 W9 via guarded `resume_campaign="20261227-023105-初-legend-葛城リーリヤ_Agitato_"`.
