# Wave 72E: Fix lifted battle card preview title mismatch on decorative symbol `♡` → `+` OCR

## Goal
Fix live pause `CardReadMismatch: unverified card title for スイートトラップ♡+: 'スイートトラップ++'` during Speedrun Idol #1 W4 Da Lesson when PP-OCR misreads a decorative title symbol (`♡`, `♪`, `★`, etc.) as `+` or drops it, while keeping upgrade status (`+` vs non-`+`) and distinct canonical cards strictly fail-closed.

## Commit SHA
`pending` (recorded locally on branch `t3/wave-72e-card-preview-heart-ocr`)

## Root Cause
1. In `server/gk/agent/road.py`, `_norm_card_key(text)` called `ocr_norm.collapse_double_plus(resolve.card_key(text))`: for `'スイートトラップ++'`, `resolve.card_key()` missed the rule DB before `++` was collapsed, returning `'スイートトラップ++'`, and `collapse_double_plus()` then produced `'スイートトラップ+'` without resolving the rule-DB alias `'スイートトラップ+' -> 'スイートトラップ♡+'`.
2. `lift_verdict()` then fell through to `best_name('スイートトラップ+', catalogue)`, which matched the alias key `'スイートトラップ+'` (`score=1.0`), failed `name_key(got) == norm_meant` (`'スイートトラップ+' != 'スイートトラップ♡+'`), and returned `"unknown"`.
3. `selected_label()`, `recovered_lift_x()`, and `exact_lift` also compared `_norm_card_key()` directly, and cards with decorative symbols (`♡♥♪♫☆★❤❣💕💖`) that lack symbol-stripped aliases in `rules/cards.json` (e.g. `お茶会へようこそ♪+`, `あさり推し♡+`) had no general fail-closed matcher.

## Key Changes
- **`server/gk/agent/road.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names):
  - Fixed `_norm_card_key(text)` to re-resolve `resolve.card_key(ocr_norm.collapse_double_plus(resolve.card_key(text)))` so collapsed `++` aliases resolve to their canonical card key.
  - Added DRY, strictly fail-closed `_card_titles_match(observed, expected)` using `_DECORATIVE_TITLE_SYMBOLS_RE = re.compile(r"[♡♥♪♫☆★❤❣💕💖]")`:
    - Accepts exact `_norm_card_key` matches and matches differing only in dropped/misread decorative symbols when upgrade status (`+` vs non-`+`) matches exactly, `++`/`+++` is not left uncollapsed, the stripped base is non-empty, and `resolve.rules_canonical("card", obs_key)` does not resolve to a distinct canonical card.
  - Wired `_card_titles_match()` into `lift_verdict()`, `selected_label()`, and `exact_lift` (also preventing `lift_verdict()` from returning `"ok"` on uncollapsed `+++` or upgrade mismatches).
- **`server/gk/agent/exam_resume.py`**:
  - Reused `road._norm_card_key(e.text)` in `tooltip_titles()` (DRY).
- **`server/tests/agent/test_road.py`**:
  - Added `test_wave72e_lift_verdict_decorative_symbol_ocr_and_fail_closed` covering `スイートトラップ♡+`, general decorative symbols (`お茶会へようこそ♪+`, `あさり推し♡+`), strict `+` vs non-`+` negatives, `+++`, distinct canonical cards (`微熱ノスタルジー+` vs `微熱ノスタルジー♡+`), different base names, and punctuation-only inputs.
  - Added `test_wave72e_saved_lift_preview_replay_sweet_trap` replaying the saved W4 Da Lesson lift preview JSON & JPG (`花海咲季【Agitato】-produce-lesson-1798631250.lift-1798631260275316281.{json,jpg}`).

## Verification / CRN Results
- Direct saved preview replay (`花海咲季【Agitato】-produce-lesson-1798631250.lift-1798631260275316281.{json,jpg}`): `lift_verdict` = `"ok"`, `selected_label` = `(329, 734)`, `recovered_lift_x` = `329`; unupgraded `スイートトラップ♡` rejected (`"unknown"` / `None`).
- `pytest server/tests/agent/test_road.py -k "wave72e or lift_verdict or lift_preview or recovered_lift or double_plus"`: `7 passed` (`159 deselected`).
- `pytest server/tests/agent/test_lift_similarity.py server/tests/agent/test_live_loop.py server/tests/agent/test_card_read_recovery.py`: `33 passed, 1 skipped`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-72e-card-preview-heart-ocr` into main and resume Speedrun Idol #1 W4 Da Lesson through the guarded controller.
