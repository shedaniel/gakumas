# Wave 58F — Fix `4.開始確認` Challenge P-Item Panel Icon-Glyph Recognition (`④合計 +90`, Run #17)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-004147-初-legend-葛城リーリヤ_Agitato_`) stopping safely on `4.開始確認` (`step4_confirm`, step 12) with `Challenge P-item panel not found on 開始確認`, ensuring leading/inline icon glyphs around `合計 +N` (e.g., `④合計 +90`, `P合計 +90`, `合計④）+90`) are recognized cleanly in `server/gk/agent/slot20.py` while keeping strict fail-closed rejection on unequipped (`+0`), `< 3` slots, missing icons, and wrong screens. Pure-Python only (zero Rust changes, zero hardcoded item/idol names or coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-challenge-panel-icon-glyphs`).

## 3. Root Cause & Key Changes

- **Root cause:**
  1. `TOTAL_RE` (`r"合[計叶計]?\D{0,3}[+＋]\s*(\d{1,3})"`) ran on post-NFKC `_n(e.text)`, which folds circled-digit icon glyphs (`④` → `'4'`), causing inline-glyph OCR readings like `合計④+90` / `合計④）+90` (seen repeatedly in Run #17's `guard_audit`) to fail `\D{0,3}` and return `None` in `step4_empty_challenge_slots()` (stopping `step4_confirm` with `Challenge P-item panel not found on 開始確認`).
  2. `challenge_anchor()` required `"上限"` (`_is_cap_panel`), so on `4.開始確認`—where the compact primary Challenge P-item badge reads `④合計 +90` without `"上限"`—`challenge_panel()` always returned `None` even when all 3 equipped `item` tiles were present.
- **`server/gk/agent/slot20.py`:**
  - Added `_CHALLENGE_ICON_GLYPHS_RE`, `_clean_challenge_total_text()`, and `_parse_challenge_total()` that strip circled-digit/arrow glyphs before NFKC and run `ocr_norm.strip_icon_glyphs(..., strip_p=True)` before matching `TOTAL_RE` (`r"合[計叶]?\D{0,3}[+＋]\s*(\d{1,3})(?![\d.%])"`), preserving strict rejection of real ASCII digits (`合計4+90`, `合計12+90`) and percentages (`合計 +45.0%`).
  - Extended `challenge_anchor()` and `challenge_panel()` to recognize the compact primary `合計 +N` (`N > 0`) badge in the `4.開始確認` panel band (`0.25 < cy < 0.6`, `0.2 <= x0`, `x1 <= 0.72`, rejecting non-setup/picker headers via `_has_conflicting_non_setup_header()`), requiring 0 `未設定` slots and 3 verified equipped slots (`_equipped_challenge_slots()` or `challenge_slots_from_frame(..., allow_empty=False)` bright-framed tiles only).
  - Updated `step4_empty_challenge_slots()` to use `_parse_challenge_total()` and fail closed (`3`) if `total <= 0` even when OCR misses `未設定` labels; updated `equip_challenge` total logging to use `_parse_challenge_total()`.
- **`server/tests/agent/test_slot20.py`:**
  - Added self-contained positive and fail-closed negative regression tests covering exact Run #17 `4.開始確認` (`④合計 +90` + 3 `item` tiles + `step4_confirm` → `プロデュース開始` with `ProduceGuard.check_tap == "allow"`), glyph variants (`P合計 +90`, `合計④）+90`, `合計④+90`, `↑合計 +60`), frame fallback (`allow_empty=False`), and fail-closed rejections (`+0`, `< 3` slots, `未設定`, real ASCII digits, percentages, non-primary/out-of-band buttons, and wrong screens).

## 4. Verification Results

- **Read-only Run #17 replay (`/tmp/run17_agitato_scene.json` + `/tmp/run17_agitato_end.jpg`):**
  - `slot20.challenge_panel(scene)` and `slot20.challenge_panel(scene, frame)` both return verified `ChallengePanel(total=90, slots=(0.706, 0.810, 0.913))` (and tile-stripped frame fallback matches within `0.001`).
  - `produce.scout_scene` on `step4_confirm` plans `プロデュース開始` (`start_produce`, `challenge_empty_slots=0`) with `ProduceGuard.check_tap == "allow"`.
- **Targeted pytests:**
  - `tests/agent/test_slot20*.py`: **71 passed** (all positive + fail-closed negative tests).
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: clean.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate into `main` and resume live Legend produce runs through `4.開始確認`.
