# Wave 60F — Fix W12 `初星黒酢` P-Drink Reveal OCR (`黑`→`黒`) & Tutor `選択し、` Misclassification (Run #19)

## Goal

Diagnose and fix Live Run #19 (`20261227-184352-初-legend-葛城リーリヤ_Agitato_`) W12 pause at step 386 on the P-drink acquisition reveal overlay for PLv 61 drink **`初星黒酢`**, which OCR'd as **`初星黑酢`** and misclassified as `event_choice` (`wait_event_effects`).

## Commit SHA

`pending` (**Rust `crates/gk-produce-ui` and `crates/gk-py` modified — orchestrator must rebuild `libgk_py.so` on the live checkout**)

## Root Cause

Two interacting gaps caused the W12 `初星黒酢` P-drink acquisition reveal (`/tmp/run19_agitato_w3c_scene.json`) to miss `drink_popup` / `_standalone_drink_reveal` and fall through to `event_choice`:

1. **Missing traditional/simplified kanji OCR fix (`'黑' => '黒'`):** PP-OCR returned `黑` (`U+9ED1`) in `初星黑酢` instead of Japanese shinjitai `黒` (`U+9ED2`). Because `crates/gk-produce-ui/src/ocr_norm.rs::fix_ocr_char` and `server/gk/agent/scene.py::OCR_FIXES` did not map `'黑' => '黒'`, neither Rust `extract_drink_popup_match` nor Python `supply.drink_titles` matched `初星黒酢`.
2. **Raw `"選択"` substring rejection tripped on tutor-drink effect text:** Both `crates/gk-produce-ui/src/screen/classify.rs` (in the `drink_popup` guard) and `server/gk/agent/produce.py` (`_standalone_drink_reveal`) rejected any scene containing the bare substring `"選択"`. Both `初星黒酢` (`山札か捨札にあるスキルカードを選択し、手札に移動`) and `ほっと緑茶` (`山札か捨札にあるスキルカードを選択し、保留に移動`) contain `"を選択し、"` in their official effect text below the drink banner.

## Key Changes

- **`crates/gk-produce-ui/src/ocr_norm.rs` & `server/gk/agent/scene.py`:**
  - Added `'黑' => '黒'` (`U+9ED1` → `U+9ED2`) to both `fix_ocr_char` and `OCR_FIXES` (keeping both 15-entry tables in exact sync).
  - Added shared `contains_ui_select_cue(text: &str) -> bool` in `crates/gk-produce-ui/src/ocr_norm.rs`, re-exported from `gk-produce-ui` and exposed via PyO3 (`gk_py.rust_contains_ui_select_cue` / `server/gk/agent/ocr_norm.py::contains_ui_select_cue`) so Rust and Python share a single source of truth. Rejects UI selection/picker cues (`選択`, `選択する`, `選択中`, `選択肢`, `選択してください`, `選択した...`, `選択します`, `...選択`) while allowing battle card-tutor effect clauses (`...を選択し、...`).
- **`crates/gk-produce-ui/src/screen/classify.rs` & `server/gk/agent/produce.py`:**
  - Replaced raw `"選択"` checks in both `classify.rs` (`drink_popup`) and `_standalone_drink_reveal` with `contains_ui_select_cue(...)`, and additionally required that any element containing `"選択"` be `kind == "text"` strictly below the matched drink banner (`e.centre.y > banner.centre.y`) — zero hardcoded drink names or pixel coordinates, strictly fail-closed on real `event_choice`, pickers, overflow prompts, confirmation modals, and danger dialogs.
- **Regression tests:**
  - `crates/gk-produce-ui/src/ocr_norm.rs`: extended `unified_normalizer_fixes_simplified_betsu_consistently_across_modules` with `'黑' => '黒'` and added `contains_ui_select_cue_distinguishes_ui_prompts_from_tutor_clauses`.
  - `crates/gk-produce-ui/tests/screen_tests.rs`: added `test_w12_kurozu_pdrink_reveal_traditional_kanji_and_tutor_select_clause`.
  - `server/tests/agent/test_ocr_norm.py`: extended `test_simplified_betsu_ocr_fix_parity` with `'黑' => '黒'` and added `test_contains_ui_select_cue`.
  - `server/tests/agent/test_reward_transitions.py`: added `test_w12_kurozu_pdrink_reveal_run19_step386` (exact Run #19 W12 replay + fail-closed negatives).

## Verification / CRN Results

- **Read-only Run #19 W12 end-to-end replay** (`/tmp/run19_agitato_w3c_scene.json` + `campaign_state.restore("20261227-184352-初-legend-葛城リーリヤ_Agitato_")`):
  - `inspect_produce_screen`: `popup_reward`, `cues=('drink_popup',)`
  - `_scout_live_scene`: `screen='popup_reward'`, `parsed={'drink': '初星黒酢'}`, `recommendation={'action': 'dismiss_popup', 'drink': '初星黒酢'}`, `planned_tap={'label': '初星黑酢', 'point': [0.50005, 0.6818]}`, `st.drinks=['初星ブーストエナジー', '初星黒酢']`
  - `ProduceGuard.check_tap`: `decision='allow'`
- **Rust tests:** `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui` (`187 passed, 0 failed`).
- **Python tests & hygiene:** `test_ocr_norm.py` + `test_produce_screen_rust.py` (`111 passed`), `test_reward_transitions.py` drink-reveal subset (`8 passed`), `python3 tools/check_policy_tags.py` (`81 policy IDs match`), `git diff --check` clean.

## Next Steps

- Rebuild `libgk_py.so` on the live checkout after merging this commit, then resume Run #19 via the guarded controller.
