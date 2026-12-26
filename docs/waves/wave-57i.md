# Wave 57I — Fix W15 Skill Card Change Receipt `力`→`カ` OCR Lookalike (`願いの力`, Run #16)

## Goal

Diagnose and fix Live Run #16 (`20261226-214031-初-legend-葛城リーリヤ_Agitato_`) W15 `授業` post-change skill card reveal (`popup_reward`) stopping safely at step 54 (`screen=popup_reward had no planned tap 4 times`) when PP-OCR read `演出計画を願いの力にチェンジしました` as `演出計画を願いのカにチェンジしました` (kanji `力` → katakana `カ`).

## Commit SHA

`pending` (pure Python in `server/gk/agent/card_change.py` — **no Rust changes**, no `libgk_py.so` rebuild required)

## Root Cause

On the W15 post-change skill card reveal (`/tmp/run16_agitato_w14_scene.json`), the card label below the tile read canonical `願いの力` while the speech bubble read `演出計画を願いのカにチェンジしました` (`力` → katakana `カ`).

- `ocr_norm.fold_jp_ocr` already folds `力` → `カ` (and other JP OCR lookalikes like `一`/`ー`, `二`/`ニ`, `口`/`ロ`, `夕`/`タ`, `ヘ`/`へ`, dakuten, small kana), with **0 collisions across all 940 canonical cards** in `rulelang.card_db()`.
- However, `card_change.receipt()` (live-in-session path when `state.pending_change` is set) and `card_change.passive_receipt()` (post-restore / passive path when `state.pending_change is None`) both called `resolve.rules_canonical("card", ...)` directly, which only applies NFKC width/spacing folding and returned `None` for `願いのカ`:
  - **Live-in-session (`pending_change` set):** `card_change.receipt()` returned `None`, causing `produce.py` to emit `{"action": "wait_change", "reason": "change receipt incomplete"}` (`planned_tap=None`) and safely stop after 4 identical frames.
  - **Post-restore (`pending_change is None`):** `card_change.passive_receipt()` also returned `None`, causing `produce.py` to fall through to generic `popup_reward` dismissal **without updating `state.deck`** (leaving `演出計画` in the deck and omitting `願いの力`).

## Key Changes

- **`server/gk/agent/card_change.py`:**
  - Added cached, strictly fail-closed `_canonical_card(text)` (exact `resolve.rules_canonical("card", ...)` fast path, else unique `len(matches) == 1` lookup in `ocr_norm.fold_jp_ocr` index over `rulelang.card_db()`, rejecting garbled `++` and any fold collision).
  - Added `_strip_old_prefix(prefix, old_variants)` so `card_change.receipt()` also tolerates JP OCR lookalikes in the outgoing card name while remaining fail-closed on wrong outgoing cards.
  - Wired `_canonical_card` into both `card_change.receipt()` and `card_change.passive_receipt()` (announcement outgoing/incoming card names and on-screen card label), always recording the **canonical** card name (`願いの力`) in `state.deck` and never the raw OCR string (`願いのカ`). Zero hardcoded card names or pixel coordinates; zero Rust edits.
- **`server/tests/agent/test_reward_transitions.py`:**
  - Added `test_w15_card_change_receipt_kanji_katakana_lookalike_run16_step54` covering: live-in-session (`receipt`), post-restore (`passive_receipt` + repeat-frame dedupe + self-contained `resume_campaign` replay), outgoing/label OCR lookalikes, `ProduceGuard.check_tap == "allow"`, canonical `願いの力` deck update, and fail-closed negatives (unknown card, mismatched tile label, `++` double-plus, wrong outgoing card, danger dialog, blocked control text, and ambiguous `fold_jp_ocr` collision).

## Verification / CRN Results

- **Read-only Run #16 W15 replay** (`/tmp/run16_agitato_w14_scene.json` + `/tmp/run16_agitato_w14_end.jpg`):
  - **Post-restore (`campaign_state.restore("20261226-214031-初-legend-葛城リーリヤ_Agitato_")`):** `screen='popup_reward'`, `recommendation={'action': 'dismiss_popup', 'cues': ['にチェンジ'], 'outgoing': '演出計画', 'replacement': '願いの力', 'deck_count': 27}`, `planned_tap={'label': '演出計画を願いのカにチェンジしました', 'point': [0.50005, 0.7724], 'reason': 'advance verified card replacement'}`, `ProduceGuard.check_tap == 'allow'`, `st.deck` `27 -> 27` (`演出計画: 1 -> 0`, `願いの力: 0 -> 1`, `願いのカ: 0`).
  - **Live-in-session (`pending_change=('演出計画', 'receipt', ...)`):** identical verified recommendation, `planned_tap`, `ProduceGuard.check_tap == 'allow'`, `pending_change` cleared to `None`, `st.deck` `27 -> 27` (`演出計画: 1 -> 0`, `願いの力: 0 -> 1`, `願いのカ: 0`).
- **Tests & checks:**
  - Targeted pytests: `test_reward_transitions.py -k "test_w15_card_change_receipt_kanji_katakana_lookalike_run16_step54 or card_change"` (`3 passed`), `test_change_receipt.py` + `test_dec16_produce_fixes.py` (`23 passed`).
  - `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`).
  - `git diff --check` (clean).

## Next Steps

- Integrate and resume Run #16 via the guarded controller (no Rust rebuild required).
