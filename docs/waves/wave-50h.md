# Wave 50H — Fix `メモリー確定確認` Spend/Cost False Positive on Card-Description `消費` (Run #13 Memory B)

## 1. Goal

Fix the Run #13 `produce-memory (mode=reroll)` false positive on `メモリー確定確認`, where the dimmed background skill-card description of Memory B (`やる気消費3`, OCR'd as `书消費3`) tripped `"spend/cost cue (消費)"` in `server/gk/agent/memory_finish.py` and caused the controller to tap `×キャンセル` instead of confirming Memory B. Keep all real currency, ticket, jewel, and spend cues strictly fail-closed.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/memory-confirm-spend-guard`).

## 3. Key Changes

- **`server/gk/agent/memory_finish.py`:**
  - Added `_CONFIRM_FORBIDDEN_TOKENS = ("無償", "チケット")` to `_assess_memory_confirm_safety` so confirming an already-generated memory on `メモリー確定確認` unconditionally blocks any ticket or `無償` cue in addition to `_HARD_FORBIDDEN_REROLL_TOKENS` (`ジュエル`, `有償`, `購入`, `ガチャ`, etc.), `_PRICE_RE`, `_STANDALONE_STONE_RE`, `_STANDALONE_AP_RE`, and `produce_guard.classify_danger(v)`.
  - Split card-effect cost scrubbing into `_EXPLICIT_CARD_EFFECT_COST_RE` (`消費体力`, `(?:固定体力|体力|元気|やる気|好印象|集中|絶?好調|全力値|指針)を?消費(?:\s*\d+)?`), `_GARBLED_CARD_COST_RE` (1-char non-currency CJK/kana prefix + `消費\d{1,2}` without trailing currency/verb units, e.g. `书消費3`, `や消費3`), and `_BARE_CARD_AREA_COST_RE` (bare `消費\d{1,2}` only inside the card-description area).
  - Added anchor-derived `_memory_confirm_header(v)` and `_has_memory_confirm_spend_cue(v, comp)` (zero hardcoded coordinates or card names): whole-screen spend verbs (`消費して`/`消費します`/`消費する`) and non-battle-stat `を消費` always block; elements at or below the detected `メモリー確定確認` header (modal body/buttons) block on ANY `消費` with zero stripping; only elements strictly above the `メモリー確定確認` header (dimmed background card description) allow battle card-cost phrases.
- **`server/tests/agent/test_memory_finish.py`:**
  - Added `test_memory_confirm_modal_allows_garbled_card_desc_cost_and_blocks_real_spend` covering positive card-description costs (`书消費3`, `やる気消費3`, `体力消費2`, `好調消費2`, `好印象消費3`, `元気消費2`, `全力値消費5`, `消費体力減少1ターン`, bare `消費3`) and negative real-spend cases (`ジュエルを消費`, `チケットを消費して`, `無償ジュエル`, `100ジュエル`, `有償`, `購入`, `ガチャ`, `160円`, `¥480`, `を消費`, `消費して`, `消費100`, `消費1枚`, `消費1個`, plus `消費` inside the modal body).

## 4. Verification Results

- **Targeted pytests:**
  - `server/tests/agent/test_memory_finish.py` + `server/tests/agent/test_produce_memory.py` + `server/tests/agent/test_memory_thumbnail.py`: **55 passed, 1 skipped** (`6.53s`).
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## 5. Next Steps

- Re-run guarded `produce-memory` choose/finish on Run #13 to confirm Memory B cleanly through `メモリー確定確認`.
