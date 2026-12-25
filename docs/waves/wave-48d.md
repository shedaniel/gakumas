# Wave 48D: Strip Merged Single-Glyph Leading Stat-Icon OCR Artifacts in `training._preview_matches`

## 1. Goal

Fix the Run #13 W9 `特別指導` customize-preview stop where perception merged the blue `やる気` fist icon immediately left of `やる気+5` into a single text box (`"今やる気+5"`) on the `本番前夜+` `やる気+` Lv1 (`-40P`) preview card, causing `training._preview_matches` to fail `effect_matches("今やる気+5", "やる気+5")` and stop with `training preview does not match the requested effect and debit`.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-48d.md` (committed on branch `t3/strip-preview-icon-glyph`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - On Run #13 W9 (`/tmp/run13_ume_w2_scene.json`), the top preview card emitted the `やる気` icon as a separate `"?"` element (stripped by `training.is_stat_pictogram`), whereas the bottom preview card merged the icon into the text box as `"今やる気+5"`.
  - `training._preview_matches` only stripped leading `"←"` before calling `supply.effect_matches`, so the spurious leading glyph failed the kanji-strict check in `effect_matches`.
- **[server/gk/agent/training.py](../../server/gk/agent/training.py):**
  - Added shared bounded helper `strip_leading_stat_icon(text: str) -> str`, which strips at most one leading non-digit, non-sign, non-currency (`Pp`) character only when the folded remainder begins with a known inline-stat effect token (`やる気`, `好印象`, `元気`, `固定元気`, `好調`, `絶好調`, `集中`, `パラメータ`, `体力`, `消費体力`, `全力`, `累積全力値`, `強気`, `温存`, `熱意`, `低下状態無効`, `指針固定`) and the original text does not already start with a stat token or semantic compound modifier (`絶好調`, `非全力`, `非温存`).
  - Wired `_preview_matches` (`_line_matches`, used for both direct and wrapped lines) to fall back to `strip_leading_stat_icon(cleaned)` before `effect_matches`.
- **[server/gk/agent/training_debit.py](../../server/gk/agent/training_debit.py):**
  - Shared `training.strip_leading_stat_icon` inside `receipt_lines` so confirmation-modal effect lines carrying a single merged leading stat-icon glyph are canonicalized to their exact catalogued effect before Rust `guard_check_training` verification.
- **[server/tests/agent/test_training_guard.py](../../server/tests/agent/test_training_guard.py):**
  - Added `test_preview_matches_strips_single_merged_leading_stat_icon` covering the exact Run #13 W9 bottom-card preview (`"今やる気+5"` → `"やる気+5"`), `"←今やる気+5"`, other stat-icon tokens, `receipt_lines` canonicalization, and fail-closed rejections (`"今やる気+4"`, `"今好印象+5"`, `"今日やる気+5"`, `"1やる気+5"`, `"+やる気+5"`, `"-やる気+5"`, `"Pやる気+5"`, `"今やる気+5余"`, and `"絶好調3ターン"` vs `"好調3ターン"`).

## 4. Verification / CRN Results

- Read-only live-scene replay (`/tmp/run13_ume_w2_scene.json` + `/tmp/run13_ume_w2_end.jpg` with Run #13 state `20261225-132736-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene` and `GK_PY_SO=.../target/dev-release/libgk_py.so`):
  - `screen`: `consult`
  - `recommendation.best`: `{'kind': 'tap_customize_confirm', 'reason': 'review 本番前夜+ やる気+ for 40P', 'target': '本番前夜+', 'option': 'やる気+', 'step_label': 'やる気+ Lv1', 'cost': 40, ...}`
  - `planned_tap`: `{'label': '実行する', 'point': [0.6898500000000001, 0.8469], 'reason': 'review 本番前夜+ やる気+ for 40P'}`
  - `ProduceGuard.check_tap`: `{'decision': 'allow', 'label': '実行する', 'reason': 'review 本番前夜+ やる気+ for 40P', 'category': None, 'block_reason': None}`
- Targeted pytest (`/usr/bin/python3 -m pytest` with `GK_DATA=/media/gakumas/data`, `PYTHONPATH=<worktree>/server`, `GK_PY_SO=.../libgk_py.so`):
  - `server/tests/agent/test_training_guard.py`: `29 passed in 41.20s`
  - `test_training_guard.py` + `test_training.py` + `test_training_debit.py` + `test_training_menu.py` + `test_training_zero.py`: `184 passed` (only 6 unrelated failures due to `websockets` absent from system `/usr/bin/python3`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/strip-preview-icon-glyph` into the live checkout and resumes Run #13 through the guarded controller.
