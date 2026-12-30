# Wave 72C — Allow truncated `"フォロ"` OCR on primary Profile follow button

## Goal
Fix `follow-friends` timing out on the Producer `プロフィール` screen (`/tmp/follow_friends_paused3.{jpg,json}`, `waited 10 s for search result for N6UVFTEA, saw 「プロフィール」`) when PP-OCR drops the trailing `ー` and emits `"フォロ"` on the primary orange `フォロー` button.

## Commit SHA
Pending commit on `t3/wave-72c-follow-truncated-ocr`.

## Root Cause
- On `/tmp/follow_friends_paused3_scene.json` (`プロフィール`, `PID N6UVFTEA`), PP-OCR emitted `"フォロ"` (`kind="button"`, `state="primary"`, `box=[0.7074, 0.4083, 0.2556, 0.0458]`), dropping the trailing prolonged-sound mark `ー`.
- `_canonical_follow_button_label()` in `server/gk/agent/friends.py` strictly required full `_CANONICAL_FOLLOW_LABELS` (`フォロー`, `フォローする`, etc.) so secondary/dim tabs like the Friends list `"フォロ"` tab are never misclassified as followable; consequently `_classify_search_result()` returned `("pending", None)` until the 10 s timeout.

## Key Changes
- **`server/gk/agent/friends.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or names):
  - Extended `_canonical_follow_button_label()` with an opt-in `allow_truncated: bool = False` flag that maps truncated `"フォロ"` (with optional `_is_icon_noise_prefix`) to `"フォロー"` while preserving all forbidden-cue (`ブロック`/`プロック`/`通報`/`削除`) and prefix-denylist rejections, and keeping default `allow_truncated=False` unchanged.
  - Wired `allow_truncated=(on_profile and e.kind == "button" and e.state == "primary")` inside `_classify_search_result()` (caching `on_profile = _is_profile_screen(v)`), strictly restricting truncated `"フォロ"` matching to `kind == "button"` and `state == "primary"` on verified dialog-free `プロフィール` screens (never on `secondary`/`dim`/non-primary buttons, `text` elements, non-profile screens, or modals).
- **`server/tests/agent/test_friends.py`**:
  - Added `/tmp/follow_friends_paused3_scene.json` disk + fixture replay (`followable`, `フォロ @ [0.7074, 0.4083, 0.2556, 0.0458]`, direct `follow_friends` replay from the parked `プロフィール` screen), icon-prefixed `"只 フォロ"` check, and 15+ fail-closed negative tests covering `secondary`/`dim`/empty-state buttons, `text` elements, denylisted/forbidden prefixes, non-profile screens, Friends list bottom `"フォロ"` tab, open dialogs, and confirm modals.

## Verification / CRN Results
- `pytest server/tests/agent/test_friends.py -q`: `132 passed in 1.50s` (including direct disk replay of `/tmp/follow_friends_paused3_scene.json`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
Deploy to live `gk-actions` and resume `follow-friends` for `N6UVFTEA` directly from the parked `プロフィール` screen.
