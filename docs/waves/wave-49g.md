# Wave 49G: Fix post-Midterm `メモリー効果` card name resolution on `-`→`ー` OCR fold & low-confidence tile mismatch

## 1. Goal

Fix the Run #13 W10 post-Midterm `メモリー効果` popup stall (`/tmp/run13_ume_w10_scene.json`) where the popup granted **`私がスター`** with two centered OCR labels reading `"私がスタ-"` (ASCII `-` instead of katakana prolonged-sound mark `ー`) and a low-confidence card tile mismatch (`"番高い星"`, `score=0.514`), causing `produce._scout_live_scene` to return `planned_tap = None`.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-memory-card-ocr-resolution`)

## 3. Key Changes

- **`server/gk/agent/scene.py` & `server/gk/agent/produce.py` (`El.score`)**:
  - Added optional `score: float | None = None` to `El` and populated it from scene JSON in both `View.parse` and `produce._as_view`.
- **`server/gk/agent/produce.py` (`_canonical_memory_card_name`)**:
  - Added post-kana prolonged-sound dash folding (`_PROLONGED_DASH_RE`: `[-−―—‐‑‒–－]` after katakana/hiragana → `ー`) as a strict fallback inside `_canonical_memory_card_name` before `resolve.rules_canonical("card", ...)`, resolving `"私がスタ-"` cleanly to `"私がスター"` without loosening non-matching names.
- **`server/gk/agent/produce.py` (`メモリー効果` popup handler)**:
  - Collected canonicalized card titles in the card band (`band_titles`). When `base` (from `card_tile.text`) yields zero matches in `titles`, falls back to the unambiguous canonical card name from `band_titles` **only when** `len(set(band_titles)) == 1` AND (`len(band_titles) >= 2` OR `card_tile.score is not None and card_tile.score < 0.75`).
  - Remains strictly fail-closed when `band_titles` has 0 or ≥2 conflicting canonical names, or when a high-confidence (or unscored) tile contradicts a single OCR title.
- **`server/tests/agent/test_postmidterm_receipts.py`**:
  - Added 3 regression tests: Run #13 W10 positive replay (`"私がスタ-"` × 2 + low-confidence tile `"番高い星"` `score=0.514` → `acquired_card='私がスター'`, `ProduceGuard` `allow`), conflicting OCR titles fail-closed (`"私がスタ-"` + `"本番前夜"` → `planned_tap is None`), and single OCR title contradicted by high-confidence tile (`"一番高い星"`, `score=0.95` → `planned_tap is None`).

## 4. Verification / CRN Results

- **Run #13 W10 read-only replay** (`/tmp/run13_ume_w10_scene.json` + `20261225-151255-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene`):
  - Before: `screen='popup_reward'`, `parsed={}`, `planned_tap=None`.
  - After: `screen='popup_reward'`, `parsed={'acquired_card': '私がスター'}`, `recommendation={'action': 'dismiss_popup', 'cues': ['メモリー効果'], 'memory_card': '私がスター'}`, `planned_tap={'label': 'メモリー効果', 'point': [0.58145, 0.34995], 'reason': 'advance verified memory effect'}`, `_anchored_tap=True`, `ProduceGuard.check_tap` → `allow`.
- **Targeted pytest** (`server/tests/agent/test_postmidterm_receipts.py`, `server/tests/agent/test_result_evidence.py`): `15 passed in 12.20s`.
- **Policy tags & diff check**: `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## 5. Next Steps

- Integrate into main and resume Run #13 through the guarded live controller.
