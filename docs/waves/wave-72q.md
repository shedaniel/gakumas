# Wave 72Q — Fix `再挑戦確認` ticket modal verification & reserved-ticket resume

## Goal

Diagnose and fix `stopped safely: unverified retry button or payment` on the W18 Final Exam `再挑戦確認` ticket confirmation modal (`再挑戦チケットを消費して、試験に再挑戦しますか?`, `所持 267 → 266`, `残り再挑戦回数 3/3`) during Speedrun Idol #2 (`倉本千奈【Wonder Scale】`, `20261230-154759-初-legend-倉本千奈_Wonder_Scale_`), and ensure `resume_campaign` recovers cleanly when landing directly on a reserved `再挑戦確認` ticket modal.

## Commit SHA

Pending amend on branch `t3/wave-72q-retry-ticket-confirm`.

## Key Changes

1. **`server/gk/agent/final_retry.py`**:
   - Scoped `_has_blocked_text()` inside `_ticket_confirm_dialog()` to modal elements (`e.centre[1] >= header.box[1] - 0.01`, matching `review_resume.free_dialog()`) and routed non-exit `再挑戦確認` modals in `_payment()` directly through `_ticket_confirm_dialog()` before the full-screen blocked-text check. On live step 60 (`seq=3991`), the blurred background advice bubble above the modal OCR'd `"体力不足"` as `"体不足になってしまったたいですね"`, which previously false-triggered the `"不足"` guard.
   - Tightened full in-game ticket modal verification in `_ticket_confirm_dialog()` to strictly require `before - after == 1` on the `所持` transition row (rejecting non-decrementing `before == after` or multi-ticket decrements) and a positive `[1-9]/[1-9]` count when `残り再挑戦回数` is present.
   - Extracted shared `modal_payment_matches(prev_pay, payment)` helper reused by both `final_retry.review()` and `review_resume.confirm_free()`.
2. **`server/gk/agent/review_resume.py`**:
   - Added `allow_reserved: bool = False` to `archived_review()` so an unconfirmed reservation (`claim` exists, `.confirmation.json` absent) reuses the SHA256-verified final archive loader.
   - Generalized `confirm_free()` to resume both free (`本日あと1回無料`) and reserved non-free ticket/allowance (`retry_allowance` / `item-produce_continue-1`, `amount=1`) `再挑戦確認` modals across multi-step segments (requiring a unique final `retry_final` planned tap, corroborating two fresh scenes via `_ticket_confirm_dialog()` + `modal_payment_matches()`, and falling back to `norm(state.idol)` for legacy stage filenames).
3. **`server/tests/agent/test_final_retry.py`**:
   - Added `test_wave72q_ticket_confirm_modal_blurred_bg_and_resume` covering the blurred-background `"体不足"` ticket modal, full request→confirm flow, fail-closed negatives (jewel/shop/purchase/billing/insufficient cues inside the modal, missing `再挑戦チケット`, wrong decrements `267→267`/`267→265`/`0→0`, `0/3` or missing remaining ratio, `modal_payment_matches` mismatches), and saved-frame `/tmp/speedrun_paused15_scene.json` + read-only live resume replay.

## Verification

- `pytest server/tests/agent/test_final_retry.py server/tests/agent/test_review_resume.py -q` (includes Wave 72Q unit, fail-closed negative, and `/tmp/speedrun_paused15_scene.json` replay tests)
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## Next Steps

- Critic review and push to `origin/main`.
