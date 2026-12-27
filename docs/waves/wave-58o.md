# Wave 58O — Fix `特別指導` Preview 3-Char Katakana OCR Drop (`メンタルスルド使用`, Run #18 W9)

## 1. Goal

Diagnose and fix Live Run #18 (`20261227-050632-初-legend-葛城リーリヤ_白線_`) stopping safely at W9 step 374 on the `特別指導` customization preview for `ファンシーチャーム+` → `開始時手札に入る` (`70P`, `delta_vs_base=+770.06`, `360P`) with `{"kind": "wait_training_grid", "reason": "training original level changed"}`. Pure-Python fix in `server/gk/agent/training.py` (zero Rust changes, zero hardcoded card/idol names or pixel coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-training-preview-replay-2`).

## 3. Root Cause & Key Changes

- **Root cause:** On `/tmp/run18_hakusen_live_scene.json` (and `/tmp/run18_hakusen_live_end.jpg`), PP-OCR read the top (current) `ファンシーチャーム+` preview's second effect line as `"以降、メンタルスルド使用"` + `"時、"` + `"😊"` + `"好印象+1"`, dropping 3 katakana characters (`キ`, `カ`, `ー`) from the grey-pill highlight `"メンタルスキルカード"`.
  - After joining the wrapped visual rows (`"以降、メンタルスルド使用時、好印象+1"`, length 19 vs expected `"以降、メンタルスキルカード使用時、好印象+1"`, length 22), all digits/signs (`+1`), kanji (`以降使用時好印象`), hiragana, and punctuation matched identically, and `ocr_norm.match_canonical(..., min_similarity=0.85)` matched (`19/22 = 0.864`).
  - However, `training._preview_matches()` delegated directly to `supply.effect_matches()`, which caps edit distance at `limit = 2` for all lines regardless of length (`3 > 2`), causing `training._verified_current()` to return `False` and `training._picker()` (line 1141) to emit `{"kind": "wait_training_grid", "reason": "training original level changed"}`.
- **`server/gk/agent/training.py`:**
  - Added fail-closed `_preview_effect_matches(observed, expected)` used inside `_preview_matches()` (leaving `supply.effect_matches()` untouched).
  - When `supply.effect_matches()` returns `False`, `_preview_effect_matches()` accepts a strict 3-character **katakana-only omission** (`[\u30a0-\u30ff]`) only when:
    - folded expected length is `>= 20` and `len(exp_folded) - len(obs_folded) == 3`;
    - exact digits/signs/`%` (`re.findall(r"[0-9+\-%]", ...)`) and uppercase ASCII (`re.findall(r"[A-Z]", ...)`) match before folding;
    - all non-katakana characters (kanji, hiragana, punctuation, digits, signs, ASCII) match identically after folding (`_KATAKANA_RE.sub("", obs_folded) == _KATAKANA_RE.sub("", exp_folded)`);
    - `obs_folded` is a strict subsequence of `exp_folded` (pure omissions only — zero substitutions or insertions);
    - `ocr_norm.match_canonical(obs, (exp,), min_similarity=0.85) == exp`.
- **`server/tests/agent/test_training.py`:**
  - Added `test_run18_w9_fancy_charm_katakana_drop_preview_and_resume` covering `_preview_effect_matches` positive/negative unit cases (including `supply.effect_matches` staying strict at `<= 2`), exact Run #18 W9 live-in-session & post-`campaign_state.restore()` replays (`実行する`, `ProduceGuard.check_tap == "allow"`), and 8 fail-closed negative preview mutations (wrong card title, wrong level/digits, wrong stat, wrong card type, 4-char drop, wrong debit).
  - Updated Wave 55F's over-budget drop boundary test from 3-drop (`Mメンタルスカド使用`) to 4-drop (`Mメンタルスド使用`) while keeping its `supply.effect_matches` 3-drop rejection assertion intact.

## 4. Verification Results

- **Masterdata collision audit (read-only):**
  - `953` unique effect lines across `rulelang.card_db()` + `customs.master_customs()` (`249` customizable cards): **`0` cross-line collisions** and **`0` intra-card variant collisions**.
- **Read-only Run #18 W9 replay** (`/tmp/run18_hakusen_live_scene.json` + `/tmp/run18_hakusen_live_end.jpg`, zero game taps):
  - **Before fix:** `{"kind": "wait_training_grid", "reason": "training original level changed"}`, `planned_tap=None`.
  - **After fix (live-in-session & post-`campaign_state.restore("20261227-050632-初-legend-葛城リーリヤ_白線_")`):** both plan `kind="tap_customize_confirm"`, `target="ファンシーチャーム+"`, `option="開始時手札に入る"`, `cost=70`, `delta_vs_base=770.06`, `planned_tap={"label": "実行する", "point": [0.68985, 0.8469], "reason": "review ファンシーチャーム+ 開始時手札に入る for 70P"}`, and pass `ProduceGuard.check_tap == "allow"`.
- **Tests & checks:**
  - `cd server && GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_training.py -q`: **43 passed**.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate branch `t3/fix-training-preview-replay-2` into `main`, restart `gk-gateway` (pure Python; no Rust rebuild needed), and resume Live Run #18 from W9 `特別指導`.
