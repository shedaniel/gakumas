# Wave 72X — Fix Wrapped Active Card-Change Receipt Matching (`popup_reward`)

## Goal
Diagnose and fix Speedrun Idol #3 (`篠澤広【光景】`) W11 `おでかけ` pause (`step 10: stopped safely: screen=popup_reward had no planned tap 4 times`, `/tmp/speedrun_paused23.{jpg,json}`, `20261230-174734-初-legend-篠澤広_光景_.jsonl`) immediately after confirming skill-card `チェンジ` (`ゆるふわおしゃべり+` → `ありがとうの言葉+`), where the result reveal popup showed wrapped lines `"ゆるふわおしゃべり+をありがとうの言"` + `"葉+にチェンジしました"` and looped `wait_change: change receipt incomplete`.

## Commit SHA
`pending` (branch `t3/wave-72x-change-reveal-popup`)

## Key Changes
- **`server/gk/agent/card_change.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names):
  - Root cause: `card_change.receipt()` iterated `_receipt_candidates(view)` (which lists single-line elements before vertically wrapped pairs) and immediately returned `None` on the first regex match (`"葉+にチェンジしました"`) when `_canonical_card("葉+")` returned `None`, never reaching the wrapped full-sentence candidate `"ゆるふわおしゃべり+をありがとうの言葉+にチェンジしました"`. Meanwhile, `_receipt_candidates()` also paired `state="dim"` buttons (such as the speaker nameplate `ム`) into two-line wraps.
  - Extracted shared `_CHANGE_RECEIPT_RE` (reused by both `receipt()` and `passive_receipt()`), `_has_conflicting_outgoing()`, and `_match_active_receipt()` so active `pending_change` receipts evaluate all single-line and vertically wrapped candidates fail-closed (preferring explicit `<old>[をが]<new>` matches, rejecting conflicting outgoing cards, unrecognized replacements, non-dim garbage above empty-prefix lines, and dimmed tap targets).
  - Excluded `state in ("dim", "disabled")` elements from two-line wrap pairing in `_receipt_candidates()`.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave72x_wrapped_active_change_receipt_and_negatives` (positive wrapped + single-line-under-dim + bare + empty-prefix cases, plus 4 fail-closed negative cases) and `test_wave72x_paused23_saved_frame_replay_live_and_resume` (isolated `tmp_path` replay of `/tmp/speedrun_paused23_scene.json` with `campaign_state.restore` in both live `pending_change` and resumed `pending_change=None` modes, asserting `ProduceGuard.check_tap == "allow"` and exact deck sync).
- **`docs/waves/wave-72x.md` & `docs/waves/README.md`**:
  - Recorded Wave 72X step report and reverse-chronological index row.

## Verification / CRN Results
- Stage 1 fast replay of `/tmp/speedrun_paused23_scene.json` + `campaign_state.restore` (both live `pending_change` and resumed `pending_change=None`): `dismiss_popup`, `ゆるふわおしゃべり+` → `ありがとうの言葉+`, anchored tap `葉+にチェンジしました @ [0.3639, 0.80415]`, `ProduceGuard.check_tap == "allow"`, deck updated 1-for-1.
- Targeted pytest: `server/tests/agent/test_produce.py -k wave72x`, `server/tests/agent/test_change_receipt.py`, `server/tests/agent/test_dec16_produce_fixes.py`, `server/tests/agent/test_reward_transitions.py -k change`.
- Policy tags check (`python3 tools/check_policy_tags.py`) and `git diff --check`.

## Next Steps
- Orchestrator cherry-picks / integrates commit, runs Critic review, and pushes to `origin/main`.
