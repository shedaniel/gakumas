# Wave 72N — Fix verified-slot trained hand preview check

## 1. Goal

Diagnose and fix the W18 Final Exam Turn 6/12 pause on Speedrun Idol #1 (`花海咲季【Agitato】`, run `20261230-142032-初-legend-花海咲季_Agitato_`, trace `花海咲季【Agitato】-produce-final-1798640587`): after looping `verified ゆるふわおしゃべり+ instead of ゆるふわおしゃべり, re-ranking this hand` ~6 times, the controller stopped with `CardReadMismatch: incomplete hand for training preview of ゆるふわおしゃべり+`.

## 2. Commit SHA

`pending` (branch `t3/wave-72n-trained-hand-rerank`)

## 3. Root Cause & Key Changes

- **Root cause:** Hand-row OCR clipped the trailing `+` on `ゆるふわおしゃべり+` (`hud["hand"][0] = ("ゆるふわおしゃべり", 76.5)`), while the deck contained two copies of `ゆるふわおしゃべり+` (one customized with `やる気+ Lv1` and one ordinary, so `ゆるふわおしゃべり+` was in `trained_hand.lift_targets(config)`).
  1. On pass 1, `_checked_selection()` lifted slot 0, verified `ゆるふわおしゃべり+` in the tooltip, called `record_verified_slot(verified_slots, x, "ゆるふわおしゃべり+")`, deselected, and returned `"replan"`.
  2. On pass 2, `road.py` built `hand = apply_verified_slots(hud["hand"], verified_slots)` (`ゆるふわおしゃべり+`) while `hud["hand"]` still held the raw OCR label (`ゆるふわおしゃべり`). `trained_hand.identify()` checked `[n for n, _ in hud["hand"]] != [n for n, _ in hand]` and immediately raised `CardReadMismatch("incomplete hand for training preview of ゆるふわおしゃべり+")`.
  3. The `CardReadMismatch` handler called `mismatch()`, which cleared `verified_slots` — restarting pass 1 in an identical loop until `exclude_mismatch()` tripped the per-turn 5-mismatch limit.
  4. Additionally, `trained_hand.identify()` compared raw `fresh["hand"]` against `hand` after deselecting and overwrote `hand[:] = fresh["hand"]`, which would have failed or clobbered verified slots on the post-deselect read.
- **Changes (pure Python, zero Rust changes, zero hardcoded card names or coordinates):**
  - [trained_hand.py](../../server/gk/agent/trained_hand.py): Added optional `verified_slots=()` parameter to `identify()`, resolving `hud["hand"]` and post-deselect `fresh["hand"]` via the existing `road.apply_verified_slots()` helper before pre-lift completeness, late-HUD, and post-deselect stability checks, and updating `hand[:] = fresh_hand` so verified slot identities are preserved.
  - [road.py](../../server/gk/agent/road.py): Passed `verified_slots=verified_slots` into `trained_hand.identify()`.
  - [test_card_read_recovery.py](../../server/tests/agent/test_card_read_recovery.py): Added unit test for verified-slot override & preservation, 4 fail-closed negative tests (missing `verified_slots`, shifted `verified_slots`, post-deselect card change, post-deselect slot shift), and a saved-frame replay test on `花海咲季【Agitato】-produce-final-1798640587.lift-1798640838197105328.{jpg,json}`.

## 4. Verification

- `pytest server/tests/agent/test_card_read_recovery.py server/tests/agent/test_training_instances.py -q`
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## 5. Next Steps

- Critic review and push to `origin/main`; resume Speedrun Idol #1 W18 Final Exam Turn 6/12 through the guarded controller.
