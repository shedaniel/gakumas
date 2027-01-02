# Wave 78M — Fix Contest post-battle return-to-home transition settling

## Goal and commit

Fix `Run.home()` aborting with `no way home from 「6」` during Contest post-battle return-to-Home transitions (observed in `2027-01-02` live `run 2 contest` at `12:31:43` right after tapping `home` at `12:31:39` while Idle Home was fading in). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78m.md`.

## Root cause

1. **Post-battle `no way home from 「6」` (`12:31:39` → `12:31:43`):** After battle 5 completed (`12:31:35.295`), `contest.contest()` called `await r.home()`. `Run.home()` tapped the `home` icon (`12:31:39.430`: `tap 「home」 · leave 「?」`). As Idle Home faded in, the bright top-left `PLv` circular badge (e.g., `PLv 61` at `box=[0.0315, 0.0177, 0.1611, 0.0896]`, inside `View.title`'s `x < 0.45, y < 0.07` top-left band) rendered before `プロデュース` and `ミッション`/`プレゼント` settled (`v.is_home == False`), setting `v.name = "「6」"`. `Run.home()`'s prior `transient_waits` branch only retried on `v.name in ("「?」", "?")` or `(not v.all("button") and len(texts) <= 2)`, so `"6"` as `kind="button"` (or alongside partial Home fade-in HUD elements) bypassed transient waiting and immediately raised `Failed("no way home from 「6」")`.
2. **Observed `スキップ` / `全対戦スキップ` battle-skip loop (`12:29:14`–`12:29:45` across battles 1–5, documented only):** Every battle tapped `スキップ` 2–4 times during the ~15–20 s `コンテスト準備中…` window (intermittent OCR misses on `準備中`), then after the skip started, `box_ticked()` tapped `全対戦スキップ` twice ~5 s apart during the darkened Stage 1 / Stage 2 skip animations (where the dimmed overlay drops HSV `V > 180` orange below `0.05`). Those taps acted as harmless animation speed-ups and all 5 battles completed cleanly; `contest.box_ticked()` was intentionally left untouched here because no saved battle-skip frame was captured and altering checkbox thresholds without frame evidence risks leaving `全対戦スキップ` unticked.

## Key changes

- **Shared fail-closed Home transition helpers (`server/gk/agent/actions.py`):** Added `_is_transient_numeric_hud_text`, `_has_only_transient_title_elements`, `_has_home_transition_forbidden_cue`, `_is_partial_home_chrome`, `_has_only_home_or_hud_buttons`, and `_is_transient_home_transition(v, after_nav_tap=...)`, reusing `_RANKING_PT_FORBIDDEN_CUES`, `_PRODUCE_FINISH_SUMMARY_BLOCKED_BUTTONS`, `_EVENT_PT_PRICE_RE`, `_COMMU_CONFIRM_PREFIXES`, `produce_guard.classify_danger`, and `produce_guard.is_forbidden_tap_label`.
- **Bounded settling & anchor-derived `menu` fallback (`server/gk/agent/actions.py`):** Wired `after_nav_tap` tracking and `_is_transient_home_transition` (`_HOME_TRANSIENT_MAX_WAITS = 5`, `0.8 s` each, zero taps) into `Run.home()`, replaced the legacy hardcoded `(0.08, 0.925, 0.08, 0.046)` `menu` fallback box with `scene.nav_home_from_menu(menu)`, and guarded that fallback against `_is_partial_home_chrome(v)` so fading-in Idle Home never mis-taps the bottom-left `(i)` button. Dialogs, `produce_guard.classify_danger`, prices, spend/confirm/error/maintenance/produce cues, real non-Home titles, and unfamiliar non-dim action buttons all fail closed immediately with zero waits and zero taps.
- **Offline regression tests (`server/tests/agent/test_actions_home.py`, `server/tests/agent/test_contest.py`):** Added 16 hermetic tests covering post-`home`-tap `「6」`/top-bar/partial-Home fade-in settling (with and without `LOADING` / `menu`), direct `「6」` entry, bounded fail-closed abort on persistent stuck `「6」`, immediate fail-closed abort on stuck non-Home screens/buttons and dangerous/jewel/price/purchase/delete/maintenance/confirm modals, anchor-derived `nav_home_from_menu` fallback, and end-to-end `contest()` post-battle return-to-Home replay.
- **Docs (`docs/architecture.md`, `docs/waves/README.md`, `docs/waves/wave-78m.md`):** Updated `Run.home()` transient transition documentation and wave index.

## Verification

- `GK_PY_SO=.../target/release/libgk_py.so GK_DATA=.../data uv run --project server --with pytest pytest -q server/tests/agent/test_actions_home.py server/tests/agent/test_actions_queue.py server/tests/agent/test_contest.py server/tests/agent/test_stuck_screens.py server/tests/agent/test_scene_gating.py server/tests/agent/test_home_announcement.py server/tests/agent/test_day_reset.py server/tests/agent/test_memory_finish.py`: **305 passed, 4 skipped**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check`: clean.

## Next steps

Review and integrate `t3/wave-78m-contest-home-settle` into `main`; capture a saved Contest battle-skip frame in a future wave if trimming the redundant dimmed `全対戦スキップ` taps is desired.
