# Wave 49C: Handle Wrapped/Dropped Trailing `+`/`-` Sign on Long `カスタマイズメニュー` Option Labels

## 1. Goal

Unblock Run #13 W9 `特別指導` (`20261225-143837-初-legend-花海佑芽_The_Rolling_Riceball_`), where selecting `元気な挨拶+` parked on `wait("training menu effect or price differs from master")` because two of its three long `カスタマイズメニュー` option labels wrapped their trailing `+`/`-` onto a second line by itself:
- Master `元気分パラメータ+` (`40`) → button OCR `"元気分パラメータ P 40"` (with `+` split into a separate `text` element inside the button box).
- Master `体力消費コスト値-` (`20`) → button OCR `"体力消費コスト値 20"` (tiny wrapped `-` dropped completely by OCR).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-49c.md` (committed on branch `t3/training-sign-ocr-fallback`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - `server/gk/agent/training.py` (`_option_label_matches`) only accepted exact normalized matches or unique `ocr_norm.fold_jp_ocr` matches of the full option label. When a long label wrapped or dropped its trailing `+`/`-` sign, `cleaned[:-len(cost_str)]` (`"元気分パラメータ"`, `"体力消費コスト値"`) failed to match `"元気分パラメータ+"` / `"体力消費コスト値-"`.
- **[server/gk/agent/training.py](../../server/gk/agent/training.py):**
  - Added `_strip_trailing_sign(text)` and extended `_option_label_matches(observed, target, all_labels)` so that after exact and full-label `fold_jp_ocr` checks fail, if `target` ends with a single trailing `+`/`-`/`−` sign, `observed` may match the sign-stripped stem (`stem` exact or `fold_jp_ocr` match) **strictly when**:
    - `len(stem) >= 4` (verified against `/media/gakumas/data/master/customs.json`: all 9 short-stem `<4` labels such as `集中+`/`好調+`/`やる気+` are unaffected; all 16 long/medium signed labels have `len(stem) >= 4` and 0 same-card stem collisions),
    - `tgt_norm in unique_labels` and **no other option label** in `all_labels` shares the same folded sign-stripped stem (100% fail-closed if `all_labels` has both `foo+` and `foo-` or `foo` and `foo+`), and
    - callers continue to strictly verify the price suffix (`cost`).
  - Handles both split `+` and dropped `-` cleanly in one shared helper covering both `plan_menu` (grid) and `_picker` (option picker).
- **[server/tests/agent/test_training_guard.py](../../server/tests/agent/test_training_guard.py):**
  - Added `test_option_label_matches_wrapped_trailing_sign_and_fails_closed`:
    - Unit checks for dropped trailing `+`/`-` (including combined JP OCR fold), ambiguous stem fail-closed (`+`/`-` and unsigned/`+` collisions), wrong sign, short stems (`<4`), wrong stem, and missing `all_labels`.
    - Positive full `scout_scene` regression reproducing `/tmp/run13_ume_w9b_scene.json` (`元気な挨拶+` → `tap_customize`, `カスタマイズ`, `ProduceGuard.check_tap` `allow`).
    - Negative fail-closed `scout_scene` checks for wrong cost (`20 → 40`, `40 → 70`) and wrong stem (`好印象分パラメータ P 40`).

## 4. Verification / CRN Results

- Read-only live-scene replay (`/tmp/run13_ume_w9b_scene.json` + `/tmp/run13_ume_w9b_end.jpg` with Run #13 state `20261225-143837-初-legend-花海佑芽_The_Rolling_Riceball_.json`, `GK_TERMINAL_EFFORT=balanced`, via `produce._restore_training_menu` + `produce._scout_live_scene`):
  - Restored: `week=9`, `p_points=490`, `元気な挨拶+`, `slot=[8, 6]`, `tokubetsu_customize_count=1`.
  - `recommendation.best`: `{"kind": "tap_customize", "target": "元気な挨拶+", "slot": [8, 6], "option": "元気分パラメータ+", "step_label": "元気分パラメータ+ Lv1", "cost": 40, "delta_vs_base": 1454.25}`.
  - `planned_tap`: `{"label": "カスタマイズ", "point": [0.5009, 0.84785], "reason": "open verified training options for 元気な挨拶+"}`.
  - `ProduceGuard.check_tap`: `allow`.
- Targeted pytest (`/usr/bin/python3 -m pytest` with `GK_DATA=/media/gakumas/data`, `PYTHONPATH=<worktree>/server`, `GK_PY_SO=.../libgk_py.so`):
  - `server/tests/agent/test_training_guard.py`: `31 passed`
  - `server/tests/agent/test_training_menu.py`: `42 passed` (4 unrelated failures due to `websockets` absent from system `/usr/bin/python3`).
- `python3 tools/check_policy_tags.py`: clean.
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/training-sign-ocr-fallback` into the live checkout and resumes Run #13 through the guarded controller.
