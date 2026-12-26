# Wave 51A — Fix Multi-Copy Trained+Untrained Card Blocked as `unverified training effect on lifted` (Run #13 W18 Attempt 2 `元気な挨拶+`)

## 1. Goal

Diagnose and fix the Run #13 W18 Final Attempt 2 incident where both copies of `元気な挨拶+` (Copy #1 trained in W9 `特別指導` to `元気の200%分パラメータ上昇`, Copy #2 purchased untrained in W17 `相談` at `120%`) were repeatedly excluded as `unverified training effect on lifted 元気な挨拶+`, preventing Ume from playing her main finisher on T8, T10, and T12. Keep all lifted-card verification strictly fail-closed with zero hardcoded card names or pixel coordinates.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-lifted-card-verification`).

## 3. Root Cause & Key Changes

Inspection of all 9 saved lift observations (`花海佑芽【TheRollingRiceball】-produce-final-1798220398.lift-*.{json,jpg}`) revealed **two** distinct root causes:

1. **Detector-misclassified `button` icon glyph inside tooltip (`'C'`):** Perception classified the blue `元気` diamond icon next to `元気の{120,140,200}%分スコア上昇` as `kind="button", state="primary", text="C"` (`box=[0.237, 0.5469, 0.1593, 0.0302]`), whose right edge overlapped the left edge of the Japanese text box (`x=0.2815`). `ocr_norm.is_aligned_icon_glyph` only accepts `kind="text"` with empty `state` and `px >= ecx`, so `'C'` remained in the concatenated tooltip body (`体力消費3C元気の200%分パラメータ上昇`), breaking `instances.matches` on **every** lifted copy (trained and untrained alike).
2. **In-battle growth (`++`) on an untrained copy of a multi-copy trained card:** On T8 (4 lifts) and T12, untrained Copy #2 received an in-battle growth buff (`+20%`), changing its title to `元気な挨拶++` (`marked=True`) and its text to `元気の140%分スコア上昇`. `trained_hand.preview_copy`, `identify()`, and `road.py` previously assumed a `++` marker on a customized card could only belong to the trained copy (`200%` or `>200%`), rejecting `140%` (`120% < 140% < 200%`) even after stripping `'C'`.

### Code Changes

- **`server/gk/agent/trained_hand.py`:**
  - Added `is_tooltip_icon_glyph(el, peers)` delegating first to `ocr_norm.is_aligned_icon_glyph` and additionally stripping 1–2 char single-letter or non-alphanumeric symbol/pictogram `button`/`text` icon badges aligned to the left of (or overlapping the left edge of) a same-row Japanese `text` peer inside the card-preview tooltip body. Digits, `+`/`-` signs, and Japanese text are never stripped.
  - Added `battle_ordinary_growth(name, record, text)` covering all 4 in-battle growth axes (`%分パラメータ上昇`, buff `+N`, flat `パラメータ+N`, reduced `体力消費N`) on the card's base `source_text`, strictly requiring that when `record` edits the same axis the observed value lies strictly between base and trained (e.g. `120 < 140 < 200`), so a battle-grown trained copy can never collide with an ordinary copy.
  - Updated `preview_copy`, `identify`, and added `expected_preview(slot_proof)` so a marked (`++`) battle-grown ordinary copy returns `False` with `evidence={"custom": False, "battle_growth": True}` (requiring two consecutive matching reads in `read_preview` and still running the blank-tail check for `"add"` edits), while unmodified base text under `++` and any genuinely mismatched effect remain strictly fail-closed (`None`).
- **`server/gk/agent/road.py`:**
  - Allowed `training_suffix` (`++`) on pre-play re-verification when `slot_proof.get("custom") or slot_proof.get("battle_growth")`, and verified `read_preview(...) == trained_hand.expected_preview(proof[str(pos)])`.
- **`server/tests/agent/test_trained_hand.py`:**
  - Added synthetic unit/regression tests reproducing Run #13 W18 Attempt 2 lifted `元気な挨拶+` (trained `200%`, untrained `120%`, battle-grown untrained `++` `140%`, battle-grown trained `++` `220%`), negative fail-closed tests (unmarked `140%`, marked unmodified `120%`, lower-than-base `100%`, wrong stamina cost, digit/Japanese button never stripped, `battle_ordinary_growth` boundary rejection), `read_preview`/`expected_preview` 2-read contract tests, and a full replay test over all 9 saved Run #13 W18 Attempt 2 `.lift-*.{json,jpg}` artifacts (`3` trained, `2` ordinary, `4` battle-grown ordinary).

## 4. Verification Results

- **Targeted pytests:**
  - `server/tests/agent/test_trained_hand.py` + `test_training_instances.py` + `test_w14_tall_preview_and_logic_lift.py` + `test_wave16a_lift_and_settle.py` + `test_road.py`: **195 passed** (`37.61s`).
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: verified clean.
  - `git diff --check`: verified clean.

## 5. Next Steps

- Integrate into `main` so future multi-copy trained+untrained decks (including Logic `やる気` finishers with in-battle growth) verify and play cleanly in Midterm/Final exams.
