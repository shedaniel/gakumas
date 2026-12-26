# Wave 57F — Fix W10 Post-Midterm P-Drink Reveal Classification & Attached Effect OCR (`初星ホエイプロテイン`, Run #16)

## Goal

Diagnose and fix Live Run #16 (`20261226-190643-初-legend-葛城リーリヤ_Agitato_`) W10 post-midterm pause at step 60 (`screen=event_choice had no planned tap 4 times`) when a P-drink acquisition reveal popup (`初星ホエイプロテイン`) triggered by a passive P-item overlaid post-midterm dialogue (`……はい。これからも、よろしくお願いします……！`).

## Commit SHA

`pending` (Rust `crates/gk-produce-ui` modified — orchestrator must rebuild `libgk_py.so` on the live checkout)

## Root Cause

Two interacting issues caused the P-drink reveal popup to be misclassified as `event_choice` and fail standalone drink-reveal recovery:

1. **Step 56 (`popup_reward`, `wait_reward_transition`) was normal:** When passive P-item trigger toasts appeared after confirming Legend card `完全無欠`, `produce.py` intentionally waited (`reason: "passive P-item trigger toast"`, `planned_tap: null`) for the toast animation to transition into the P-drink reveal.
2. **Steps 57–60 — Rust `classify.rs` (`choices_are_only_banner`):** On `/tmp/run16_agitato_w9c_scene.json`, the UI detector emitted both the wide primary drink banner (`初星ホエイプロテイン`, `state="primary"`) and the white effect description strip directly attached underneath it (`スカド使用数追加+1`, `state="secondary"`) as `button`s, so `parse_event_choices` returned 2 choices. `classify_produce_screen`'s `drink_popup` check only allowed `event_choices.len() <= 1`, so `extract_drink_popup_match` matched `初星ホエイプロテイン` but `choices_are_only_banner` failed and classification fell through to `ScreenKind::EventChoice`.
3. **Steps 57–60 — Python `_standalone_drink_reveal` (`produce.py`):** Even though `scout_scene` runs `_standalone_drink_reveal(v)` on `event_choice` and `popup_reward` (`drink_popup`), PP-OCR dropped 3 katakana chars (`キ`/`ル`/`ー`) from `スキルカード使用数追加+1` → `スカド使用数追加+1`. `supply.effect_matches` intentionally caps edit distance at `<= 2` (guarded by `test_training.py`), so `supply.drink_effects` returned `False` despite 100% digit/sign/ASCII/kanji match and `match_canonical >= 0.80`.

## Key Changes

- **`crates/gk-produce-ui/src/screen/classify.rs`:**
  - Extended `choices_are_only_banner` in the `drink_popup` branch to allow `event_choices.len() <= 2` when the second choice is a single non-primary (`state != "primary"`), effect-like (`looks_like_effect_desc`) strip geometrically attached flush below the wide primary drink banner (`banner_bottom - 0.015 ..= banner_bottom + 0.025`, aligned x/width, `w >= 0.35`).
  - Added explicit overflow/picker exclusions (`選んでください`, `保持しておく`, `残す`, `Pドリンク所持上限`) to the `drink_popup` guard.
- **`server/gk/agent/produce.py`:**
  - Added `_attached_drink_effect_matches(observed, expected)` and used it as a strictly fail-closed fallback inside `_standalone_drink_reveal` (without weakening `supply.effect_matches`) only when `title` is an exact wide `primary` drink banner (`fold_jp_ocr` exact match against dynamic `rulelang.drink_db()`) and a non-primary strip flush below it is an ordered subsequence of the drink's `source_text` with exact digits/signs/uppercase-ASCII/kanji, `<= 4` dropped chars, and `ocr_norm.match_canonical(..., min_similarity=0.80) == exp`.
  - Added explicit overflow/picker exclusions (`選んでください`, `保持しておく`, `残す`, `Pドリンク所持上限`) to `_standalone_drink_reveal`.
- **Regression tests:**
  - `crates/gk-produce-ui/tests/screen_tests.rs`: `test_w10_post_midterm_pdrink_reveal_with_attached_effect_button_and_negatives` (positive + fail-closed negatives for `早送り` event choices, non-effect second choice, overflow/picker prompts, and danger dialog).
  - `server/tests/agent/test_reward_transitions.py`: `test_w10_post_midterm_pdrink_reveal_attached_effect_strip_run16_step60` (positive classification, `scout_scene`, `st.drinks` recording, `ProduceGuard.check_tap` `allow`, self-contained `resume_campaign` replay, plus fail-closed negatives).

## Verification / CRN Results

- **Read-only Run #16 W10 replay** (`/tmp/run16_agitato_w9c_scene.json` + `/tmp/run16_agitato_w9c_end.jpg`):
  - `inspect_produce_screen`: `popup_reward`, `cues=('drink_popup',)`
  - Both live-in-session (`week=10, drinks=[]`) and post-`campaign_state.restore("20261226-190643-初-legend-葛城リーリヤ_Agitato_")`: `screen='popup_reward'`, `parsed={'drink': '初星ホエイプロテイン'}`, `recommendation={'action': 'dismiss_popup', 'drink': '初星ホエイプロテイン'}`, `planned_tap={'label': '初星ホエイプロテイン', 'point': [0.50005, 0.6818]}`, `st.drinks=['初星ホエイプロテイン']`, `ProduceGuard.check_tap == 'allow'`.
- **Rust tests & build:** `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui` (`180 passed, 0 failed`), `cargo build --release -p gk-py --lib` succeeded.
- **Python tests & checks:** `pytest tests/agent/test_reward_transitions.py tests/agent/test_produce_screens.py tests/agent/test_training.py tests/agent/test_drink_recovery.py`, `python3 tools/check_policy_tags.py`, `git diff --check`.

## Next Steps

- Rebuild `libgk_py.so` on the live checkout (`cargo build --release -p gk-py --lib`) after merging this commit, then resume Run #16 via the guarded controller.
