# Wave 60C — Fix `パス` Caution-Keyword False Positive on `パステル気分` (Run #19 `step3_memory`)

## 1. Goal

Fix the Run #19 (`葛城リーリヤ【Agitato】`) `step3_memory` `blind_confirm` false positive where tapping `決定` (`put memory #25 in slot 2 of preset 20`) was blocked by `CAUTION_KEYWORDS` `"パス"` matching the bottom-edge card tile `"パステル気分"` on `/tmp/run19_agitato_scene.json`, without hardcoding card names or weakening any real Pass / Password / Billing caution guardrails.

## 2. Commit SHA

`pending` (recorded on branch `t3/fix-pass-caution-keyword`)

## 3. Key Changes

- **Masterdata audit (`/media/gakumas/data/master/*.json` + `zukan/zukan.json`):** Scanned all 8 master JSON files (plus `zukan.json` and inventory JSONs) for `"パス"`. Found exactly 4 unique strings, all benign katakana compounds where `"パス"` is immediately followed by a katakana letter:
  - `N.I.Aパスケース` (`master/items.json`, `zukan/zukan.json`)
  - `パステル気分` (`master/cards.json`, `zukan/zukan.json`)
  - `パステル気分+` (`master/cards.json`, `zukan/zukan.json`)
  - `試験ごとに、以降2回まで、パステル気分使用後、スキルカード使用数追加+1H.I.F専用　重複発動不可` (`master/memories.json`)
- **Shared Rust guardrail engine ([crates/gk-produce-ui/src/guard.rs](../../crates/gk-produce-ui/src/guard.rs)) — Rust modified (`libgk_py.so` rebuild required):**
  - `server/gk/agent/produce_guard.py` is already a thin PyO3 facade over `crates/gk-produce-ui/src/guard.rs` (no duplicate Python keyword table).
  - Added `is_katakana_letter(c: char)` (`\u{30A1}..=\u{30FA}` or `ー`) and `matches_caution_pass_word(nt: &str)` to match `"パス"` as a standalone/suffix loanword ("Pass") or `"パスワード"` / `"パスコード"` (end-of-string, followed by a non-katakana character, or prefix of `"パスワード"`/`"パスコード"`), iterating across all occurrences so mixed strings like `"パステル気分とプレミアムパス"` remain strictly blocked.
  - Wired `matches_caution_pass_word(&it.norm_text)` for `kw == "パス"` in the `CAUTION_KEYWORDS` blind-confirm check.
- **Unit tests:**
  - [crates/gk-produce-ui/tests/guard_tests.rs](../../crates/gk-produce-ui/tests/guard_tests.rs): `caution_pass_word_allows_katakana_compounds_and_blocks_real_passes`
  - [server/tests/agent/test_produce_guard.py](../../server/tests/agent/test_produce_guard.py): `test_caution_pass_word_allows_pastel_and_blocks_real_passes`

## 4. Verification / Replay Results

- **Saved-frame replay (`/tmp/run19_agitato_scene.json`):** `ProduceGuard().check_tap(view, "決定", "put memory #25 in slot 2 of preset 20")` → `decision == "allow"` (`in_consult_shop=False`).
- **Masterdata verification:** `0/4` false positives across all `/media/gakumas/data/master/*.json` strings containing `"パス"`.
- **Rust tests (`GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`):** `184 passed` (`22` unit + `53` `guard_tests` + `84` `screen` + `25` `training_receipt`).
- **Python guard tests (`PYTHONPATH=server GK_PY_PROFILE=dev-release GK_DATA=/media/gakumas/data pytest server/tests/agent/test_produce_guard*.py -q`):** `51 passed`.
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## 5. Next Steps

- Rebuild `libgk_py.so` for the active live profile (`release` and/or `dev-release`) when integrating into the live box, then resume Run #19.
