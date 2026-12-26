# Wave 56B: Fix Rule-DB Alias `custom_unresolved` (`届いて!+` vs `届いて！+`) & Merged `ログ` Row on W18 `exam_ranking` (Run #15)

## Goal

Diagnose and fix Live Run #15 (`20261226-143713-初-legend-花海佑芽_The_Rolling_Riceball_`) W18 `exam_ranking` stopping safely with `reason="incomplete final rules"` (2nd place, `278,093 Pt`, `合格`, `本日あと1回無料` still available), and verify clean read-only resume + `final_retry` evaluation + `ProduceGuard.check_tap` (`allow`, zero game taps).

## Commit SHA

`pending` (branch `t3/fix-final-rules-custom-verify`)

## Root Cause

1. **Sole trigger of `incomplete final rules` — rule-DB OCR alias mismatch (`届いて!+` vs `届いて！+`):**
   - In `rulelang.card_db()`, `"届いて!+"` (ASCII `!`) is an OCR alias with `"alias_of": "届いて！+"` (fullwidth `！`), and ASCII `'!'` (`U+0021`) sorts before `'！'` (`U+FF01`) in `catalogue = sorted(load_cards())`.
   - W17 `特別指導` recorded `state.deck`, `state.custom_cards`, `state.custom_card_slots`, and `state.custom_receipts` under canonical `"届いて！+"` (`copies: 1`, `slot: [8, 7]`, `picks: ["元気分パラメータ+"]`).
   - W18 opening `road.parse_piles()` matched the pile row as `"届いて!+"` without canonicalizing via `resolve.rules_canonical("card", ...)`.
   - In `road.py` battle setup, `custom_lines.pop(name, None)` only popped `"届いて！+"` (leaving `"届いて!+"` in `cfg["custom"]`), and `instances.config()` matched `deck` with raw string equality `n == name`, finding `0 < 1` copies and emitting `custom_unresolved: ["届いて！+"]` → `rules["partial"]: ["届いて！+ (unverified training copy)"]` → `final_retry.capture()` `restriction = "incomplete final rules"`.
   - On archived resume, `review_resume._resolve_upgraded_customs()` and `archived_review()` also compared raw strings, failing with `ValueError("training records changed")`.
2. **Secondary resume bug caught on `/tmp/run15_ume_final_scene.json` — merged player `ログ` row:**
   - The detector merged the 2nd-place row into a single button `"2nd 278,093Pt 花海佑芽 ログ"`. Because `norm()` strips spaces (`"2nd278,093Pt花海佑芽ログ"`), `final_retry._LOG_ROW` (`(?:^|\s|pt)ログ$`) returned `None`, causing `final_retry._ranking()` to return `None` (`ValueError("final result or retry terms changed")`).
3. **Non-contributors confirmed benign:**
   - `customisation ありがとうの言葉+: no master pick renders 「11体力消費3元気+11C元気の70%分スコア上昇試験・ステージ中1回」, not used`: pile OCR glued the cost digits `11` and blue 元気 icon `C` onto an uncustomized card; `road.py` safely ignored it (`not used`), so it never entered `custom`, `custom_unresolved`, or `rules.partial`.
   - `最強パフォーマー`: `status == "ok"` in `card_db()`; `unknown status 「最強パフォーマー」:` is a runtime turn-status popup log, not a `rules.partial` entry (`rules.partial` contained only `"届いて！+ (unverified training copy)"`).

## Key Changes

- **`server/gk/exam/instances.py`:** Added strict rule-DB equivalence `_same_card(a, b)` (`a == b` or matching `resolve.rules_canonical("card", ...)`) in `instances.config()` so rule-DB OCR aliases in `deck` bind their verified receipt under `deck[idx]` without weakening missing/unrelated card checks.
- **`server/gk/agent/road.py`:**
  - Added `_canonical_pile_entries()` in `parse_piles()` to map rule-DB OCR alias card names (`届いて!+` → `届いて！+`) to canonical spellings before `join_pages()`.
  - Popped `spec["custom_cards"]` from `custom_lines` and compared `cached_rows` against `copy_cfg` by `resolve.card_key`.
- **`server/gk/agent/review_resume.py` & `server/gk/agent/final_retry.py`:**
  - Extended `_resolve_upgraded_customs()` to resolve archived alias-spelled `custom_unresolved` entries when `cfg_deck` has the exact tracked copy count under a rule-DB alias and any alias-keyed `cfg["custom"]` entry matches the verified master receipt (strictly fail-closed on conflicting effects or missing/unrelated cards).
  - Canonicalized `custom_instances` vs `state.custom_receipts` key comparison in `review_resume.archived_review()` and `final_retry.linked_opening()` (with length check against collisions).
  - Updated `final_retry._log_elements()` to check `_LOG_ROW` on raw whitespace-preserving text and `nt.endswith("ログ") and road.PT.search(nt)` so merged player rows like `"2nd 278,093Pt 花海佑芽 ログ"` verify cleanly while rejecting non-log words (`カタログ`, `プロローグ`, `ログイン`).
- **`server/tests/agent/test_training_instances.py` & `server/tests/agent/test_review_resume.py`:** Added unit tests reproducing the exact Run #15 W18 alias mismatch, merged `ログ` row, `keep_final` review, and fail-closed negative cases.
- **`crates/`:** No Rust changes required (pure Python change).

## Verification

- **Read-only Run #15 W18 resume verification** (`campaign_state.restore("20261226-143713-初-legend-花海佑芽_The_Rolling_Riceball_")` + `review_resume.recover` + `produce._scout_live_scene` + `final_retry.review` with real `Reader()` on `/tmp/run15_ume_final_end.jpg` & `/tmp/run15_ume_final_scene.json` and real Rust `produce_final_retry`, zero game taps):
  - `custom_unresolved`: `None`; `rules.partial`: `[]`; `custom_instances`: all 4 trained cards (`1`, `2`, `4`, `8`).
  - `final_retry` decision: **`keep_final`** (`mean gain -893.1`, `SE 179.3`, `lower net gain -1244.6`, `current_evaluation 16841` vs `expected_evaluation 15947.9`, `SS+ 0%`, `SSS 0%`, `worse 75%–79%`).
  - `planned_tap`: `{"label": "次へ", "point": [0.5, 0.8854166666666666], ...}` (located dynamically via `_ranking_next`).
  - `ProduceGuard.check_tap`: `decision == "allow"`.
- **Targeted pytests:** `test_final_retry.py`, `test_review_resume.py`, `test_training_instances.py`, `test_trained_hand.py`, `test_road.py`, `test_road_resume.py`, `test_road_drink_targets.py` — **`298 passed, 2 skipped`**.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate branch `t3/fix-final-rules-custom-verify`, restart `gk-actions`/`gk-gateway` (pure Python; no Rust rebuild required), and resume Live Run #15 on W18 `exam_ranking` (`keep_final` → `次へ`).
