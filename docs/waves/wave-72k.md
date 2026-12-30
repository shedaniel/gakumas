# Wave 72K — Fix `相談` P-drink purchase receipt overlay dismissal

## Goal

Fix the live pause `stopped safely: screen=event_choice had no planned tap 4 times` on Speedrun Idol #1 (`花海咲季【Agitato】`) W13 `相談` (`20261230-132201-初-legend-花海咲季_Agitato_`, steps 135–138, `/tmp/speedrun_paused8.{jpg,json}`), immediately after confirming P-point exchange of a P-drink (`センブリソーダ`).

## Commit SHA

- Branch: `t3/wave-72k-consult-drink-receipt` (pending Critic review & push; Stage 1 fast-report SHA was `8df52d11`, amended with tests + wave docs)

## Root Cause

1. **Classification & routing gap (`produce.py`):** On the post-exchange P-drink acquisition overlay, the wide primary drink banner (`button` `"センブリソーダ"`, `box=[0.1056, 0.6594, 0.7889, 0.0448]`, `state="primary"`) covered `交換する`/`強化`/`削除`, so Rust `inspect_produce_screen` classified the frame as `event_choice` with `in_consult_shop=False`. Both `scout_scene()` (`info.kind == "unknown" and info.danger.in_consult_shop`) and `produce_play()` `resume_campaign` verification (`danger.in_consult_shop`) bypassed `_consult_purchase_receipt()`.
2. **Overly strict `終了` dim check (`produce.py`):** The white receipt card overlapped the left edge of `終了` (`box=[0.7907, 0.8167, 0.2093, 0.0625]`), causing `終了` to sample as `fill=[244, 244, 245]` (`state="secondary"` instead of `"dim"`), which failed `_consult_purchase_receipt()`'s `exit_btn.state != "dim"` check even when all shop action controls were inactive and a wide primary drink receipt banner was present.
3. **Background button polluting wrapped effect text (`supply.py`):** In `supply.drink_effects()`, the background `button` `"終了"` (`centre_y=0.848`) fell on the same vertical band as the wrapped final text line `"を引く"` (`centre_y=0.840`), merging them into `"を引く終了"` and breaking the wrapped-line join `"以降の5ターンの間、ターン開始後、スキルカードを引く"`.

## Key Changes

- `server/gk/agent/supply.py`: Restricted `drink_effects()` wrapped-row grouping to `text` elements (keeping individual `e.text` readings for single-element button strips) so background buttons like `終了` never corrupt wrapped drink rule text.
- `server/gk/agent/produce.py`:
  - Extracted DRY `_has_consult_header(v)` (shared with `_card_receipt_overlay_layout()`) and `_is_consult_receipt_screen(v, info, guard=...)` (`not danger.dangerous and (danger.in_consult_shop or _has_consult_header(v))`).
  - Wired `_is_consult_receipt_screen()` into `scout_scene()` for `info.kind in ("event_choice", "unknown")` and into `produce_play()` `resume_campaign` entry-screen verification.
  - Updated `_consult_purchase_receipt()` (`item_kind == "buy_drink"`) to require inactive shop action controls (`cs.upgrade_el`, `cs.delete_el`, `cs.confirm_el`) and allow `exit_btn.state != "dim"` strictly when the verified drink title is a wide primary receipt banner (`kind == "button" and state == "primary" and box[2] >= 0.45`) with no other primary button and verified catalogued drink effect text.
- `server/tests/agent/test_produce.py`: Added `test_wave72k_consult_drink_receipt_event_choice_dismisses_and_resumes` (including icon-prefixed OCR `"硚センブリソーダ"`, isolated `resume_campaign` replay, and saved `/tmp/speedrun_paused8_scene.json` replay) and `test_wave72k_consult_drink_receipt_fail_closed_negatives` (7 fail-closed negative cases).

## Verification

- `GK_PY_SO=.../libgk_py.so PYTHONPATH=server uv run --project .../server --no-sync --with pytest python -m pytest server/tests/agent/test_produce.py -k "wave72k or consult_bonus_pdrink or consult_shelf_drink or consult_purchase or drink_effects" -q` → `4 passed, 371 deselected`
- `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`
- `git diff --check` → clean
- Live verification: Stage 1 commit `8df52d11` passed live on Speedrun Idol #1 (`花海咲季【Agitato】`) W13 `相談`.

## Next Steps

- Critic review and push to `origin/main` after Saki W13 resumes cleanly.
