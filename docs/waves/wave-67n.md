# Wave 67N — Fix `final_retry` bare `"円"` false-block on rival name `高円寺レイ` (Run #26 W18)

## 1. Goal

Root-cause and fix Live Run #26 (`20261229-101534-初-legend-氷渡香名江_メタモルフォーゼ_`, step 52) stopping on W18 Final Exam `exam_ranking` (`2nd`, `282,792 Pt`, `合格`) with `stop_final_retry: unverified retry button or payment` despite showing a valid `あと3回` badge directly above the enabled `再挑戦` button and zero jewel/billing cues.

## 2. Commit SHA

- Branch: `t3/wave-67n-final-retry-verify` (pending commit; pure Python, zero Rust changes).

## 3. Key Changes

- **Root Cause (`server/gk/agent/final_retry.py`):** `BLOCK` contained bare `"円"` as an unconditional substring match in `_has_blocked_text()`. On `/tmp/run26_meta_paused11_scene.json`, the 1st-place rival NPC name **`高円寺レイ`** (`Kōenji Rei`, `396,912 Pt`) contains the kanji `円`, causing `_has_blocked_text()` to return `True`, `_payment()` to return `None`, and `review()` to hold with `stop_final_retry: unverified retry button or payment`. Rust `ProduceGuard.classify()` already uses numeric `<price>円` matching and returned `dangerous=False`.
- **`server/gk/agent/final_retry.py`:**
  - Replaced bare `"円"` in `BLOCK` with currency-context regex `_JPY_PRICE_RE = re.compile(r"(?:[0-9][0-9,]*\s*円|^円$|円(?:/|税込|税抜|相当))")` checked per element inside `_has_blocked_text()` (keeping `"￥"`, `"¥"`, `"ジュエル"`, `"購入"`, `"ショップ"`, `"課金"`, `"あと0回"`, etc. unconditionally blocked; zero hardcoded rival names).
  - Added fail-closed `_attached_remaining_badge(view)` in `_payment(view)` so unmodalized `あと[1-9]回` (`retry_allowance`) is only accepted when the unique badge is spatially attached directly above the unique enabled `再挑戦` button (`_control(view, False)`).
- **`server/gk/agent/review_resume.py`:**
  - Replaced duplicated `any(q in text for q in retry.BLOCK ...)` in `free_dialog()` with DRY `retry._has_blocked_text(labels)`.
- **`server/tests/agent/test_final_retry.py`:**
  - Added `test_wave67n_rival_name_with_yen_kanji_does_not_block_retry_and_prices_stay_blocked` covering the exact `/tmp/run26_meta_paused11_scene.json` positive replay (both synthetic and isolated `tmp_path` Run #26 `review_resume.recover()` → `final_retry.review()` → `final_retry.authorize()`), plus negative fail-closed checks (`あと0回`, missing badge, detached badge, disabled `再挑戦`, jewel/shop/billing/JPY price cues).

## 4. Verification / Replay Results

- **Isolated `tmp_path` Live Run #26 replay (`/tmp/run26_meta_paused11_scene.json` + real Rust `produce_final_retry` 24 deals):**
  - `ProduceGuard.classify(first).dangerous == False`
  - `final_retry._payment(first) == {'currency': 'retry_allowance', 'amount': 1, 'display': 'あと3回'}`
  - `final_retry._control(first, False)` resolves `再挑戦` (`[0.0278, 0.8615, 0.2556, 0.0448]`, `state='secondary'`)
  - `review_resume.recover()` succeeds (`restriction: None`); real Rust 24-deal forecast evaluates `current_evaluation=17919`, `expected_evaluation=18224.5`, `delta=+305.5`, `SE=298.5`, `lower_gain=-279.6` → plans `keep_final` tapping `次` (`[0.50185, 0.88535]`); positive-EV replay plans `retry_final` tapping `再挑戦` and authorizes cleanly (`final_retry.authorize()["decision"] == "allow"`).
- **Targeted pytest:** `server/tests/agent/test_final_retry.py` + `server/tests/agent/test_review_resume.py` (`65 passed, 2 skipped`).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Resume Live Run #26 on W18 `exam_ranking` via the guarded controller after integrating Wave 67N.
