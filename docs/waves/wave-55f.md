# Wave 55F: Fix `training._verified_current` Card-Type Icon Prefix on Dropped OCR (`Mメンタルスルカド使用`, Run #15 W17)

## Goal

Diagnose and fix Live Run #15 (`20261226-141354-初-legend-花海佑芽_The_Rolling_Riceball_`) W17 `特別指導` pausing on steps 6–9 with `{"kind": "wait_training_grid", "reason": "training original level changed"}` after step 5 selected `やる気+` (`40P`) on `ワクワクが止まらない+` (already customized with `開始時手札に入る`, `710 → 640P`), and verify zero false-positive strips across masterdata plus clean read-only resume verification.

## Commit SHA

`pending` (branch `t3/fix-training-cardtype-icon-prefix`)

## Root Cause

On `/tmp/run15_ume_w18_scene.json`, PP-OCR read the top (current) card's third effect line as `"以降、Mメンタルスルカド使用"` + `"時、"` + `"'やる気+1"` (dropping `キ` and `ー` from `メンタルスキルカード使用` → `メンタルスルカド使用`).

- `training._STAT_ICON_EFFECT_PREFIXES` required the full 10-character prefix `"メンタルスキルカード"` (and `"アクティブスキルカード"`, `"トラブルカード"`), so `strip_leading_stat_icon` / `strip_inline_stat_icons` failed to strip the inline `(M)` card-type badge letter `'M'` from `"Mメンタルスルカド使用"`.
- Leaving `'M'` attached caused `supply.effect_matches()`'s strict uppercase-ASCII check (`re.findall(r"[A-Z]", obs) != re.findall(r"[A-Z]", exp)`) to reject the top card's current effect line, so `training._verified_current()` returned `False` and `_picker()` emitted `"training original level changed"`.
- Once `'M'` is stripped (`"以降、メンタルスルカド使用"` + `"時、"` + `"やる気+1"`), the folded string `"以降、メンタルスルカト使用時、やる気+1"` has exact edit distance **2** (`<= limit=2` for `max_len=22`) against `"以降、メンタルスキルカート使用時、やる気+1"`, matching `supply.effect_matches()` cleanly (`True`).

## Key Changes

- **`server/gk/agent/training.py`:**
  - Shortened the three card-type icon prefixes in `_STAT_ICON_EFFECT_PREFIXES` from `"メンタルスキルカード"`, `"アクティブスキルカード"`, `"トラブルカード"` to `"メンタル"`, `"アクティブ"`, `"トラブル"` (keeping `"非メンタル"`, `"非アクティブ"`, `"非トラブル"` in `_PROTECTED_STAT_PREFIXES` and preserving all digit, sign, currency `P`, uppercase-ASCII, and kanji fail-closed checks).
  - Added `"非強気"` to `_PROTECTED_STAT_PREFIXES` after the full masterdata audit caught a pre-existing false-positive strip on `"以降の5ターンの間、ターン開始時、非強気状態の場合、強気に変更"`.
- **`server/tests/agent/test_training.py`:**
  - Added `test_run15_w17_wakuwaku_second_custom_short_cardtype_icon_prefix_and_resume` covering `strip_leading_stat_icon` / `strip_inline_stat_icons`, `supply.effect_matches`, exact Run #15 W17 live-step and post-`restore()` resume (`実行する`, `ProduceGuard.check_tap` `allow`), and 7 fail-closed negative top-card mutations (`MM`, `P`, `2`, wrong card type `Aアクティブ`, protected `非メンタル`, edit-distance-3 `メンタルスカド`, wrong digit `'やる気+2`).
- **`crates/`:** No Rust changes required (pure Python change).

## Verification

- **Masterdata false-positive audit (read-only):**
  - `rulelang.card_db()` + `customs.master_customs()` (`772` unique effect lines): **`0` false-positive strips**.
  - All 6 JSON files in `/media/gakumas/data/master/` (`cards.json`, `customs.json`, `drinks.json`, `items.json`, `memories.json`, `supports.json`; `3,406` unique JP strings, `989` in `cards.json` + `customs.json`): **`0` false-positive strips**.
- **Read-only Run #15 W17 resume verification** (`campaign_state.restore("20261226-141354-初-legend-花海佑芽_The_Rolling_Riceball_")` + `produce._scout_live_scene` on `/tmp/run15_ume_w18_scene.json` + `/tmp/run15_ume_w18_end.jpg`, zero game taps):
  - Before fix: `{"kind": "wait_training_grid", "reason": "training original level changed"}`, `planned_tap=None`.
  - After fix: `kind="tap_customize_confirm"`, `target="ワクワクが止まらない+"`, `option="やる気+"`, `step_label="やる気+ Lv1"`, `cost=40`, `planned_tap={"label": "実行する", "point": [0.68985, 0.8469], "reason": "review ワクワクが止まらない+ やる気+ for 40P"}`, `ProduceGuard.check_tap` → `decision == "allow"`.
- Targeted pytests (`test_training.py`, `test_training_debit.py`, `test_training_guard.py`): **`140 passed`** (`138 passed` + `2 passed` with `websockets`/`python-xlib`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate branch `t3/fix-training-cardtype-icon-prefix`, restart `gk-gateway` (pure Python; no Rust rebuild required), and resume Live Run #15 from W17 `特別指導`.
