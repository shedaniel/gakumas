# Wave 76Q — Fix post-reroll stale memory detail stamina OCR abort

## Goal and commit

Fix `produce-memory (mode=reroll)` aborting 1.22 s after tapping `再生成する` on a stale pre-transition `メモリー変換` detail frame (`scene-3653.jpg` in run `20270101-025408-初-legend-藤田ことね_ガラクタロード_`), and verify safe live resume from `/tmp/live_paused12.jpg` (`MEMORY` / `生成`) without spending a second reroll ticket. Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76q.md`.

## Root cause

After tapping `再生成する` at `12:00:57.714` on `メモリー再生成確認` (`scene-3652.jpg`, `メモリー再生成チケット 69 → 68`), `run_auto_memory` set `reroll_confirmed = True`, `post_reroll_gen_tapped = False`, `reroll_detail_wait_streak = 0`. When the modal dismissed while the game connected (`CONNECTING`), `scene-3653.jpg` (`12:00:58.661`) briefly re-exposed the pre-reroll Memory A detail screen before transitioning to `MEMORY / 生成` (`/tmp/live_paused12.jpg`):

1. Because Memory A had been scrolled during bundle capture (`scene-3648` → `scene-3649`), the bottom-occluded ability line `消費体力減少1ターン` was OCR'd by PaddleOCR as `消費休力减小1勺` (`休` misread for `体`).
2. `memory_finish._OCR_REPLACEMENTS` and `_EXPLICIT_CARD_EFFECT_COST_RE` normalized `消費体カ` (katakana `カ`) but did not cover `体` ↔ `休` (`消費休力` / `休力消費`). Consequently, raw `"消費"` survived `_strip_card_effect_cost_cues(comp)` and matched `_MODAL_CUE_TOKENS`.
3. `is_generated_memory_detail(scene_3653)` returned `False`, skipping the existing bounded post-`再生成する` settle wait (`reroll_detail_wait_streak < 12`). Execution fell through to the unexpected-modal check (`_find_button(v, ("完了", "OK", "終了", "次へ"))` + `_has_unverified_modal_cues(v)`), which matched `次へ` + raw `"消費"` and aborted with `Failed: aborted auto produce-memory on unexpected modal`.

## Key changes

- **Context-scoped stamina OCR normalization (`server/gk/agent/memory_finish.py`):** Replaced the repetitive `体カ` entries in `_OCR_REPLACEMENTS` with `_STAMINA_OCR_RE` in `_clean()` (normalizing `[体休][力カ]` → `体力` strictly inside `消費体力`, `体力(を)消費`, `体力回復`, and `最大体力` phrases without touching non-stamina words like `全体カード` or `休日に消費`) and aligned `_EXPLICIT_CARD_EFFECT_COST_RE` to match `[体休][力カ]`.
- **Consistent fail-closed modal guard (`server/gk/agent/memory_finish.py`):** Extracted `_is_unexpected_modal(v)` and shared it across `_run_reroll`, `run_auto_memory`, and `_run_choose` so genuinely unexpected dialogs or spend/error modals after `再生成する` fail closed immediately (cancelling when a cancel control is present) without weakening any guard.
- **Resumed-comparison settle state (`server/gk/agent/memory_finish.py`):** Marked `post_reroll_gen_tapped = True` upon entering `has_reroll_comparison(v)` and gated the post-`再生成する` detail wait on `not confirmed_choice`, preventing a 6 s stale-detail wait when resuming directly on `MEMORY / 生成` in `mode=finish`.
- **Hermetic regression tests (`server/tests/agent/test_memory_finish.py`):** Added `test_wave76q_post_reroll_stale_detail_with_stamina_ocr_waits_and_fails_closed_on_real_modals` and `test_wave76q_resume_from_paused12_memory_generate_without_second_ticket` replaying `scene-3653` and `live_paused12` end-to-end across `mode=auto`, `mode=reroll`, `mode=choose pick=auto`, and `mode=finish`, plus negative tests for error/purchase/jewel modals immediately after `再生成する`.

## Verification

- `pytest -q server/tests/agent/test_memory_finish.py`: **43 passed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Live resume without spending a 2nd ticket

Invoke `produce-memory` with:
- **Recommended:** `mode=choose pick=auto plan=ロジック idol=藤田ことね【ガラクタロード】` (`_run_choose` has zero reroll logic, taps `生成` on `/tmp/live_paused12.jpg`, captures fresh Memory B, loads the 12:00 `/tmp/memory_a.*` bundle, evaluates A vs B with `memory_targets.json` bonuses, confirms `メモリー確定確認`, and verifies Idle Home).
- **Also safe:** `mode=finish plan=ロジック idol=藤田ことね【ガラクタロード】` (never taps or confirms `再生成`, runs `compare_memories` without `memory_targets.json` bonuses, and finishes cleanly to Idle Home).
