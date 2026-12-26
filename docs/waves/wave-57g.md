# Wave 57G — Stylized Campaign Login Bonus Recovery (`day_reset.py`, Run #16)

## Goal
Diagnose and fix Live Run #16's safe stop (`stopped safely: return-to-title recovery (unrecognized daily transition)`) during `day_reset.recover()` on a stylized campaign login bonus screen (`TVCM放映記念 ログインボーナス`, `/tmp/run16_agitato_w10_scene.json` / `/tmp/run16_agitato_w10_end.jpg`) with zero hardcoded campaign names or pixel coordinates and strict fail-closed safety.

## Commit SHA
`pending` (see `docs/waves/README.md` / `git log`)

## Key Changes
- **Root cause (`server/gk/agent/day_reset.py`):**
  1. PP-OCR read the stylized blue `ログインボーナス` banner as `"ロブインポケス"` (`kind="text"`, `score=0.714`), missing the exact `norm(e.text) == "ログインボーナス"` check in `step()` and `_login_bonus_overlay_anchor()`.
  2. The dark date-range pill (`開催期間:2027/02/0110:59まで`, `fill=[101, 109, 114]`) was emitted as `kind="button", state="dim"`, tripping `_login_bonus_overlay_anchor()`'s blanket `v.all("button")` rejection even though no interactive action buttons were present.
- **General, zero-hardcoding recognizer (`server/gk/agent/day_reset.py`, pure Python — no Rust changes):**
  - Added `_fold_login_bonus_kana()` and `_is_fuzzy_login_bonus_header()` (strips prolonged-sound dashes, folds katakana dakuten/handakuten via NFD, requires pure katakana length `6..9` and `edit_distance <= 2` from `"ロクインホナス"`; verified `0` false positives across all `11,474` masterdata strings in `/media/gakumas/data/master/*.json`).
  - Added fail-closed `_campaign_login_bonus_anchor(v, guard=None)` wired into `day_reset.step(v)` as `("login", header_el)`:
    - Rejects any `v.dialog`, any non-`dim` button or any `button` that is not a valid `開催期間:...まで` date-range pill, any `guard.classify(v).dangerous` scene, and any spend/jewel/gacha/shop/announcement/modal/navigation token (`_CAMPAIGN_LOGIN_BLOCKED` + exact `OK`/`はい`/`いいえ`/`閉じる`).
    - Requires exactly one `開催期間:YYYY/MM/DD...まで` banner (`text`/`icon` or `dim` `button`), exactly one fuzzy `ログインボーナス` header (`text`/`icon`) positioned strictly above and horizontally overlapping the `開催期間` banner, and at least one numeric reward quantity (`text`/`icon`) strictly below the `開催期間` banner.
    - Taps the detected fuzzy header anchor element (no hardcoded coordinates or campaign names).
  - Updated `day_reset.recover()` `same_text` verification for `label == "login"` so frame-to-frame stylized-font OCR jitter (e.g. `ロブインポケス` → `ロクインポケス`) verifies cleanly when both readings satisfy `_is_fuzzy_login_bonus_header()`.
- **Regression tests (`server/tests/agent/test_day_reset.py`):**
  - Added `test_stylized_campaign_login_bonus_wave57g_positive_and_fail_closed` covering the exact Run #16 scene structure, arbitrary/absent campaign ribbons, OCR jitter in `day_reset.recover()`, direct parked resume via `can_resume_entry`, and fail-closed rejections for gacha/shop/news/spend/announcement/modal/dialog/button screens that also carry `開催期間:...まで`.

## Verification / CRN Results
- **Read-only Run #16 replay (`/tmp/run16_agitato_w10_scene.json`):** `guard.classify(v).dangerous == False`, `day_reset.step(v)` returns `("login", El(kind="text", text="ロブインポケス", centre=(0.4945, 0.11245)))`, `ProduceGuard.check_tap(...)` returns `decision == "allow"`, and `produce._scout_live_scene` plans `dismiss_login_bonus` on `"ロブインポケス"`.
- **Masterdata false-positive scan:** `0 / 11,474` strings in `/media/gakumas/data/master/*.json` match `_is_fuzzy_login_bonus_header`.
- **Unit tests:** `PYTHONPATH=. GK_PY_SO=... GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_day_reset.py -q` → `16 passed, 4 skipped`.
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.
- **Rust modified:** No.

## Next Steps
- Resume Live Run #16 through the guarded automated controller (no manual taps).
