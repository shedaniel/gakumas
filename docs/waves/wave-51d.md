# Wave 51D — Guarded `データダウンロード` Confirmation (`決定`) & Download-Wait Handling (`day_reset.py`)

## 1. Goal

Handle the Dec 26 day-reset `データダウンロード` patch confirmation dialog (`ゲームデータのダウンロードを行います`, `1.54 GB`, `×キャンセル` / `決定`) cleanly and fail-closed in `server/gk/agent/day_reset.py` and `server/gk/agent/actions.py`, while ensuring `day_reset.recover()` does not time out prematurely during multi-GB `データダウンロード中` / `セットアップ中` patch downloads.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/guard-download-confirmation`).

## 3. Key Changes

- **`server/gk/agent/day_reset.py`:**
  - Added `_DOWNLOAD_SIZE_RE` (`\d+(?:\.\d+)?(?:MB|GB)`), `_DATA_DOWNLOAD_BLOCKED` (derived from `_RETURN_TO_TITLE_BLOCKED` excluding `"決定"`), `_data_download_confirm_button(v, guard=None)`, and public `is_data_download_prompt(v, guard=None) -> bool`:
    - Strictly requires `not guard.classify(v).dangerous` and zero tokens from `_DATA_DOWNLOAD_BLOCKED` (no spend, jewel, purchase, gacha, delete, retire, shop, AP recovery, or currency symbols).
    - Strictly requires `"データダウンロード"` (rejecting active `"データダウンロード中"` / `"ダウンロード中"`), a body cue (`"ゲームデータのダウンロード"`, `"ダウンロードを行います"`, or `MB`/`GB` size), a unique non-dim `"決定"` button, and zero other elements containing `"決定"`.
    - Zero hardcoded coordinates.
  - Wired `step(v)` to return `("data_download", confirm_button)` and updated `can_resume_entry()` / `recover()` entry guards (`home_only` and midrun/final rollover) to accept `data_download`.
  - Updated `recover()` to:
    - Confirm `data_download` via `p.guarded_tap(..., allow_unknown_dialog=(label == "data_download"))` with bounded retry (`download_taps < 2`, 4 s cooldown).
    - Extend `deadline` while active `ダウンロード` / `セットアップ` screens are shown (`min(started_mono + 1200.0, max(deadline, now + 180.0))`), pause the 300-iteration non-download counter during active downloads, and poll at `_DOWNLOAD_POLL_SLEEP_S = 2.0` s, with a hard `_DOWNLOAD_MAX_CAP_S = 1200.0` s (20 min) safety cap so a stalled download never hangs forever.
- **`server/gk/agent/actions.py`:**
  - Updated `Run.home()` to route `day_reset.is_data_download_prompt(v)` into `day_reset.recover()` BEFORE `close_dialog(v)` so `go_home()` and `contest` never tap `×キャンセル` or fail when `データダウンロード` appears on Title → Home.
- **`server/tests/agent/test_day_reset.py`:**
  - Added `test_data_download_prompt_dec26_positive_and_fail_closed` (positive Dec 26 1.54 GB scene with and without `dialog` frame, plus fail-closed checks on `ジュエル`/`購入`/`削除`/`消費`/`ガシャ`/`ショップ`/`AP回復`/`課金`/`100円`/`¥500`, active `データダウンロード中`, dim `決定`, and missing body cue).
  - Added `test_data_download_recover_waits_past_180s_and_home_invokes_recover` (verifying `day_reset.recover()` across 320 `データダウンロード中` frames / >600 s simulated time → Home, 1200 s safety-cap abort on stalled download, and `Run.home()` routing `データダウンロード` through `day_reset.recover()` without tapping `×キャンセル`).

## 4. Verification Results

- **Read-only replay (`/tmp/dec26_contest_scene.json`):**
  - `guard.classify(view).dangerous == False`
  - `day_reset.is_data_download_prompt(view) == True`
  - `day_reset.step(view) == ("data_download", El("button", ..., "決定", "primary"))` at centre `(0.6972, 0.90625)`
  - `guard.check_tap(view, "決定", "confirm guarded data download")["decision"] == "allow"`
- **Targeted pytest:**
  - `server/tests/agent/test_day_reset.py`: **15 passed, 4 skipped** (`26.92s`).
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## 5. Next Steps

- Integrate into main and resume guarded `go_home` / `contest` on the live Dec 26 patch dialog so the 1.54 GB download completes cleanly.
