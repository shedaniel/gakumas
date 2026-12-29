# Wave 67D — Skip Uncatalogued Non-Target Idol Cards on `step1_idol` Carousel

## Goal
Fix Live Run #26 (`20261229-070436-初-legend-氷渡香名江_メタモルフォーゼ_`, `setup_wizard` / `1.アイドル選択`, Step 13) stalling in `wait_idol` (`need an unambiguous matching idol card` ×4 → `stopped safely: screen=setup_wizard had no planned tap 4 times`) when the idol carousel lands on an uncatalogued non-target card (`[ガラクタロード] 藤田ことね`, absent from `master/`) while scanning toward `氷渡香名江【メタモルフォーゼ】` (`i_card-hkne-3-000`).

## Commit SHA
`pending` (branch `t3/wave-67d-idol-carousel-skip-uncatalogued`)

## Key Changes
- **`server/gk/agent/produce.py` (pure Python, zero Rust changes, zero hardcoded idol names/coordinates):**
  - Extracted DRY `_Step1IdolHeader` and `_extract_step1_idol_header(v)` reused by `_parse_step1_idol_header(v, _header=...)` so top-right `step1_idol` header extraction runs once without duplicating OCR filtering.
  - Added fail-closed `_step1_idol_text_hints_target(text, target)` (substring / `SequenceMatcher >= 0.5` overlap check) and `_step1_idol_uncatalogued_contradicts(st, hdr)`: when `_parse_step1_idol_header()` returns `None` for a requested target `st.idol`, returns a stable `ocr:...` key (e.g. `ocr:藤田ことね【ガラクタロード】`) **only** when the header unambiguously contradicts the target's character or bracketed card title, and returns `None` (staying in `wait_idol`) on blank/unreadable headers, multi-character ambiguity, missing bracketed titles for same-character cards, partial/typo target-matching titles, bare-character same-character cards, or unspecified `st.idol`.
  - Wired `uncatalogued_key` into `scout_scene()`'s `step1_idol` handler so clearly contradicting uncatalogued cards reuse the exact same bounded carousel-step action (`next_idol`/`prev_idol`, anchor-derived `_step1_idol_carousel_point`, `STEP1_IDOL_SETTLE_WAITS`, boundary reverse, `carousel_wrapped`, and `STEP1_IDOL_MAX_STEPS`), record the `ocr:...` key in `st.setup_idol_seen` / `current_idol` without polluting `st.setup_idol_trail` or `idol_carousel_order.json`, and keep `次へ` strictly fail-closed (`header_info is not None and _step1_idol_matches(st, header_info)`).
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave67d_idol_carousel_skips_uncatalogued_card_run26_replay` replaying `/tmp/run26_meta_paused_scene.json` (plus inline equivalent) with target `氷渡香名江【メタモルフォーゼ】` — verifying `next_idol`, `次のアイドル` (never `wait_idol` or `次へ`), `ProduceGuard.check_tap == "allow"`, clean `carousel_wrapped` termination, and zero `ocr:` keys written to `idol_carousel_order.json`.
  - Added `test_wave67d_idol_carousel_fail_closed_on_blank_or_ambiguous_header` covering blank headers, partial target-matching titles (`[メタモル]`), 1-char OCR typos (`[メタモルフォーセ]`), dropped card titles, conflicting target-hinting titles, unspecified `idol=""`, and bare-character same-character cards.

## Verification Results
- Saved-scene replay (`/tmp/run26_meta_paused_scene.json`, target `氷渡香名江【メタモルフォーゼ】`): `screen=setup_wizard`, `step=step1_idol`, `action=next_idol`, `current_idol=ocr:藤田ことね【ガラクタロード】`, `planned_tap=次のアイドル @ [0.5454, 0.7054]`, `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`server/tests/agent/test_produce.py -k "idol_carousel or setup_wizard or wave67d"`): `6 passed`; `-k "step1_idol"`: `12 passed`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-67d-idol-carousel-skip-uncatalogued`, resume Live Run #26, and run Critic review before pushing to `origin/main`.
