# Wave 67G — Fix `rental_picker` Inertia Retry, Retap Guard & `step2_support` Verify Gate

## Goal
Fix the 4 compounding Live Run #26 (`20261229-072313-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 15–32) `rental_picker` / `step2_support` bugs where target `s_card-3-0093` (`長旅おつかれさま！`) was missed during scroll deceleration and permanently blacklisted, an already-selected R card row (`念入りにストレッチ`) was accidentally confirmed & exited via confirm-on-re-tap after `リスト更新` + `icon`/`text` OCR flip, and `step2_support` advanced past `次へ` with `setup_rental_verified=False`. Pure Python only (zero Rust changes, zero hardcoded card/friend names or coordinates).

## Commit SHA
`pending` (branch `t3/wave-67g-rental-picker-retap-and-verify`)

## Root Cause
1. **Scroll inertia miss + premature permanent blacklist (`produce.py`):** `scroll_rental_picker` settled for only `SETTLE_MODERATE_S` (`0.45s`), so Step 21 captured `にし` (`PLV 87`) mid-deceleration and missed the tap (~93 px), yet immediately appended `"にし|plv87"` to `setup_rental_inspected_rows` so Step 22 scrolled right past the stationary target.
2. **Confirm-on-re-tap hazard on already-selected rows (`produce.py`):** Tapping the body of an already-selected friend row in-game immediately confirms and exits `rental_picker` (bypassing `決定` and `setup_rental_allow_fallback=False`). `refresh_rental_picker` wiped `setup_rental_inspected_rows` even though the previously selected row remained selected in the header (and R cards with no `獲得` tag returned `header_name=None` from `slot20.support_header_name()`). When OCR flipped the friend name between `kind="icon"` (`40888x|plv72`) and `kind="text"` (`ペーペー丸|plv72`), `row_id` dedup broke and Step 30 re-tapped the already-selected row.
3. **`step2_support` failed open on `setup_rental_verified=False` (`produce.py`):** After the unexpected exit left slot 6 populated without `_emit_confirm()`, `rental_slot` (`レンタルのみ`) was `None`, so `step2_support` tapped `次へ` and launched the produce with the wrong rental card.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Raised `scroll_rental_picker` post-tap settle in `_post_tap_settle_s()` to `SETTLE_SETUP_TRANSITION_S` (`0.85s`, matching `refresh_rental_picker`).
  - Added `RENTAL_PICKER_MAX_MATCH_ATTEMPTS = 2` with per-row attempt tracking (`_rental_match_attempts()`, `_record_rental_match_attempt()`) so a `target_match` row whose first tap misses (header unchanged) retries once instead of being permanently blacklisted on attempt 1, while remaining bounded (`<= 2`) and never re-tapping a row whose tap changed the header to a non-target card.
  - Added stable cross-frame row identity (`plv_norm`, `friend_name` on `_RentalRow`, `_rental_row_identity()`, `_rental_rows_same_identity()`), preferred `text` friend name → `PLv` → left-column fallback in `_extract_rental_rows()`, extended `_rental_header_info()` with a stat-bar-anchored title fallback for R cards lacking a `獲得` tag, and tracked `setup_rental_selected_row` + `setup_rental_pending_tap` across scrolls and `refresh_rental_picker` (via DRY `_clear_rental_pass_state()`) so an already-selected row is never re-tapped as an `inspecting=True` probe (even across `リスト更新` and `icon`/`text` OCR flips).
  - Extracted DRY `_rental_target_spec()` and `_step2_rental_slot_point()` (derived from `slot20.setup_slot_grid()` cell 5 or unique right-hand `レンタル` anchor, zero hardcoded coordinates) and gated `step2_support` before `次へ` when a required `rental_support` is unverified (`not st.setup_rental_verified and not st.setup_rental_allow_fallback`): reopens `rental_picker` up to `RENTAL_PICKER_MAX_REOPENS = 2` (re-derived in `_scout_live_scene()`), then fails closed with `stop_rental_unverified` (handled cleanly in `produce_play()`).
- **`server/tests/agent/test_rental_picker.py`**:
  - Added 3 focused Wave 67G unit tests covering: (1) `scroll_rental_picker` `0.85s` settle + `target_match` inertia-miss 1-retry & bound + false-positive header-change guard; (2) never re-tapping an already-selected row across `refresh_rental_picker` and `icon`/`text` OCR flips (including R-card header without `獲得`, same-pass flips, and same-PLv distinct friends); (3) `step2_support` fail-closed reopen bound (`<= 2`) and `stop_rental_unverified` (plus missing-anchor fail-closed, `_scout_live_scene` anchor preservation, and verified `次へ` advance).

## Verification
- `pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce.py -k rental -q`: **`35 passed, 315 deselected`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Rust modified: **No**.

## Next Steps
- Review and integrate Wave 67G into `main` for the next live produce run.
