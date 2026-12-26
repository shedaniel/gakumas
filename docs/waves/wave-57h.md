# Wave 57H — Fix W14 Post-Lesson P-Drink Reveal Classification & `絕`→`絶` OCR (`スタミナ爆発ドリンク`, Run #16)

## Goal

Diagnose and fix Live Run #16 (`20261226-203711-初-legend-葛城リーリヤ_Agitato_`) W14 post-lesson pause at step 167 (`Unknown screen limit reached (4/4) · unclassified scene`) on a P-drink acquisition reveal overlay (`スタミナ爆発ドリンク` / `絕好調1ターン` / `元気+9`).

## Commit SHA

`pending` (**Rust `crates/gk-produce-ui` modified — orchestrator must rebuild `libgk_py.so` on the live checkout**)

## Root Cause

Three interacting gaps caused the post-lesson P-drink acquisition reveal overlay (`/tmp/run16_agitato_w11_scene.json`) to fall through to `unknown`:

1. **Missing traditional-kanji OCR normalization (`'絕' => '絶'`):** PP-OCR returned traditional `絕` (`U+7D55`) in `絕好調1ターン` instead of Japanese shinjitai `絶` (`U+7D76`). Because `crates/gk-produce-ui/src/ocr_norm.rs::fix_ocr_char` and `server/gk/agent/scene.py::OCR_FIXES` did not normalize `'絕' => '絶'`, `supply.effect_matches("絕好調1ターン", "絶好調1ターン")` failed its strict kanji check (`['絕', '好', '調'] != ['絶', '好', '調']`), causing `supply.drink_effects(...)` and `_standalone_drink_reveal(v)` to return `None`.
2. **Rust `classify.rs` (`has_in_produce_hud`):** OCR dropped the top-center stamina fraction (`45/45`), leaving top-left `Vo.レッスン 日 心 SP` + top-right `審查基准 950` + `410` P-points. `has_in_produce_hud` previously required `has_stamina_hud`, so the `drink_popup` branch was skipped.
3. **Rust `catalog.rs` (`extract_drink_popup_match`):** The orange gradient drink reveal bar (`スタミナ爆発ドリンク`, `box=[0.3093, 0.6635, 0.3926, 0.0344]`) was emitted as centered `kind="text"` rather than a wide `kind="button"` (`state="primary"`, `w >= 0.40`), so `extract_drink_popup_match` skipped it.

## Key Changes

- **`crates/gk-produce-ui/src/ocr_norm.rs` & `server/gk/agent/scene.py`:**
  - Added `'絕' => '絶'` to `fix_ocr_char` (and `OCR_FIXES`, keeping both 14-entry tables in sync) so `norm_ocr`, `fold_jp_ocr`, `clean_text`, `norm_guard_text`, `norm_scene_text`, and Python `scene.fix_ocr`/`norm` all normalize `絕好調` → `絶好調` consistently.
- **`crates/gk-produce-ui/src/screen/classify.rs`:**
  - Extended `has_in_produce_hud` to also recognize `has_criteria_hud` paired with a top-left produce activity/lesson header (`cy < 0.15 && cx < 0.45`: `レッスン`, `中間試験`, `最終試験`, `授業`, `お出かけ`, `おでかけ`, `相談`, `活動支給`, `差し入れ`, `特別指導`) when OCR drops the stamina fraction.
- **`crates/gk-produce-ui/src/screen/catalog.rs`:**
  - Extended `extract_drink_popup_match` to accept a horizontally centered non-dim `kind="text"` drink banner (`cx in 0.30..=0.70`, `cy in 0.56..=0.75`) in addition to wide `primary` banners, strictly fail-closed: requires corroborating effect lines below (`collect_nearby_desc`), requires `desc_similarity >= 0.65` against `catalog.drink_descs` when available, and requires `distinct_drinks.len() == 1` (zero hardcoded drink names or pixel coordinates).
- **Regression tests:**
  - `crates/gk-produce-ui/src/ocr_norm.rs`: `unified_normalizer_fixes_simplified_betsu_consistently_across_modules` extended with `'絕' => '絶'` checks.
  - `crates/gk-produce-ui/tests/screen_tests.rs`: `test_w14_post_lesson_text_banner_pdrink_reveal_and_negatives` (positive + fail-closed negatives for missing/wrong effects, multi-drink scenes, overflow/picker/consult prompts, and danger dialogs).
  - `server/tests/agent/test_reward_transitions.py`: `test_w14_post_lesson_text_banner_pdrink_reveal_traditional_kanji_run16_step167` (positive classification, `scout_scene`, `st.drinks` recording, `ProduceGuard.check_tap == "allow"`, self-contained `resume_campaign` replay, plus fail-closed negatives).

## Verification / CRN Results

- **Read-only Run #16 W14 replay** (`/tmp/run16_agitato_w11_scene.json` + `/tmp/run16_agitato_w11_end.jpg`):
  - `inspect_produce_screen`: `popup_reward`, `cues=('drink_popup',)`
  - Both live-in-session (`week=14`) and post-`campaign_state.restore("20261226-203711-初-legend-葛城リーリヤ_Agitato_")`: `screen='popup_reward'`, `parsed={'drink': 'スタミナ爆発ドリンク'}`, `recommendation={'action': 'dismiss_popup', 'drink': 'スタミナ爆発ドリンク'}`, `planned_tap={'label': 'スタミナ爆発ドリンク', 'point': [0.5056, 0.6807]}`, `st.drinks=['初星ホエイプロテイン', 'スタミナ爆発ドリンク']`, `ProduceGuard.check_tap == 'allow'`.
- **Rust tests & build:** `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui` (`181 passed, 0 failed`), `cargo build --release -p gk-py --lib` succeeded.
- **Python tests & checks:** targeted pytests (`test_produce_screen_rust.py`, `test_drink_recovery.py`, `test_reward_transitions.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Rebuild `libgk_py.so` on the live checkout (`cargo build --release -p gk-py --lib`) after merging this commit, then resume Run #16 via the guarded controller.
