# Wave 60B: Reuse `_COMM_ERROR_HEADER_RE` in `day_reset.interruption()` & DRY title-redirect recovery across `Run.home()`, `contest`, and `inventory`

## 1. Goal

Fix the live `inventory-memories` failure (`a dialog on the way home: dialog 「通信エラ」` on `/tmp/inv_comm_err_scene.json`) without introducing tech debt:

1. Reuse `_COMM_ERROR_HEADER_RE` in `day_reset.interruption()` so `通信エラ` (missing trailing `ー`) token-expiry modals are recognized with strict fail-closed guards.
2. Extract shared guarded helpers (`day_reset.is_title_redirect()` and `day_reset.recover_to_home()`) and wire them cleanly across `actions.Run.home()`, `contest.py`, and `inventory.Scraper.go_home()` with zero duplicated predicate/recovery logic.

## 2. Commit SHA

`pending` (branch `t3/fix-title-recovery`)

## 3. Key Changes

- [`server/gk/agent/day_reset.py`](../../server/gk/agent/day_reset.py):
  - Replaced the ad-hoc `re.search(r"通信エラ(?:ー|[-−―ｰ─—])", joined)` in `interruption()` with `_COMM_ERROR_HEADER_RE.search(joined)`.
  - Tightened the token-expiry branch in `interruption()` to check `_RETURN_TO_TITLE_BLOCKED` (case-folded) and reject any `primary` button or `キャンセル`/`いいえ` button (matching `is_session_auth_error()` and `is_data_update_redirect()`).
  - Extracted shared `is_title_redirect(v)` and `recover_to_home(r, view, *, guard=None)` helpers for guarded return-to-title / Title Screen / data-download recovery back to Home.
- [`server/gk/agent/actions.py`](../../server/gk/agent/actions.py):
  - Simplified `Run.home()` to delegate title-redirect recovery to `day_reset.is_title_redirect(v)` and `day_reset.recover_to_home(self, v)`, removing the inline recovery wrapper, unused `SimpleNamespace` import, and now-unreachable duplicate `if day_reset.is_title(v):` fallback block.
- [`server/gk/agent/contest.py`](../../server/gk/agent/contest.py):
  - Replaced the duplicated `_is_title_redirect()` implementation with `_is_title_redirect = day_reset.is_title_redirect`.
- [`server/gk/agent/inventory.py`](../../server/gk/agent/inventory.py):
  - Wired `day_reset.is_title_redirect(v)` + `day_reset.recover_to_home(self.r, v, guard=self.guard)` into `Scraper.go_home()` so `inventory-supports` / `inventory-memories` recover from guarded return-to-title modals instead of failing with `a dialog on the way home: dialog 「通信エラ」`.
- [`server/tests/agent/test_day_reset.py`](../../server/tests/agent/test_day_reset.py):
  - Added `test_wave60b_comm_error_no_prolonged_mark_home_and_inventory_recovery` covering `/tmp/inv_comm_err_scene.json` (`通信エラ`, `X タイトルヘ`), end-to-end `Run.home()` and `inventory.Scraper.go_home()` recovery, and fail-closed negative cases (`メンテナンス`, spend/jewel/gacha/delete/billing cues, primary/cancel buttons, unknown `通信エラ`).

## 4. Verification / CRN Results

- **Read-only live replay (`/tmp/inv_comm_err_scene.json`):** `day_reset.interruption(v)` returned `El(kind='button', text='X タイトルヘ', state='secondary')`; `is_return_to_title_dialog(v) == True`; `is_title_redirect(v) == True`; `ProduceGuard().check_tap(...) == "allow"`.
- **Targeted pytest:** `tests/agent/test_day_reset.py tests/agent/test_contest.py tests/agent/test_actions_queue.py tests/agent/test_inventory_reentry.py` — `53 passed, 4 skipped`.
- **Policy tags & diff check:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.
- Pure Python change; zero Rust changes, zero hardcoded coordinates, zero live game interaction.

## 5. Next Steps

- Critic review and merge/push to `origin/main` by the orchestrator, then re-run `inventory-memories`.
