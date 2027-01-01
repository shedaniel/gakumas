# Wave 76W — Fix W17 `相談` post-purchase skill-card reveal (`card_popup`) dismissal

## Goal and commit

Fix `stopped safely: screen=popup_reward had no planned tap 4 times` on the W17 `相談` post-purchase skill-card reveal overlay (`冒険心+`, `button: "+ 冒険心+"`, `tile: "冒険心"`, `text: "冒険心+"`) pausing **葛城リーリヤ【白線】** right before W18 Final (`20270101-043601-初-legend-葛城リーリヤ_白線_`, steps 271–274, `/tmp/live_paused16.jpg`, `/tmp/live_paused16_scene.json`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76w.md`.

## Root cause

After step 269 confirmed the W17 `相談` `buy_card` exchange (`confirm_exchange`, `item_kind="buy_card"`, `target="冒険心+"`, `slot=[8, 4]`, `price=110`) and step 270 waited on `wait_shop_transition` (`p_points=595`), steps 271–274 displayed the translucent golden `冒険心+` acquisition reveal over the `相談` shop backdrop:
- Rust `inspect_produce_screen` classified the overlay directly as `popup_reward` with `cues=("card_popup",)`, `acquired_card="冒険心+"`, and `danger.in_consult_shop=True`.
- `produce._consult_card_receipt_layout(view)` and `produce._consult_purchase_receipt(view, state)` already matched the overlay cleanly (`("+ 冒険心+", "冒険心+", "buy_card")`), but:
  1. `produce.inspect_produce_screen` only promoted `event_choice` and shadowed `pitem_popup` overlays over `in_consult_shop` to `consult (card_receipt)`, skipping `popup_reward (card_popup)`.
  2. `produce.scout_scene` only checked `_consult_purchase_receipt_result` for `consult`, `event_choice`, and `unknown`, falling through to `PopupRewardHandler.plan()`.
  3. Inside `PopupRewardHandler.plan()`:
     - `_is_buy_card_receipt("冒険心+")` returned `False` because step 270 had `screen="consult"` with `action="wait_shop_transition"` (`planned_tap=None`), which was not skipped before reaching step 269 (`confirm_exchange`).
     - `_reward_line()` returned `None` because the translucent `相談` backdrop exposed 5 tiles (`len(_popup_tiles) == 5 > 1`) and the top preview panel rendered `text: "カスタマイズ確認"` (matching `"確認"` in `_REWARD_BLOCKED_WORDS`).

## Key changes

- **Consult `card_popup` promotion & DRY bookkeeping (`server/gk/agent/produce.py`):**
  - Extended `inspect_produce_screen`'s existing `相談 (card receipt overlay)` promotion to include `kind == "popup_reward" and "card_popup" in cues and not _has_card_action_announcement(v)` when `not danger.dangerous`, `v.dialog is None`, `danger.in_consult_shop`, and `_consult_card_receipt_layout(v) is not None` (clearing `acquired_card = None` alongside `acquired_item = None`), so both live `scout_scene` and two-frame `produce_play` `resume_campaign` verify and dismiss via `_consult_purchase_receipt`.
  - Replaced the inline `consult_bought_slots`/`consult_skip_actions` loop in `produce_play`'s `_consult_purchase_receipt` resume branch with shared `_replay_consult_bookkeeping(state)`.
  - Added `"購入"`, `"ジュエル"`, and `"フォロー"` to `_CONSULT_RECEIPT_FORBIDDEN_WORDS` for defense-in-depth inside `_card_receipt_overlay_layout` and `_consult_purchase_receipt`.
- **`PopupRewardHandler` delegation & `wait_shop_transition` receipt continuity (`server/gk/agent/handlers/popup_reward.py`):**
  - Delegated non-announcement verified consult purchase receipts in `PopupRewardHandler.plan()` to shared `p._is_consult_receipt_screen` / `p._consult_purchase_receipt_result`.
  - Updated `_is_buy_card_receipt()` to skip `screen == "consult"` with `action == "wait_shop_transition"` so a post-exchange `popup_reward` never loses `receipt_only=True` or double-grants the card.
- **Hermetic regression tests (`server/tests/agent/test_reward_transitions.py`):** Added `test_wave76w_consult_card_popup_dismiss_and_resume` and `test_wave76w_consult_card_popup_fail_closed_negatives` covering the exact paused16 payload, in-session step 270→271 replay + lingering frame, direct `PopupRewardHandler` + `_is_buy_card_receipt` checks, self-contained `produce_play` `resume_campaign` (`dry_run=1` & `dry_run=0` with `GK_ACCOUNT_GUARD=enforce`), and fail-closed negatives (unverified shop/resume, dialogs, jewel/purchase/confirm/delete/follow controls, active shop buttons, passive announcements, and non-`相談` popups).
- **Docs (`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-76w.md`):** Recorded the `相談` `card_popup` reveal finding and wave summary.

## Verification

- **Offline live replay (`/tmp/live_paused16_scene.json` + `20270101-043601-初-legend-葛城リーリヤ_白線_.json`):**
  - `inspect_produce_screen`: `kind="consult"`, `cues=("相談", "card_receipt")`.
  - In-session step 270 → 271: `screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "receipt_only": True, "acquired_card": "冒険心+"}`, `planned_tap={"label": "+ 冒険心+", "point": [0.50005, 0.6818]}`, `deck.count("冒険心+") == 1`, `ProduceGuard == "allow"`, `AccountGuard == allowed` (`capability={"kind": "advance_reward"}`, `lease="in_produce"`), lingering frame waits (`planned_tap=None`).
  - Full `produce_play` `resume_campaign="20270101-043601-初-legend-葛城リーリヤ_白線_"` (`dry_run=1` -> `"dry_run: matching campaign checkpoint"`; `dry_run=0` with `GK_ACCOUNT_GUARD=enforce` -> single tap `"+ 冒険心+"` at `(0.50005, 0.6818)`, `deck.count("冒険心+") == 1`, `ProduceGuard == "allow"`, `AccountGuard == allowed`).
- `pytest -q server/tests/agent/test_reward_transitions.py server/tests/agent/test_produce_guard.py server/tests/agent/test_account_guard.py`: **308 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main` and resume the guarded live run `20270101-043601-初-legend-葛城リーリヤ_白線_` to dismiss `冒険心+` and finish W17 `相談` → W18 Final.
