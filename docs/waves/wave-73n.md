# Wave 73N — Fix Dimmed Consult Backdrop on Upgrade Receipt

## Goal

Fix the live pause on Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`, W17 `相談`, immediately after `pay_upgrade 私がスター (100 P)`) where `produce-play` stopped safely on `popup_reward` (`stopped safely: screen=popup_reward had no planned tap 4 times`, steps 144–147, `/tmp/speedrun_paused39.{jpg,json}`, `20261230-222022-初-legend-秦谷美鈴_ENDLESS_DANCE_.jsonl`).

## Commit SHA

- Branch: `t3/wave-73n-upgrade-receipt-popup` (local commit `pending`, not pushed)

## Root Cause

On the post-upgrade receipt overlay (`私がスターを強化しました`) rendered over the dimmed `相談` shop backdrop:

1. Perception classified the background `"カスタマイズ確認"` pill as `kind: "button"`, `state: "dim"` (`fill: [166, 166, 166]`) instead of `kind: "text"`.
2. In `server/gk/agent/produce.py`, `_has_blocked_reward_controls()`'s `_ignore_backdrop_el()` helper only ignored `"カスタマイズ確認"` (and `"Pポイントと交換するものを選んでください"`) when `e.kind == "text"`, while `e.kind == "button" and e.state == "dim"` only whitelisted `("交換する", "削除")`.
3. Consequently, the substring `"確認"` in the dimmed `"カスタマイズ確認"` button tripped `_REWARD_BLOCKED_WORDS`, causing `_is_blocked_reward_view(v)` to return `True`, which suppressed both `upgrade_receipt` tracking and `_reward_line(v, result)` (`planned_tap: None`).

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Updated `_ignore_backdrop_el()` inside `_has_blocked_reward_controls()` (still strictly gated on `_is_dimmed_consult_announcement_backdrop(v)`) to ignore `"カスタマイズ確認"` and `"Pポイントと交換するものを選んでください"` when classified as `kind == "button"` with `state == "dim"` in addition to `kind == "text"`.
  - Non-dim/active buttons (`secondary`/`primary`), real `dialog`s, active `相談` screens, frames without a card-action announcement, and unrelated dimmed blocked controls remain strictly fail-closed.
- **`server/tests/agent/test_reward_transitions.py`:**
  - Added `test_wave73n_dimmed_consult_backdrop_button_upgrade_receipt_replay` (`tmp_path`-isolated `campaign_state.restore()` + exact `paused39` scene replay across both `scout_scene()` and `_scout_live_scene()`, verifying `upgrade_receipt="私がスター"`, `_anchored_tap == True`, `ProduceGuard().check_tap == "allow"`, and dimmed `Pポイントと交換するものを選んでください` button).
  - Added `test_wave73n_dimmed_consult_backdrop_fail_closed_negatives` (7 fail-closed negative cases: `secondary`/`primary` `カスタマイズ確認`, real `dialog`, `secondary` `Pポイントと交換するものを選んでください`, active `相談`, missing announcement, and unrelated dimmed blocked controls `決定`/`キャンセル`/`ジュエル購入`).

## Verification

- Saved-frame replay on `/tmp/speedrun_paused39.{jpg,json}` + `campaign_state.restore()` (`20261230-222022-初-legend-秦谷美鈴_ENDLESS_DANCE_`): `screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "cues": ["を強化しました"], "upgrade_receipt": "私がスター"}`, `planned_tap={"label": "私がスターを強化しました", "point": [0.38705, 0.7714], ...}`, `_anchored_tap == True`, `ProduceGuard().check_tap == "allow"` on both `scout_scene` and `_scout_live_scene`.
- `pytest server/tests/agent/test_reward_transitions.py -k "wave73n or consult"` — passed.
- `pytest server/tests/agent/test_produce_guard.py -k "カスタマイズ確認"` — passed.
- `python3 tools/check_policy_tags.py` — passed.
- `git diff --check` — clean.

## Next Steps

- Parent orchestrator to integrate/cherry-pick `t3/wave-73n-upgrade-receipt-popup`, resume live Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`), and run Critic review before pushing.
