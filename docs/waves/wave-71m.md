# Wave 71M: Fix W17 `popup_reward` (`pitem_popup` Shadowing `相談` Card Receipt)

## Goal

Fix Live Run #30 Step 341 (`20261230-050224-初-legend-藤田ことね_ガラクタロード_`, W17 `相談`, `/tmp/run30_kotone_paused11.{jpg,json}`) where purchasing `あのときの約束+` stopped safely with:

```text
step 341: stopped safely: screen=popup_reward had no planned tap 4 times
recommendation={"action":"dismiss_popup","cues":["pitem_popup"],"item":"あの日の約束+"}, planned_tap=null
```

## Root Cause

1. On the `相談` skill-card acquisition receipt overlay for `あのときの約束+`, the wide primary rainbow banner text (`あのときの約束+`) fuzzy-matched the near-homograph P-item `あの日の約束+` in Rust `inspect_produce_screen`, returning `kind="popup_reward"`, `cues=("pitem_popup",)`, `acquired_item="あの日の約束+"`, `in_consult_shop=True`.
2. In Python `inspect_produce_screen()` (`server/gk/agent/produce.py`), the `_consult_card_receipt_layout(v)` and `_unlabeled_card_receipt_layout(v)` reclassification branches only ran for `kind == "event_choice"` / `kind in ("unknown", "event_choice")`, not for a `pitem_popup` with a fuzzy-matched `acquired_item` shadowing a verified skill-card receipt overlay.
3. Consequently:
   - `scout_scene()` bypassed `_consult_purchase_receipt_result()`, entered `info.kind == "popup_reward"` with `pitem_name="あの日の約束+"` (polluting `state.items` with a phantom P-item), and failed to find a dismiss line for `"あの日の約束+"`, leaving `planned_tap=None` for 4 consecutive frames.
   - `produce_play(resume_campaign=...)` would also see `opening="popup_reward"` instead of `opening="consult"` for the parked W17 receipt screen.

## Commit SHA

`pending` (branch `t3/wave-71m-popup-reward-dismiss`, local commit — not pushed)

## Key Changes

- **`server/gk/agent/produce.py`** (`inspect_produce_screen()`):
  - Added strictly fail-closed `is_pitem_popup_shadow = kind == "popup_reward" and "pitem_popup" in cues and acquired_item is not None` to both existing card-receipt reclassification branches (`_consult_card_receipt_layout(v)` when `danger.in_consult_shop`, and `_unlabeled_card_receipt_layout(v)` when `not danger.in_consult_shop`), clearing the bogus `acquired_item = None`.
  - Pure Python only (zero Rust changes, zero hardcoded coordinates or card/item/idol names).
  - Reuses existing `_consult_card_receipt_layout()`, `_unlabeled_card_receipt_layout()`, `_consult_purchase_receipt_result()`, and `produce_play()` `opening == "consult"` receipt verification without duplication.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave71m_consult_card_receipt_shadowed_by_pitem_popup_dismisses_and_resumes` (synthetic `相談` card receipt, unlabeled outside-`相談` card receipt, and isolated `tmp_path` replay of `/tmp/run30_kotone_paused11_scene.json` + Run #30 checkpoint through both `scout_scene()` and `produce_play(resume_campaign=...)`, asserting `ProduceGuard.check_tap == "allow"` and no phantom P-item).
  - Added `test_wave71m_pitem_popup_shadow_fail_closed_negatives` (unverified `相談` card receipt waits safely with `planned_tap=None`, genuine P-item popup stays `pitem_popup`, extra primary button fails closed).

## Verification

- Isolated Run #30 replay (`/tmp/run30_kotone_paused11_scene.json` + symlinked Run #30 lineage in `tmp_path`):
  - `inspect_produce_screen()` → `kind="consult"`, `cues=("相談", "card_receipt")`, `acquired_item=None`.
  - `scout_scene()` → `screen="popup_reward"`, `recommendation={"action":"dismiss_popup","receipt_only":True,"acquired_card":"あのときの約束+"}`, `planned_tap={"label":"あのときの約束+","point":[0.50005, 0.6818],...}`, `ProduceGuard.check_tap == "allow"`.
  - `produce_play(resume_campaign="20261230-050224-初-legend-藤田ことね_ガラクタロード_", max_steps=1)` → resumes cleanly and taps `"あのときの約束+"`.
- Targeted pytest:
  - `server/tests/agent/test_produce.py -k "wave71m or wave70f or wave70j or card_receipt"`: `6 passed`
  - `server/tests/agent/test_produce_screen_rust.py`: `57 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Deploy/merge `t3/wave-71m-popup-reward-dismiss` and resume Live Run #30 (`20261230-050224-初-legend-藤田ことね_ガラクタロード_`) so it dismisses the parked W17 `あのときの約束+` receipt, exits `相談`, and enters W18 Final Exam.
