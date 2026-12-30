# Wave 72U — Fix `や石+<N>` OCR Guard False Positive & `交換確認` Resume

## Goal
Diagnose and fix `GUARD BLOCKED [jewel_spend]: dangerous screen (jewel_spend): standalone 石 paired with consumption/recovery context (matched='や石+6')` on Speedrun Idol #3 (`篠澤広【光景】`) W8 `相談` `交換確認` (`トキメキ+`, `590 → 440` P-points; `/tmp/speedrun_paused20.{jpg,json}`, `20261230-170405-初-legend-篠澤広_光景_.jsonl`), and ensure `resume_campaign` cleanly resumes from the parked `交換確認` modal without looping or aborting on missing receipt.

## Commit SHA
`pending` (branch `t3/wave-72u-yaruki-ishi-ocr`)

## Key Changes
- **[`server/gk/agent/produce_guard.py`](../../server/gk/agent/produce_guard.py)**:
  - Added shared fail-closed `_can_sanitize_yaruki_ishi()` / `_normalize_yaruki_ishi_text()` helpers and `sanitize_passive_yaruki_ishi_items()` / `sanitize_passive_yaruki_ishi_view()` to normalize the Produce card stat OCR misread `や石+<N>` → `やる気+<N>` strictly on non-interactive `kind == "text"` elements when zero jewel/real-money/purchase/shop/AP-refill/gacha cues (`_YARUKI_ISHI_SCREEN_DISQUALIFIERS`, `_RENTAL_PRICE_RE`) appear anywhere on screen.
  - Wired `sanitize_passive_yaruki_ishi_items()` into `_guard_items()` (used by `classify_danger` and `check_tap`) while leaving every other `石` token and all interactive elements untouched.
- **[`server/gk/agent/produce.py`](../../server/gk/agent/produce.py)**:
  - Wired `sanitize_passive_yaruki_ishi_view()` into `inspect_produce_screen()` alongside existing passive view sanitizers so screen inspection and `ProduceGuard` agree.
  - Added `_verify_mid_consult_exchange_confirm_resume()` and integrated it into `resume_campaign`'s `opening == "consult"` recovery path: verifies both `first_view` and `later` show the safe `相談` `交換確認` modal matching the immediately preceding `tap_exchange` record (`target`, `price`, `p_points`, `before → after`, stamina), restores `consult_pending_confirm`, and transitions to `recovered_shop` so `scout_scene()` confirms `交換`.
- **[`server/tests/agent/test_produce_guard.py`](../../server/tests/agent/test_produce_guard.py)**:
  - Added `test_wave72u_yaruki_ishi_ocr_normalized_in_consult_and_real_ishi_screens_block` (inline + saved `/tmp/speedrun_paused20_scene.json` replay + full-width + 22 fail-closed negative cases) and `test_wave72u_mid_consult_exchange_confirm_resume_and_fail_closed`.

## Verification / CRN Results
- Targeted guard tests (`server/tests/agent/test_produce_guard.py`): `56 passed` (including live `/tmp/speedrun_paused20_scene.json` replay and negative fail-closed checks).
- Policy & diff hygiene: `python3 tools/check_policy_tags.py` and `git diff --check` clean.
- Pure Python fix: zero Rust changes, zero hardcoded card names or pixel coordinates.

## Next Steps
- Critic review and push `t3/wave-72u-yaruki-ishi-ocr` to `origin/main` while the resumed speedrun completes Idol #3 → Idols #4–#9.
