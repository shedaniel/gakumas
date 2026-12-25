# Wave 50D: Fix `final_retry._payment` `"体力不足"` false block & `road.py` impossible `98.84` multiplier OCR resync (Run #13 W18 Final)

## 1. Goal

Fix two Run #13 W18 Final Exam (`花海佑芽【The Rolling Riceball】`) bugs:

1. **False `"不足"` payment block on `exam_ranking` (`不合格`)**: Asari-sensei's stamina advice bubble (`"体力不足になってしまったみたいですね 体力配分に気をつけてみましょう"`) matched `"不足"` in `final_retry.BLOCK`, causing `_payment(view)` to return `None` and stall on `"unverified retry button or payment"` despite a visible `再挑戦` button and `本日あと1回無料` badge.
2. **Impossible `vi = 98.84` multiplier sticky in battle setup & HUD sync**: At W18 Final setup, the Visual multiplier (`884%`) was OCR-misread as `9884%` (`98.84`). Live battle HUD reads on T6, T7, and T10 cleanly read `vi ×8.84`, but `road.py` rejected them via `plausible(8.84, 98.84)` and kept `98.84`, causing a `-180,090 Pt` mirror over-valuation on `vi` turns and also blocking archived retry resume (`review_resume.archived_review`) against the recorded `884` HUD plays.

## 2. Commit SHA

`pending` (recorded in git history on `t3/fix-retry-multiplier-ocr`)

## 3. Key Changes

- **`server/gk/agent/final_retry.py` (`_has_blocked_text`, `_payment`, `_unmodalized_paid_retry`)**:
  - Added `_has_blocked_text(labels)` that strips `"体力不足"` per element (`"".join(t.replace("体力不足", "") for t in labels)`) before checking `BLOCK`, eliminating the false block on stamina advice while keeping every genuine shortage/currency guard (`ジュエル不足`, `再挑戦回数不足`, `チケット不足`, `コイン不足`, lone `不足`, `本日あと1回無料` / zero-jewel checks) strictly fail-closed.
- **`server/gk/agent/road.py` (`MIN_SANE_MULT`, `MAX_SANE_MULT`, `_sane_mult`, `sanitize_setup_mults`, `reconcile_hud_mult`)**:
  - Bounded sane multipliers to `[0.5, 50.0]` (covering Produce lessons/exams and high Road stages up to `46.98×`, while rejecting stray-digit OCR reads like `98.84` / `98.65`).
  - Added `sanitize_setup_mults(known, spec_mults)` at battle setup: repairs impossible or spec-divergent schedule multipliers by stripping a stray leading OCR digit (`9884% → 884% = 8.84`, corroborated against `battle_spec["mults"]` when present), falls back to `spec_mults` if irreparable, or drops the bogus entry so `stage_turns` / live HUD can fill it.
  - Added `reconcile_hud_mult(read, stored, kind)` for live HUD sync: rejects non-sane HUD reads (`98.84`), unconditionally adopts a sane HUD read (`8.84`) whenever `stored` is missing or non-sane (`98.84`, `<= 0`), and retains `stage.plausible(read, stored)` (`±20%`) when both are sane.
- **`server/gk/agent/review_resume.py` (`archived_review`)**:
  - When resuming a parked archived W18 Final whose pre-fix opening config stored an impossible multiplier (`not _sane_mult(v)`, e.g. Run #13's `vi=98.84`), sanitizes `cfg["mults"]` / `current["mults"]` via `road.sanitize_setup_mults(..., saved["last_battle_spec"]["mults"])` before `_verified_final_schedule`, which still strictly verifies every played turn's live HUD multiplier (`884`) against the repaired value.
- **Regression tests**:
  - `server/tests/agent/test_final_retry.py`: added `test_stamina_advice_text_does_not_block_free_retry_and_real_shortage_still_blocks` (Run #13 `不合格` + `体力不足` + `本日あと1回無料` positive, `あと3回` keep-only positive, `ジュエル不足`/`再挑戦回数不足`/`チケット不足`/`コイン不足`/`不足` fail-closed negative, and Run #13 archived resume + `authorize` check).
  - `server/tests/agent/test_road.py`: added `test_multiplier_sanity_repairs_setup_and_adopts_sane_hud_over_impossible_stored` (setup repair with/without `spec_mults`, Road S26 `46.98` preservation, irreparable fallback/drop, HUD `98.84 → 8.84` resync, absurd HUD `98.84` / stray `18.84` rejection, and normal jitter acceptance).

## 4. Verification / CRN Results

- **Run #13 W18 read-only replay** (`/tmp/run13_ume_finish_scene.json` + `/media/gakumas/data/produce/runs/20261225-162016-初-legend-花海佑芽_The_Rolling_Riceball_.json`):
  - `final_retry._payment(view)` → `{'currency': 'free', 'amount': 0, 'display': '本日あと1回無料'}` (`_control` → `再挑戦`).
  - `review_resume.recover` repaired `mults` to `{'vo': 8.33, 'da': 10.97, 'vi': 8.84}` and verified the full 13-turn trace.
  - Real 24-deal Rust `final_retry.review` (`POLICY[RETRY-01]`/`POLICY[RETRY-03]`) evaluated cleanly (`keep: limiting recorded turns / observed opponents, mean gain -82.4, SE 78.3, lower net gain -235.9 · SS+ 0% · SSS 0% · worse 58%–62%`) → `recommendation={'action': 'keep_final', ...}`, `planned_tap={'label': '次', 'point': [0.5009, 0.88535], ...}`, `ProduceGuard.check_tap` → `allow` (and positive-EV retry authorizes `再挑戦` with `payment.amount == 0`).
- **Targeted pytest** (`server/tests/agent/test_final_retry.py`, `server/tests/agent/test_road.py`): `195 passed, 2 skipped in 36.41s`.
- **Policy tags & diff check**: `python3 tools/check_policy_tags.py` clean, `git diff --check` clean.

## 5. Next Steps

- Integrate into main and resume Run #13 through the guarded live controller.
