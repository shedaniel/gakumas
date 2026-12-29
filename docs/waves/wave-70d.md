# Wave 70D — Fix `upgrade_pick` Missing Deck Copy & Card-Change Reveal Race (Run #28)

## Goal

Unblock Live Run #28 (`20261229-183822-初-legend-氷渡香名江_メタモルフォーゼ_`, W2 step 100), which paused with `stopped safely: screen=upgrade_pick had no planned tap 4 times` (`wait_upgrade: missing deck copy for 大声援`), and fix the underlying W2 card-change tracking bug that dropped `大声援` from `state.deck` (pure Python, zero Rust changes, zero hardcoded pixel coordinates or card/idol names).

## Commit SHA

- `pending` (branch `t3/wave-70d-upgrade-pick-missing-copy`)

## Root Cause

1. **Card-change reveal race (`popup_reward` at Run #28 step 80 → 82):**
   - Step 80 confirmed `change_pick` (`confirm_change` on `パフォーマンスの基本`), setting `state.pending_change = ("パフォーマンスの基本", "receipt", ts, tuple(state.deck))`.
   - Step 82 captured a mid-flip `popup_reward` frame (`cues=["card_popup"]`, `acquired_card="パフォーマンスの基本"`) before the `にチェンジ` announcement appeared.
   - Because `has_change_announcement` was `False`, `produce.py` skipped `card_change.receipt`, fell through to `_apply_card_popup_grant()` (appending a 3rd duplicate `パフォーマンスの基本` and invalidating `pending_change`), and tapped to dismiss the popup before `大声援` was revealed or recorded.
2. **Unreconciled `upgrade_pick` terminal evaluation & unfiltered tiles (`produce.py`):**
   - `upgrade_pick` computed `eval_cfg = _picker_eval_state_cfg(st, up.candidates)` for the non-terminal path, but passed raw `st` (with un-reconciled `st.deck`) to `terminal.deck_actions(...)`, which raised `ValueError("missing deck copy for 大声援")`.
   - `upgrade_pick` also failed to exclude off-plan icon misreads (e.g., `挨拶の基本` [アノマリー] misread from dimmed `眠気`) and already-upgraded `+` cards in `st.deck` whose grid tiles emit base names (`軽い足取り`, `奥義、受け流し！`, `一発勝負`) without `state="dim"`.

## Key Changes

- **`server/gk/agent/card_change.py`:**
  - Added `pending_receipt_source(state, view) -> str | None` delegating to `_source(state, view, "receipt")` (DRY single source of truth for active `confirm_change` receipt validity).
- **`server/gk/agent/produce.py`:**
  - **Card-change reveal wait:** In `popup_reward`, when `has_change_announcement` is `False` but `st.pending_change` is active on a `card_popup` with `card_change.pending_receipt_source(st, v) is not None`, return `wait_change` (`planned_tap=None`) instead of granting a duplicate card and dismissing the mid-flip reveal.
  - **DRY plan-legal tile filter:** Extracted `_filter_plan_legal_candidates(candidates, plan, db, *, require_known=False)` and reused it in both `delete_pick` and `upgrade_pick` (recording rejected tiles in `parsed["incompatible_tiles"]`).
  - **Fail-closed `upgrade_pick` reconciliation:** Filtered `up.candidates` to known, plan-legal cards before `_picker_eval_state_cfg`, restricted `upgradeable` to un-upgraded cards present in `eval_cfg["deck"]` (excluding already-upgraded `+` copies without mutating `st.deck`), and evaluated `terminal.deck_actions` on a temporary `eval_state` copy (matching `training`'s existing pattern).
  - **Post-confirm deck reconciliation:** On guarded `confirm_upgrade`, if `state.upgrade_card` returns `False` because the base card was missing from `state.deck`, reconcile the verified plan-legal `base+` card via `state.add_card` when absent.
- **`server/tests/agent/test_produce.py`:**
  - Added positive + fail-closed negative tests covering Run #28 `upgrade_pick` reconciliation & off-plan filtering, fail-closed rejection of off-plan/unknown/already-upgraded tiles, and mid-flip `pending_change` wait → verified `にチェンジ` receipt application.

## Verification / Replay Results

- **Isolated Run #28 saved-frame replay** (`/tmp/run28_meta_paused4_scene.json` + `20261229-183822-初-legend-氷渡香名江_メタモルフォーゼ_.json` copied into `TemporaryDirectory`):
  - `screen="upgrade_pick"`, `incompatible_tiles=["挨拶の基本"]`
  - Ranked all 8 verified un-upgraded cards (`深呼吸` #1 at `18,506.8`, `delta=+2,446.0`; `大声援` cleanly included at `16,719.8`), excluding already-upgraded `軽い足取り+` / `奥義、受け流し！+` / `一発勝負+` and off-plan `挨拶の基本`.
  - Planned anchored tile tap `深呼吸` at `[0.3991, 0.70575]`, `_anchored_tap == True`, `ProduceGuard.check_tap == "allow"`.
- **Unit tests & lint:** targeted pytest (`test_produce.py -k "wave70d or upgrade_pick"`, `test_change_receipt.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Resume Live Run #28 via the guarded controller and run full test suite + Critic review before pushing.
