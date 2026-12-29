# Wave 67I: Tolerate 1-Char Trailing OCR Truncation in `event_choice` Offer Equivalence

## Goal

Root-cause and fix Live Run #26 (`20261229-081749-初-legend-氷渡香名江_メタモルフォーゼ_`) W3 `おでかけ` `event_choice` Step 12 abort (`Failed: campaign offer changed during calculation` at `server/gk/agent/terminal.py:1497`) cleanly in pure Python, strictly fail-closed, with zero hardcoded choice/event names or coordinates.

## Commit SHA

`pending` (branch `t3/wave-67i-event-choice-offer-equiv`, local commit only)

## Root Cause (`before` vs `after`)

Inspection of `/media/gakumas/data/produce/runs/20261229-081749-初-legend-氷渡香名江_メタモルフォーゼ_.jsonl` (steps 8–12) and `/media/gakumas/data/produce/evidence/20261229-081749-初-legend-氷渡香名江_メタモルフォーゼ_/events.jsonl` (L54–L62):

- **Step 11 (`L54`–`L57`)**: All 3 `おでかけ` choices (`ヨーグルトパフェ`, `つくねハンバーグ`, `ドリンクバー`) were previewed, evaluated by `terminal.event_choices` with `Choice::Event` labels `["ヨーグルトパフェ", "つくねハンバーグ", "ドリンクバー"]`, cached in `run.campaign_estimates`, and `つくねハンバーグ` was tapped (`preview event choice (1st tap)`).
- **Step 12 initial frame (`L59`)**: Once `つくねハンバーグ` became highlighted (`state="primary"`), PP-OCR clipped its trailing character `'グ'` → **`つくねハンバー`**.
  - Rust `produce_event_decision` still matched masterdata effects for all 3 choices (including `trouble_penalty=True` on `ドリンクバー` despite `トラプル追加` / `国トラプル追加` badge OCR) and planned `confirm_choice` on index 1 (`planned_tap["label"] = "つくねハンバー"`).
  - However, `terminal._event_choice_labels_equivalent()` only tolerated *leading* 1-char icon prefixes (`long_.endswith(short)`), NOT *trailing* 1-char truncation (`long_.startswith(short)`).
  - Consequently, `terminal.evaluate()` missed Step 11's cached key (`_find_equivalent_event_key` returned `None`), ran a redundant 6s simulation with `before` key label `"つくねハンバー"`, and recorded `report["planned_tap"]["label"] = "つくねハンバー"`.
- **Step 12 fresh post-simulation check (`L61`)**: PP-OCR read **`つくねハンバーグ`** cleanly.
  - `terminal.evaluate()` (`session["fresh"] = True`) hit Step 11's cached key (`"つくねハンバーグ"`), leaving `before` with `"つくねハンバー"` and `session["keys"]` with `"つくねハンバーグ"`.
  - Both `_keys_equivalent(before, session["keys"])` and `same_tap` (`_tap_labels_match("つくねハンバー", "つくねハンバーグ", screen="event_choice")`) returned `False`, raising `Failed("campaign offer changed during calculation")`.

## Key Changes

- **`server/gk/agent/terminal.py`** (`_event_choice_labels_equivalent`):
  - Extended 1-char OCR drift tolerance (after icon-glyph/diacritic stripping) to accept 1-char trailing truncation (`len(long_) - len(short) == 1`, `len(short) >= 4`, `long_.startswith(short)`) while staying strictly fail-closed on trailing digits (`選択肢1` vs `選択肢10`), sign/upgrade markers (`+-＋−`), ASCII tier/variant suffixes after non-ASCII stems (`プラン選択` vs `プラン選択A`), `<4`-char stems (`見守る` vs `見守るな`), multi-char truncation (`つくねハンバ` vs `つくねハンバーグ`), and semantic swaps (`赤にする` vs `青にする`).
  - Automatically fixes both `_find_equivalent_event_key` (Step 11→12 cache hit with 0 redundant Rust simulations), `_keys_equivalent`, and `_tap_labels_match(..., screen="event_choice")`.
- **`server/tests/agent/test_terminal.py`**:
  - Added `test_event_choice_trailing_truncation_equivalence_and_fail_closed` covering positive/negative label equivalence, cold-cache `L59→L61` and warm-cache Step 11→12 `terminal.scout()` flows, fail-closed rejection on changed offer labels / effects / P-point balance, and `/tmp/run26_meta_paused6_scene.json` (plus inline fallback) parsing + `ProduceGuard.check_tap == "allow"`.
- **Rust modified**: No (pure Python).

## Verification

- **Live-frame replay (isolated `tmp_path`, zero writes to `/media/gakumas/data/produce/runs/`)**:
  - Cold-cache Step 12 `L59` (`つくねハンバー`) → `L61` (`つくねハンバーグ`) with real Rust `produce_terminal`: passed `terminal.scout()` → `confirm_choice` on `つくねハンバーグ` (`[0.50005, 0.62495]`), `ProduceGuard.check_tap == "allow"`.
  - Warm-cache Step 11→12 `L59`: hit cached Step 11 key via `_find_equivalent_event_key` with 0 extra Rust calls and 0 fresh re-checks → `confirm_choice`, `ProduceGuard.check_tap == "allow"`.
  - `campaign_state.restore()` of `20261229-081749-初-legend-氷渡香名江_メタモルフォーゼ_` (with lineage copied to `tmp_path`) onto `/tmp/run26_meta_paused6_scene.json`: restored W3 `氷渡香名江【メタモルフォーゼ】` (`prior_history=194`, `last_screen=event_choice`) → `confirm_choice` on `つくねハンバーグ` (`[0.50005, 0.62495]`), `ProduceGuard.check_tap == "allow"`.
- **Tests & Checks**:
  - Targeted pytest (`server/tests/agent/test_terminal.py -k "event_choice"`): passing.
  - `python3 tools/check_policy_tags.py`: passing.
  - `git diff --check`: clean.

## Next Steps

- Integrate `t3/wave-67i-event-choice-offer-equiv` into `main` and resume Live Run #26 W3 `おでかけ` (`resume_campaign=20261229-081749-初-legend-氷渡香名江_メタモルフォーゼ_`).
