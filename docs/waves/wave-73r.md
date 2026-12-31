# Wave 73R — Fix stat toast yen OCR false positive in guard

## 1. Goal

Fix the Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`, W12→W13 transition right after dismissing `フレッシュビネガー`) live pause (`GUARD BLOCKED [real_money]: dangerous screen (real_money): real-currency price label detected`, step 104 in `20261230-234646-初-legend-有村麻央_Feel_Jewel_Dream_.jsonl`, evidence `events.jsonl` seq 3883 / `scene-178.jpg`), where PP-OCR misread `+2` as `￥2` in a support-ability stat-gain toast banner (`button`: `'アクティブスキルカード獲 得時、ビジュア形上昇￥2'`), tripping Rust `guard.rs::matches_price_re` (`price_jpy`).

## 2. Commit SHA

- Branch: `t3/wave-73r-real-money-stat-toast`
- Commit: amended on `t3/wave-73r-real-money-stat-toast` (unpushed; parent integrates)

## 3. Key Changes

- **`server/gk/agent/produce_guard.py`:**
  - Renamed `_YARUKI_ISHI_SCREEN_DISQUALIFIERS` to shared `_PASSIVE_OCR_SCREEN_DISQUALIFIERS` (DRY across both passive OCR sanitizers) and extracted `_replace_el_text(e, text)` helper.
  - Added strictly fail-closed `sanitize_passive_stat_toast_yen_items()` and `sanitize_passive_stat_toast_yen_view()` normalizing only `<stat_verb>\s*[¥￥]\s*([1-9]\d?)(?!\d|,|\.|円)` (`上昇|回復|増加|減少|獲得|アップ|ダウン`, values `1..99`) → `<stat_verb>+<N>` on non-dialog `text`/`button` elements, and wired `sanitize_passive_stat_toast_yen_items()` into `_guard_items()`.
  - Fail-closed guarantees: returns unchanged if ANY `dialog` element exists on screen, if ANY screen disqualifier (`_PASSIVE_OCR_SCREEN_DISQUALIFIERS`: jewel, purchase, shop, billing, AP-refill, or gacha cues) appears anywhere on screen, or if ANY residual currency price label remains after normalizing only the stat-verb `￥<1-99>` matches. Genuine prices (`￥160`, `￥480`, `￥1,000`, `￥10,000`, `¥120`, `160円`, standalone `￥2`, `上昇￥160`, `上昇￥20円`, `上昇$2`, `dialog`/`title` `上昇￥2`, `購入` + `上昇￥2`) remain 100% hard-blocked as `real_money`.
- **`server/gk/agent/produce.py`:**
  - Wired `sanitize_passive_stat_toast_yen_view()` into `inspect_produce_screen()` alongside `sanitize_passive_yaruki_ishi_view()` so Rust screen inspection sees the same fail-closed passive OCR normalization as `ProduceGuard`.
- **`server/tests/agent/test_produce_guard.py`:**
  - Added `test_wave73r_stat_toast_yen_ocr_replay_and_unit_normalization` (exact step-104 seq-3883 scene replay + verb/width/kind coverage).
  - Added `test_wave73r_stat_toast_yen_fail_closed_real_money_still_blocks` (17 real-money / boundary / dialog / title cases + 16 screen-disqualifier cases).
  - Added `test_wave73r_tmp_path_isolated_campaign_resume_after_guard_block` (`tmp_path`-isolated `campaign_state.restore` → W13 `week_schedule` resume with zero `/tmp` dependency).

## 4. Verification / CRN Results

- Exact step-104 scene (`events.jsonl` seq 3883): `ProduceGuard().classify(...)` → `dangerous=False`, `produce.inspect_produce_screen(...)` → `card_pick`, `dangerous=False`.
- Saved paused snapshot (`/tmp/speedrun_paused43_scene.json` + `campaign_state.restore(..., expected_id="20261230-234646-初-legend-有村麻央_Feel_Jewel_Dream_")`): clean W13 `week_schedule` resume (`dangerous=False`).
- Targeted pytest (`server/tests/agent/test_produce_guard.py -q`): all passed.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Parent merges `t3/wave-73r-real-money-stat-toast` and resumes Speedrun Idol #7 from W13 `week_schedule`.
