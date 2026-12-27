# Wave 60L: Fix `popup_reward` (`drink_popup`) `planned_tap: null` on `センブリソーダ` Reveal (Run #20 W1)

## Goal

Fix the Run #20 (`20261227-221550-初-legend-葛城リーリヤ_Agitato_`) W1 step 44 stop (`stopped safely: screen=popup_reward had no planned tap 4 times`, `recommendation: {"action": "dismiss_popup", "cues": ["drink_popup"]}`, `planned_tap: null`) on the PLv 61 `センブリソーダ` P-drink acquisition reveal popup (`/tmp/run20_agitato_end.jpg`, `/tmp/run20_agitato_scene.json`).

## Commit SHA

`pending` (recorded in git history)

## Root Cause

- The `センブリソーダ` acquisition popup is a tap-anywhere reveal banner (no `閉じる`/`OK`/`×` button) already classified by Rust `gk-produce-ui` as `popup_reward` (`cues=("drink_popup",)`).
- `produce.scout_scene()` routed it to `_standalone_drink_reveal(v)` → `_drink_effects_match()` → `supply.drink_effects()` → `supply.effect_matches()`.
- The 4th effect line of `センブリソーダ` (`以降の5ターンの間、ターン開始後、スキルカードを引く`, 26 folded chars) wrapped across two OCR lines (`以降の5タンの間、タン開始後、スルカド` + `を引く`) with 4 katakana-only drops (`ー`, `ー`, `キ`, `ー`, all in `[\u30a0-\u30ff]`). Every digit (`5`), kanji, hiragana, and punctuation character matched identically (`ratio=0.9167`, pure subsequence), but `supply.effect_matches()` caps general edit distance at `limit = 2`, returning `False` and causing `_standalone_drink_reveal(v)` to return `None` (`planned_tap: null`).

## Key Changes

- **`server/gk/agent/supply.py`**:
  - Extracted shared `effect_matches_katakana_drops(observed, expected, *, min_expected_len=20, max_drops=3, min_similarity=0.85)` (calling `effect_matches()` first, then allowing bounded pure katakana-only subsequence omissions on long lines while strictly preserving exact digits, signs, `%`, uppercase ASCII, kanji, hiragana, and punctuation; `0/43` cross-line collisions across all `rulelang.drink_db()` `source_text` entries).
  - Wired `supply.drink_effects()` to use `effect_matches_katakana_drops(..., min_expected_len=20, max_drops=4, min_similarity=0.85)`, keeping `supply.effect_matches()` untouched at edit distance `<= 2`.
- **`server/gk/agent/training.py`**:
  - Refactored `_preview_effect_matches()` to delegate directly to `supply.effect_matches_katakana_drops(..., min_expected_len=20, max_drops=3, min_similarity=0.85)`, removing the duplicate `_KATAKANA_RE` and subsequence-matching implementation (DRY).
- **`server/tests/agent/test_reward_transitions.py`**:
  - Added `test_w1_senburi_soda_pdrink_reveal_run20_step44` covering the exact Run #20 W1 scene replay (`popup_reward`, `dismiss_popup`, `planned_tap` on `センブリソーダ`, `ProduceGuard.check_tap == "allow"`) plus fail-closed negatives (5+ drops, substitutions, digit/kanji/hiragana/punctuation/ASCII mutations, short lines, picker/overflow prompts, danger dialogs).

## Verification

- **Saved Scene Replay (`/tmp/run20_agitato_scene.json`)**: `screen='popup_reward'`, `parsed={'drink': 'センブリソーダ'}`, `recommendation={'action': 'dismiss_popup', 'drink': 'センブリソーダ'}`, `planned_tap={'label': 'センブリソーダ', 'point': [0.50005, 0.6818], 'reason': 'dismiss P-drink acquisition reveal (センブリソーダ)'}`, `st.drinks == ['センブリソーダ']`, `ProduceGuard.check_tap == 'allow'`.
- **Cross-drink collision check**: `43` unique drink `source_text` lines, `0` cross-line collisions.
- **Tests**: targeted `pytest` (`test_reward_transitions.py`, `test_supply.py`, `test_drink_recovery.py`, `test_training.py`), `python3 tools/check_policy_tags.py`, `git diff --check`.

## Next Steps

- Restart `gk-actions.service` (pure Python change; no Rust rebuild, no `gk-perception` restart needed).
- Resume Run #20 with `resume_campaign` using run ID `20261227-221550-初-legend-葛城リーリヤ_Agitato_`.
