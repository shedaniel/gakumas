# Wave 76X — Fix `相談` card receipt overlay with cross-kind tile template match

## Goal and commit

Fix `screen=consult had no planned tap 4 times` on the W17 `相談` post-exchange skill-card acquisition reveal overlay for `リスタート+` (`20270101-052548-初-legend-葛城リーリヤ_白線_`, steps 14–18, `/tmp/live_paused17.jpg`, `/tmp/live_paused17_scene.json`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76x.md`.

## Root cause

After step 13 confirmed the W17 `相談` `buy_card` exchange (`confirm_exchange`, `item_kind="buy_card"`, `target="リスタート+"`, `slot=[4, 4]`, `price=100`, `p_points: 485 → 385`) and step 14 waited on `wait_shop_transition`, steps 15–18 (and `/tmp/live_paused17_scene.json`) displayed the centered `リスタート+` acquisition reveal over the dimmed `相談` shop backdrop:
- The tile detector classified the centered reveal card accurately (`class: "card"`, `detected: 0.984`, `box: [0.3667, 0.4375, 0.2685, 0.1688]`), and OCR cleanly read the card's bottom nameplate (`text: "リスタート+"`), lower banner (`text: "リスタート+"`), and both effect lines (`"元気+2"`, `"好印象+4"`).
- However, the bright white reveal glow caused the icon template matcher to emit a low-confidence **cross-kind** match on that card tile (`text: "ルイボスティ一"`, `ref: {"kind": "drink", "id": 4}`, `score: 0.555`) across all 6 saved reveal frames (`scene-018.jpg`–`scene-023.jpg` and `/tmp/live_paused17_scene.json`).
- Inside `produce._card_receipt_overlay_layout`:
  1. With `expected_name="リスタート+"` (called by `_consult_purchase_receipt`), `reveal_tiles` required `not _clean(t.text) or _matches_targets(t.text, match_targets)`. Non-empty `"ルイボスティ一"` failed both, dropping the tile and returning `None`.
  2. With `expected_name=None` (called by `_consult_card_receipt_layout` / `_unlabeled_card_receipt_layout`), non-empty `tile_clean` (`"ルイボスティ一"`) resolved `None` in `card_db` without falling back to the card's nameplate/banner.
- Separately, in `produce.scout_scene`, when Rust `inspect_produce_screen` classified the overlay directly as `kind="consult"` (`cues=("exchange", "exit")`), an unverified card receipt overlay (or lingering post-dismissal frame) was not gated by `_consult_card_receipt_layout(v, cs=cs)` at the `"card_receipt" in info.cues` guard, allowing an unverified state without `terminal_version` to fall past `exit_btn.state == "dim"` when `リフレッシュ` (`secondary`) shared the bottom row.

## Key changes

- **Cross-kind card tile helper & nameplate guard (`server/gk/agent/produce.py`):**
  - Added `_tile_card_text(tile)` to ignore cross-kind template matches (`isinstance(tile.ref, Mapping)` with `ref["kind"]` non-empty and `!= "card"`, e.g. `"drink"` / `"item"`) on `tile_class == "card"` tiles while strictly preserving same-kind card mismatches (`ref["kind"] == "card"`) and no-ref unrecognized labels.
  - Updated `_card_receipt_overlay_layout` to use `_tile_card_text` for both `expected_name=None` and `expected_name=name`, and added a shared `nameplate_cards` check so an unlabeled/cross-kind tile with a contradicting card nameplate still fails closed when `expected_name` is set.
- **Fail-closed unverified `consult` card receipt guard (`server/gk/agent/produce.py`):**
  - Extended `scout_scene`'s `wait_shop` guard right after `_consult_purchase_receipt_result` from `if "card_receipt" in info.cues:` to `if "card_receipt" in info.cues or _consult_card_receipt_layout(v, cs=cs) is not None:`, preventing any unverified or lingering `相談` card receipt overlay from falling through to `終了` or background shop actions.
- **Hermetic regression tests (`server/tests/agent/test_reward_transitions.py`):**
  - Added `test_wave76x_consult_card_receipt_cross_kind_tile_dismiss_and_resume` and `test_wave76x_consult_card_receipt_cross_kind_fail_closed_negatives` covering the inlined `paused17` payload, cross-kind `drink`/`item` refs, in-session step 13→14→15 dismissal + lingering wait, full `produce_play` `resume_campaign` (`dry_run=1` & `dry_run=0` with `GK_ACCOUNT_GUARD=enforce`), and fail-closed negatives (unverified state/resume, same-kind wrong-card tile, no-ref unrecognized tile, conflicting nameplate, active shop controls, dialogs, and drink overlays).
- **Docs (`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-76x.md`):** Documented the cross-kind template mismatch finding on glowing `相談` card reveal tiles and wave summary.

## Verification

- **Offline live replay (`/tmp/live_paused17_scene.json` + lineage of `20270101-052548-初-legend-葛城リーリヤ_白線_` + all 6 evidence frames `scene-018.jpg`–`scene-023.jpg`):**
  - `_consult_card_receipt_layout(v)` and `_consult_card_receipt_layout(v, expected_name="リスタート+")` both return `("リスタート+", "リスタート+")`.
  - All 6 saved live evidence frames (steps 15–18) match `_consult_purchase_receipt` cleanly.
  - In-session replay plans `screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "receipt_only": True, "acquired_card": "リスタート+"}`, `planned_tap={"label": "リスタート+", "point": [0.50555, 0.6812]}`, `deck.count("リスタート+") == 1`, `ProduceGuard == "allow"`, `AccountGuard == True` (`capability={"kind": "advance_reward"}`, `lease="in_produce"`), and lingering frame waits (`wait_shop`, `planned_tap=None`).
  - Full `produce_play` `resume_campaign="20270101-052548-初-legend-葛城リーリヤ_白線_"`: `dry_run=1` → `"dry_run: matching campaign checkpoint"` (`taps=[]`); `dry_run=0` with `GK_ACCOUNT_GUARD=enforce` → single tap `"リスタート+"` at `(0.50555, 0.6812)`, `deck.count("リスタート+") == 1`, `ProduceGuard == "allow"`, `AccountGuard == True` (`mode="enforce"`).
  - Unverified state (`history=[]`) returns `wait_shop` (`planned_tap=None`), never falling through to `終了`.
- `pytest -q server/tests/agent/test_reward_transitions.py server/tests/agent/test_produce_guard.py server/tests/agent/test_account_guard.py`: **308 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next steps

Integrate to `main` alongside Wave 76W and resume the guarded live run `20270101-052548-初-legend-葛城リーリヤ_白線_` to dismiss `リスタート+` and complete W17 `相談` → W18 Final.
