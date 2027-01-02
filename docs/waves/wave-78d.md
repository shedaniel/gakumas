# Wave 78D — Allow closing tabbed Home お知らせ with passive shop/jewel headline card buttons

## Goal and commit

Fix Wave 76S's `_announcement_close_button()` in `server/gk/agent/actions.py` false-rejecting the verified tabbed Home `お知らせ` sheet (`/tmp/live_paused26.jpg`, `/tmp/live_paused26_scene.json`) when perception classifies the top passive news headline card (`衣装ショップに「大きめリボン」を追加!`, `state="secondary"`) as `kind="button"`. Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78d.md`.

## Root cause

In `/tmp/live_paused26_scene.json`, `_has_announcement_tabs()` verified the authentic `不具合` + `PR` bottom tab bar inside the `お知らせ` dialog above `閉じる`, and `produce_guard.classify_danger()` matched only allowed passive banner cues (`("premium_shop", "ショップ")`, `("jewel_spend", "ジュエル")`). However, unlike `/tmp/live_paused13_scene.json` (where perception classified `衣装ショップに「大きめリボン」を追加!` as `kind="text"`), perception classified the white news headline card (`box=[0.0759, 0.1427, 0.85, 0.0833]`, `state="secondary"`, strictly above the tab bar) as `kind="button"`, tripping the non-close button check on `"ショップ"` in `_RANKING_PT_FORBIDDEN_CUES`.

## Key changes

- **Anchor-relative tab-bar top and passive headline-card predicate (`server/gk/agent/actions.py`):** Replaced `_has_announcement_tabs` with `_announcement_tabs_top(v, d, close) -> float | None` and added `_is_tabbed_announcement_headline_card(b, d, tabs_top, bt)` plus shared `_has_non_bare_jewel_cue(text)`. Strictly ONLY when `tabs_top is not None` (`不具合` + `PR` verified inside `d` above `close`), full-width (`b.w >= d.w * 0.75`, centered inside `d`) non-`primary` passive news headline cards strictly inside `d` above `tabs_top` (`d.y0 < b.y0` and `b.y1 < tabs_top`) without bare/navigation CTA labels (`ショップ`/`ジュエル`/`…へ`), currency/price cues (`¥`/`￥`/`$`/`円`/`価格`/`JPY`/`USD`), action/confirm verbs (`購入`/`交換`/`引く`/`決定`/`実行`/`消費`/`はい`/`OK`/`確認`/`使用`/`使う`/`回復`), or non-bare jewel cues (`無償`/`有償`/`石`/`スタージュエル`) are exempt from failing solely on passive `ショップ` / `ジュエル` announcement titles. Still ONLY ever returns the bottom `閉じる` (`× 閉じる`) button, uses zero hardcoded coordinates, and leaves `ProduceGuard` completely untouched.
- **Hermetic regression tests (`server/tests/agent/test_home_announcement.py`):** Added offline replay of `/tmp/live_paused26_scene.json` (`閉じる` and `× 閉じる`, verifying `ProduceGuard` still blocks), saved-file replay test, passive tabbed `ジュエル` headline-card positive test, 7 fail-closed geometry/state tests (`primary`, overlapping/below tab bar, header top, narrow, side-aligned, outside dialog), 28 fail-closed price/currency/action/non-bare-jewel/CTA-label tests, and 6 missing/misplaced tab-anchor tests.
- **Docs (`docs/architecture.md`, `docs/waves/README.md`, `docs/waves/wave-78d.md`):** Updated Home announcements specification and wave index.

## Verification

- Offline replay of `/tmp/live_paused26_scene.json` and `/tmp/live_paused13_scene.json`: both return exact `El(kind='button', box=(0.3222, 0.875, 0.3556, 0.0625), text='閉じる', state='secondary')` while `ProduceGuard` remains fail-closed.
- `pytest -q server/tests/agent/test_home_announcement.py server/tests/agent/test_actions_home.py`: **138 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate `t3/wave-78d-news-headline-card-close` to `main` after review and resume the guarded live run.
