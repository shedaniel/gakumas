# Wave 50A — DRY Cleanup 2B: Deduplicate Python shared helpers (`slot20.py` → `scene.py`, `PLANS`, `runs_dir`, `_edit_distance`)

## 1. Goal

Eliminate duplicated Python helpers and constants across `server/gk/` while preserving all previously public symbol names and leaving `server/gk/agent/training.py` and `server/gk/agent/training_debit.py` untouched.

## 2. Commit SHA

`pending` (recorded in git history on commit; branch `t3/deduplicate-python-helpers`)

## 3. Key Changes

1. **`slot20.py` → `scene.py` element & text helpers (`server/gk/agent/scene.py`, `server/gk/agent/slot20.py`)**
   - Unified `scene.norm(text: str | None) -> str` to apply `fix_ocr(text or "")` + NFKC + whitespace collapse (`\s+`).
   - Added read-only geometry properties (`x0`, `y0`, `w`, `h`, `x1`, `y1`, `cx`, `cy`) and `El.from_xyxy(...)` to `scene.El`, and made `View.parse` tolerate optional `"ts"` and `None` `text`/`state`.
   - Removed duplicate `class E`, `def _n`, and manual `scene["elements"]` parsing from `slot20.py`; routed `els()` and dialog checks through `View.parse(scene)` and `El`, re-exporting `E = El` and `_n = norm` for backwards compatibility.
2. **Canonical `PLANS` & `FREE_PLAN` (`server/gk/config.py`)**
   - Defined `PLANS = ("センス", "ロジック", "アノマリー")` and `FREE_PLAN = "フリー"` once in `gk.config`.
   - Replaced duplicated plan tuples/constants across `inventory.py`, `slot20.py`, `zukan.py`, `produce.py`, `exam/_rust.py`, and `exam/gbench.py`, keeping all existing module-level exports (`inventory.PLANS`, `slot20.PLANS`, `slot20.FREE`, `zukan.PLAN_TYPES`, `gbench.PLANS`).
3. **Canonical `runs_dir(data, *, mkdir=False)` (`server/gk/config.py`)**
   - Consolidated `<data>/produce/runs` path resolution into `gk.config.runs_dir`.
   - Routed `gateway/produceweb.py` (read-only re-export `runs_dir`), `agent/produce.py` (re-export `runs_dir` with `mkdir=True`, plus read-only `_runs_dir` for lookup sites), and 10 other `server/gk/agent/` modules (`campaign_state.py`, `day_reset.py`, `exam_checkpoint.py`, `exam_resume.py`, `final_retry.py`, `final_visit.py`, `review_resume.py`, `supervised.py`, `terminal.py`, `weekly.py`) through `gk.config.runs_dir`.
4. **Canonical `edit_distance` (`server/gk/exam/customs.py`, `server/gk/agent/supply.py`)**
   - Promoted Levenshtein helper in `gk.exam.customs` to `edit_distance` (with `_edit_distance = edit_distance` alias) and replaced the duplicate `_edit_distance` in `gk.agent.supply` with `from gk.exam.customs import edit_distance as _edit_distance`.

## 4. Verification / CRN Results

- Focused pytest suites (`test_slot20.py`, `test_ocr_norm.py`, `test_produce_guard.py`, `test_produce_screen_rust.py`, `test_supply.py`, `test_customs.py`, `test_produce_web.py`): **243 passed, 1 skipped, 0 failed**.
- Extended touched-module sweep (17 test files including `test_inventory.py`, `test_campaign_state.py`, `test_day_reset.py`, `test_final_retry.py`, `test_final_visit.py`, `test_review_resume.py`, `test_weekly_forecasts.py`, `test_gbench.py`): **487 passed, 7 skipped** (only pre-existing failures in untouched `road.py`/`sim.py` test expectations).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.
- Confirmed `server/gk/agent/training.py` and `server/gk/agent/training_debit.py` untouched.

## 5. Next Steps

- Continue remaining DRY cleanup waves or integrate Wave 49D cleanly without conflicts.
