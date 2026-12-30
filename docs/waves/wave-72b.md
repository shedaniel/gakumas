# Wave 72B — Fix `follow-friends` OCR normalization for icon-prefixed `只 フォロ-` on Profile screen

## Goal
Fix `follow-friends` timing out on the Producer `プロフィール` screen (`/tmp/follow_friends_paused2.{jpg,json}`, `waited 10 s for search result for AP7ZZNLC, saw 「8プロフィール」`) when PP-OCR emits leading icon noise and an ASCII hyphen (`"只 フォロ-"`) on the orange `フォロー` button, and verify clean startup when already parked on that `プロフィール` screen.

## Commit SHA
Pending commit on `t3/wave-72b-follow-friends-ocr`.

## Root Cause
- On the live Producer `プロフィール` screen after searching `AP7ZZNLC` (`/tmp/follow_friends_paused2_scene.json`), PP-OCR emitted `"只 フォロ-"` (`kind="button"`, `state="primary"`, `box=[0.7074, 0.4083, 0.2556, 0.0458]`) because the two-person silhouette icon inside the pill was read as `"只"` and the prolonged sound mark `ー` was read as ASCII `"-"`.
- `_norm_follow_label()` in `server/gk/agent/friends.py` normalized `"-"` to `"ー"` (`"只フォロー"`), which did not match exact `_FOLLOW_BUTTON_LABELS` (`{"フォロー", "フォローする"}`), leaving `_classify_search_result()` stuck in `("pending", None)` until the 10 s timeout.
- `_is_profile_screen()` also used `norm(e.text)` directly rather than `_norm_follow_label(e.text)`, so dash-lookalike headers (`8プロフィ-ル` / `8プロフィ一ル`) would not normalize to `プロフィール`.

## Key Changes
- **`server/gk/agent/friends.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or names):
  - Added DRY fail-closed `_is_icon_noise_prefix()` and `_canonical_follow_button_label()` normalizing dash lookalikes (`[-−ー－―—一]` → `ー`) and plausible 1–2 char leading icon noise (such as `只`, `8`, `✓`) before exact canonical follow labels (`相互フォロー`, `フォロー解除`, `フォロー中`, `フォローする`, `フォロー`), while strictly rejecting forbidden cues (`ブロック`, `プロック`, `通報`, `削除`), negation prefixes (`未`/`非`/`不`/`無`/`反`/`逆`/`被`/`再`), kana prefixes, and arbitrary 2-kanji words.
  - Wired `_canonical_follow_button_label()` into `_classify_search_result()`, `_find_follow_confirm_button()`, and `_is_follow_done()`, so `"只 フォロ-"` / `"只 フォロ一"` are recognized as `followable`, while `"只 フォロー中"` / `"只 フォロ-中"` / `"只 フォロー解除"` / `"只 フォロ-解除"` / `"只 相互フォロ-"` are classified as `already_followed` / follow-done and never tapped.
  - Updated `_is_profile_screen()` to normalize headers with `_norm_follow_label()`, and updated `_is_follow_confirm_modal()` to scope `_FORBIDDEN_MODAL_CUES` (including `プロック` and `通報`) to the modal when a dialog is open.
- **`server/tests/agent/test_friends.py`**:
  - Added unit tests for `_canonical_follow_button_label()` (14 positive + 19 fail-closed negative cases), live `/tmp/follow_friends_paused2_scene.json` replay + dash-lookalike Profile header tests + fail-closed negative tests (`フォロー解除`, `フォロー中`, `ブロック`, `通報`, unrelated screens, forbidden modals), and an end-to-end 3-ID flow starting directly from the parked `プロフィール` screen (`back` → `フレンド` → `QID検索` → follow/already-followed for all 3 IDs).

## Verification / CRN Results
- `pytest server/tests/agent/test_friends.py -q`: `115 passed in 0.75s` (including direct disk replay of `/tmp/follow_friends_paused2_scene.json`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
Deploy to live `gk-actions` and invoke `follow-friends` (`ids="AP7ZZNLC,LSU36XWQ,N6UVFTEA"`) directly from the parked `プロフィール` screen.
