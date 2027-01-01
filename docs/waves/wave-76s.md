# Wave 76S — Allow closing tabbed Home お知らせ with jewel/shop promo banners

## Goal and commit

Fix `_announcement_close_button()` in `server/gk/agent/actions.py` refusing to tap `× 閉じる` on the verified Home `お知らせ` sheet (`/tmp/live_paused13.jpg`, `/tmp/live_paused13_scene.json`) when promotional news banners inside the sheet passively mention `ジュエル` or `ショップ`. Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76s.md`.

## Root cause

During run 2 Home recovery, the live `お知らせ` sheet (`お知らせ` / `不具合` / `PR` tabs, single bottom `× 閉じる` button) displayed two New Year's news cards:
- `衣装ショップに「大きめリボン」を追加!` (triggered `produce_guard.classify_danger` `("premium_shop", "ショップ")` and `_RANKING_PT_FORBIDDEN_CUES` `"ショップ"`)
- `プレミアムミッションパス` / `最大でジュエル` / `5.000個` (triggered `produce_guard.classify_danger` `("jewel_spend", "ジュエル")`, `ap_drink._has_jewel_cue(joined)`, and `_RANKING_PT_FORBIDDEN_CUES` `"ジュエル"`)

Because Wave 76A's `_announcement_close_button()` only tolerated literal `("gacha", "ガシャ")`, `Run.close_dialog()` aborted with `refusing to dismiss unverified お知らせ dialog`.

## Key changes

- **Anchor-relative `お知らせ` tab-bar verification (`server/gk/agent/actions.py`):** Added `_has_announcement_tabs(v, d, close)` verifying exact `不具合` and `PR` tab labels aligned horizontally (`abs(bug.cy - pr.cy) <= d.h * 0.06`, `bug.cx < pr.cx`) inside `d`'s lower half strictly above `close.y0` (zero hardcoded pixel coordinates).
- **Strictly fail-closed passive-banner handling (`server/gk/agent/actions.py`):** In `_announcement_close_button()`, when `_has_announcement_tabs()` is true, allow ONLY passive non-button `("jewel_spend", "ジュエル")` and `("premium_shop", "ショップ")` banner text alongside `("gacha", "ガシャ")`. Any non-close `button` carrying spend/confirm/purchase/exchange/yes/gasha-action/shop/jewel/use/recover/price cues (only exact bare `ガシャ` category pill tolerated), any real-currency price (`¥`/`￥`/`$`/`円`/`JPY`/`USD`), `価格`, non-bare jewel cues (`無償`/`有償`/`石`), spend/confirm/billing/error text, missing/misplaced tab anchors, or non-`お知らせ` modals still return `None`. `ProduceGuard` remains completely untouched.
- **Hermetic regression tests (`server/tests/agent/test_home_announcement.py`):** Added offline replay of `/tmp/live_paused13_scene.json` (`閉じる` and `× 閉じる`, verifying `ProduceGuard` still blocks), tabbed `ガシャ` pill compatibility, 24 actionable-button fail-closed cases, 18 spend/price/confirm-text fail-closed cases, 6 missing/misplaced tab-anchor fail-closed cases, and 4 real purchase/jewel confirmation modal cases.
- **Docs (`docs/architecture.md`, `docs/waves/README.md`, `docs/waves/wave-76s.md`):** Updated Home announcements specification and wave index.

## Verification

- Offline replay of `/tmp/live_paused13_scene.json` and `/tmp/speedrun_paused62_scene.json`: both return exact `El(kind='button', box=(0.3222, 0.875, 0.3556, 0.0625), text='閉じる', state='secondary')`.
- `pytest -q server/tests/agent/test_home_announcement.py`: **56 passed**.
- `pytest -q server/tests/agent/test_home_announcement.py server/tests/agent/test_actions_home.py server/tests/agent/test_day_reset.py server/tests/agent/test_produce_guard.py`: **310 passed, 4 skipped**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main`, restart `gk-actions` if required by the orchestrator, and resume the guarded live run from Home.
