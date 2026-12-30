# Wave 71B: Fix `inventory-memories` aborting on `メモリー` list screen (`「?」`) and support resuming from `メモリー` list screen

## Goal

Fix `inventory-memories` aborting with `unexpected screen during the inventory scrape: 「?」 26/12/23 | ...` on `/tmp/mem_refresh_paused_scene.json` (`メモリー` list screen, `所持数 216/1,000`, scrolled partway down), and ensure `inventory-memories` can cleanly start/resume when the live game is already parked on that scrolled `メモリー` list screen (bouncing cleanly back to re-enter at the top of the list without manual taps or hardcoded coordinates).

## Commit SHA

`pending` (branch `t3/wave-71b-inventory-memories-list-screen`, local commit)

## Root Cause

1. **`mask_chrome()` missed `メモリー変換` when detected as `kind="icon"`:** On `/tmp/mem_refresh_paused_scene.json`, the passive bottom-right `メモリー変換` control was emitted as `{"kind": "icon", "box": [0.763, 0.7844, 0.1852, 0.0771], "text": "メモリー変換"}`, whose vertical centre was `cy = 790.03 px` — 5 px above `CHROME`'s hardcoded pixel box `((380, 530, 795, 850), _CONVERT)`. As a result, `mask_chrome()` failed to mask `メモリー変換`, `ProduceGuard.classify()` flagged `destructive_action` (`メモリー変換`), and `Scraper.read()` aborted after 3 strikes with `unexpected screen during the inventory scrape: 「?」` (`View.parse(raw).name` is `"「?」"` because the `メモリー` list screen has no top-left title bar).
2. **Anchor-derived exit from scrolled `メモリー` list without `back`/`pill` elements:** On `/tmp/mem_refresh_paused_scene.json`, perception emitted the bottom-right `menu` icon (`[0.8704, 0.9292, 0.0704, 0.0396]`) but neither a `back` icon nor a nav-pill `button`. `Scraper.go_home()` previously fell back to a hardcoded `(60, 912)` tap instead of deriving the bottom-left nav-pill home icon from the detected `menu` icon anchor.

## Key Changes

- **`server/gk/agent/scene.py`:** Extracted shared `nav_home_from_menu(menu: El) -> El` (DRY across `contest.py` and `inventory.py`).
- **`server/gk/agent/contest.py`:** Replaced local `_nav_home_from_menu` with `gk.agent.scene.nav_home_from_menu`.
- **`server/gk/agent/inventory.py`:**
  - Added fail-closed `is_memory_list(scene: dict) -> bool` (requires no dialog + both `詳細を見る` and `所持数`), reused by both `mask_chrome()` and `scrape_memories()`.
  - Replaced the hardcoded `((380, 530, 795, 850), _CONVERT)` pixel box in `CHROME` with anchor-derived `_is_memory_list_convert_chrome(e, detail)` gated on `is_memory_list(scene)` (requires `e` right of `詳細を見る`, vertically overlapping `詳細を見る`'s row, `ey >= dy - dh`, and pill/icon height `eh <= dh * 2.0`). Non-list screens, dialogs, and oversized/misaligned overlays remain strictly unmasked and fail closed.
  - Updated `Scraper.go_home()` to derive the nav-pill home icon via `nav_home_from_menu(menu)` when `pill` is absent and `menu` is present (and re-read if neither anchor is detected), removing the hardcoded `(60, 912)` fallback. Starting `scrape_memories` from the scrolled `メモリー` list now cleanly exits via `back` or `menu`-anchored `home` and re-enters via `アイドル → メモリー → メモリー` at the top of the list (`scroll = 0`).
- **`server/tests/agent/fixtures/inventory/memory-list-convert-as-icon.json` & `server/tests/agent/test_inventory.py`:**
  - Saved the exact `/tmp/mem_refresh_paused_scene.json` payload as a fixture and added replay, fail-closed negative tests (dialog open, unrelated `「?」` screen without `詳細を見る`/`所持数`, oversized overlay, blocked tap on `メモリー変換`), and end-to-end `scrape_memories` start-from-`メモリー`-list tests (both via `menu` anchor and via `back` icon).

## Verification

- Direct replay of `/tmp/mem_refresh_paused_scene.json`: `is_memory_list(raw) == True`, raw `ProduceGuard.classify(raw).dangerous == True`, masked `ProduceGuard.classify(mask_chrome(raw)).dangerous == False`.
- `pytest server/tests/agent/test_inventory.py server/tests/agent/test_contest.py`: **72 passed** (50 in `test_inventory.py`, 22 in `test_contest.py`).
- `python3 tools/check_policy_tags.py`: **81 policy IDs match the decision policy**.
- `git diff --check`: clean.

## Next Steps

- Deploy/restart `gk-actions` on the live box (pure Python, no `libgk_py.so` rebuild required) and resume `inventory-memories` (`fill=1`) from the parked `メモリー` list screen.
