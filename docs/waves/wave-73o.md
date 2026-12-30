# Wave 73O — Fix `相談` Bought-Slot Replay on `popup_reward` Resume

## 1. Goal

Root-cause and fix Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`, W17 `相談`) pausing with `step 9: stopped safely: screen=consult had no planned tap 4 times` (`wait_shop`: `unverified exchange preview`, run log `20261230-224300-初-legend-秦谷美鈴_ENDLESS_DANCE_.jsonl`, saved frame `/tmp/speedrun_paused40.{jpg,json}`).

## 2. Commit SHA

- Branch: `t3/wave-73o-consult-exchange-preview`
- Commit: `pending` (`Fix consult bought-slot replay on popup resume`)

## 3. Root Cause & Key Changes

### Root Cause
1. In prior run `20261230-222022`, W17 `相談` confirmed purchase of `リスタート+` (slot `[4, 4]`, step 131 `confirm_exchange`), then upgraded `私がスター` (step 143 `pay_upgrade`) and paused on the upgrade receipt popup (`popup_reward`: `私がスターを強化しました`).
2. When `20261230-224300` resumed directly on `opening == "popup_reward"` (via `campaign_state.DIRECT_SCREENS`), `campaign_state.restore()` called `restore_inventory()` → `clear_consult_visit()`, wiping `consult_bought_slots`, and the direct `popup_reward` branch never called `_replay_consult_bookkeeping(state)`.
3. After step 1 dismissed the receipt popup and returned to `相談`, `consult_bought_slots` was empty (`[]`). When `星屑センセーション+` (`[6, 4]`) was reviewed on step 5, `リスタート+` (`[4, 4]`) was still included in `avail_cards`, ranked #1, and tapped (`select higher ranked verified shop option`). Because slot `[4, 4]` was already `交換済` (sold out), tapping it was inert and left `星屑センセーション+` selected in the preview — causing `cs.selected_name != consult_selected_target` (`unverified exchange preview`) for 4 consecutive steps.
4. On resume from the paused preview frame (`/tmp/speedrun_paused40`), `shop_target.resume_preview()` inspected only the trailing `consult` tap (step 5, inert tap on already-bought `[4, 4]`) instead of skipping confirmed-bought slot taps back to the active selection (step 3, `星屑センセーション` `[6, 4]`).

### Key Changes
- **[server/gk/agent/produce.py](../../server/gk/agent/produce.py)**:
  - Extracted shared DRY helper `consult_confirmed_bought_slots(rows, week)` returning the set of `相談` slots confirmed bought via `confirm_exchange` in the current same-week visit (resetting on `confirm_exit`), and reused it in the existing `confirm_primary` unmark check.
  - Called `_replay_consult_bookkeeping(state)` after `campaign_state.restore()` when resuming directly on `opening == "popup_reward"` (`not restored and opening == "popup_reward"`).
- **[server/gk/agent/shop_target.py](../../server/gk/agent/shop_target.py)**:
  - Updated `resume_preview()` to skip trailing same-week `consult` `buy_card`/`buy_drink` taps whose slot is already in `produce.consult_confirmed_bought_slots(actions[:idx], state.week)` before verifying the active selection via two-frame `selected_stock()`. Unconfirmed slots, post-`confirm_exit` slots, and mismatched previews remain strictly fail-closed.
- **[server/tests/agent/test_shop_journey.py](../../server/tests/agent/test_shop_journey.py)**:
  - Added unit tests for `consult_confirmed_bought_slots()`, `tmp_path`-isolated direct `popup_reward` resume replay, and `resume_preview()` positive + 3 negative fail-closed tests.

## 4. Verification

- **Saved-frame replay (`/tmp/speedrun_paused40.{jpg,json}` + `campaign_state.restore()`):**
  - `shop_target.resume_preview()` restores `consult_bought_slots=[[4, 4]]` and `consult_selected_target=星屑センセーション [6, 4]`.
  - `produce.scout_scene()` returns `best={'kind': 'tap_exchange', 'item_kind': 'buy_card', 'target': '星屑センセーション+', 'slot': [6, 4], 'price': 150}` and `planned_tap={'label': '交換する', 'point': [0.50095, 0.84785], ...}`.
  - `ProduceGuard().check_tap(...)['decision'] == 'allow'`.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_shop_journey.py`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check`

## 5. Next Steps

- Integrate into `origin/main` after Critic review and resume Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`).
