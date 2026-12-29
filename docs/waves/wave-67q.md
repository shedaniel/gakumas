# Wave 67Q — Disambiguate distinct template-sharing `event_choice` labels (Run #27 W11)

## 1. Goal

Fix Live Run #27 (`20261229-113608-初-legend-氷渡香名江_メタモルフォーゼ_`, W11 `おでかけ`, steps 17–20) pausing on `event_choice` with `wait_event_effects` (`"Ambiguous or disabled event selection"`) in pure Python (zero Rust changes, zero hardcoded event/choice names or coordinates), while keeping all fail-closed guards intact.

## 2. Commit SHA

`pending` (branch `t3/wave-67q-event-choice-preview`, unpushed)

## 3. Root Cause

- On W11 `おでかけ` (`stamina 12/30`, `P 120`, `Vo 823 / Da 474 / Vi 1025`), `parse_event_screen()` cleanly parsed all 3 enabled choices (`state == "secondary"`, `selected_choice is None`):
  1. `なにか気になることでも？` (`P -80`)
  2. `倉本さんのような子ですね` (`P -80`)
  3. `氷渡さんのような子ですね` (`トラブル追加`, OCR'd as `トラプル追加`)
- `crates/gk-produce-ui/src/event.rs::decide()` checks pairwise `same_label(p, s)` across all choices on the same frame, which delegates to `gk_produce_ui::screen::ocr_similar(a, b)` (`max_len >= 9 && edit_distance <= 2 && sequence_matcher_ratio >= 0.80`).
- Choices 1 and 2 (`倉本さんのような子ですね` vs `氷渡さんのような子ですね`) are genuinely distinct 12-char Japanese labels sharing a 10-char suffix (`さんのような子ですね`), giving edit distance `2` and similarity ratio `20/24 = 0.8333 >= 0.80`.
- `same_label()` therefore false-triggered `"Ambiguous or disabled event selection"`, causing `produce_event_decision` to return `wait_event_effects` on 4 consecutive ticks without previewing any choice.

## 4. Key Changes

- **`server/gk/agent/produce.py`**:
  - Extracted shared `_EVENT_LEADING_ICON_PUNCT` (reused by `_CHOICE_ICON_CHARS`, DRY).
  - Added pure, strictly fail-closed helpers `_event_choice_folded_key()`, `_event_labels_ocr_similar()` (reusing `customs.edit_distance()`), and `_disambiguate_similar_event_choices(v, ev, prior)`.
  - When two or more choices on the same frame have non-empty, pairwise-distinct folded keys (after stripping leading icon punctuation), are vertically separated (non-overlapping), have no ambiguous multi-selection (`primary` count `<= 1`) and no disabled selected choice, yet collide under `ocr_similar`, `_disambiguate_similar_event_choices()` attaches deterministic digit tags (`#<idx+1>`) to the colliding labels in both `decide_v` and `decide_prior` (verified by re-parsing `tagged_v`).
  - `_review_event()` immediately strips the synthetic tags from `rec["review"]["labels"]` after `produce_event_decision` returns, keeping logged history, `prior` continuity, `_reconcile_short_primary_choice()`, and `terminal.event_choices()` clean.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave67q_run27_w11_outing_event_choice_replay`: replays exact `/tmp/run27_meta_paused2_scene.json` (single-step preview choice 0 with clean labels and `ProduceGuard.check_tap == "allow"`, multi-step `choice 0 -> choice 1 -> choice 2` continuity with real W11 `おでかけ` masterdata tooltips, and isolated `tmp_path` `resume_campaign` replay of Run #27).
  - Added `test_wave67q_event_choice_disambiguation_negative_fail_closed`: verifies fail-closed behavior on genuinely disabled (`dim`) choices, unaffordable `P -80` choices, ambiguous multi-selected (`2× primary`) choices, exact and icon-prefix duplicate labels, and unexpected mid-review label changes.

## 5. Verification

- **Isolated `tmp_path` Run #27 replay (`/tmp/run27_meta_paused2_scene.json`)**:
  - `produce_play` with `resume_campaign=20261229-113608-初-legend-氷渡香名江_メタモルフォーゼ_` plans `preview_choice` (`choice_index=0`, `なにか気になることでも？`, `point=[0.50005, 0.54585]`) with clean `review.labels` and `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest**:
  - `server/tests/agent/test_produce.py -k "wave67q or event_choice or event_review"`: `33 passed, 308 deselected`
- **Checks**:
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean
  - Rust modified: `No`

## 6. Next Steps

- Run Critic review, integrate to `main`, and resume Live Run #27 from W11 `おでかけ`.
