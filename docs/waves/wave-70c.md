# Wave 70C: Fix `所持スキルカード` Overlay Misclassified as `card_pick` (Run #28)

## Goal

Fix the live pause on Run #28 W1 Step 35 (`20261229-182232-初-legend-氷渡香名江_メタモルフォーゼ_`), where an accidentally opened `所持スキルカード` inventory overlay (`二 所持スキルカード`, dimmed `獲得ガイド`, `スキルカード(7)`, `Pアイテム`, `£ 枚数詳細`, `閉じる`) was classified as `card_pick`, causing a 1-step repeated-tap loop on `柔らかな光の中で`.

## Root Cause

1. **How the overlay opened (Steps 30–32):** After confirming event choice `飲み物です` (`特定のPドリンクを選択して獲得`), Step 31 tapped `早送り` at `[0.87595, 0.93745]`. Because dialogue ended into the P-drink reward screen (`受け取る` visible behind the overlay), that tap hit the bottom-right `所持スキルカード` icon and opened the owned-cards overlay.
2. **Misclassification as `card_pick`:** Rust `gk-produce-ui::screen::classify` matches `"獲得ガイド"` in `CARD_PICK_WORDS` without excluding the `所持スキルカード` / `所持Pアイテム` inventory overlay, so `inspect_produce_screen` returned `card_pick (cues=("獲得ガイド",))`.
3. **Missing icon-confusable stripping & overlay handling:**
   - `pile_scan._clean_inventory_title()` only stripped `口ロ+＋`, missing sparkle-icon OCR confusables (`一`/`二`/`ニ`/`ー`) on `二 所持スキルカード`.
   - `produce._interrupted_inventory_close()` compared `_clean(e.text) == "枚数詳細"` without stripping leading icon glyphs (`£ 枚数詳細`), and `produce_play` routed `_interrupted_inventory_close()` unconditionally into `exam_resume.verify()` even for non-exam checkpoints.

## Commit SHA

- `pending` (local branch `t3/wave-70c-owned-cards-overlay`)

## Key Changes

Pure Python, zero Rust changes, zero hardcoded pixel coordinates or card/idol names:

- [server/gk/agent/pile_scan.py](../../server/gk/agent/pile_scan.py):
  - Extended `_clean_inventory_title()` to strip leading sparkle-icon OCR confusables (`一二ニー`) alongside `口ロ+＋`.
  - Extracted DRY `_inventory_close_button()` (reused by `_has_inventory_close_below_tabs()`).
  - Added strictly fail-closed `owned_inventory_overlay_close(view)` requiring no dialog, paired `(スキルカード(N), Pアイテム)` tabs on one row, a top-band `所持スキルカード` / `所持Pアイテム` heading, a unique active `閉じる` button below the tab row, zero battle zone count headers (`(?:手札|山札|捨札|除外)\s*\(\d+\)`), and zero active picker/confirm buttons (`受け取る`, `決定`, `強化`, `削除`, `チェンジ`, `カスタマイズ`, `再抽選`, `スキップ`, `獲得`).
- [server/gk/agent/produce.py](../../server/gk/agent/produce.py):
  - Classified non-danger `owned_inventory_overlay_close(v)` frames in `inspect_produce_screen()` as `setup_modal` (`modal_title = "所持スキルカード" | "所持Pアイテム"`, `cues = (title, "owned_inventory_overlay")`) instead of `card_pick`.
  - Handled `"owned_inventory_overlay"` in `scout_scene()` (`setup_modal` branch) to plan only the anchored `閉じる` tap returned by `owned_inventory_overlay_close(v)`.
  - Normalized `枚数詳細` via `ocr_norm.strip_icon_glyphs(..., strip_p=False)` in `_interrupted_inventory_close()`, gated the `exam_resume` branch on `_is_interrupted_exam_checkpoint()`, and allowed `resume_campaign` to restore non-battle checkpoints paused on `owned_inventory_overlay` (`verified_owned_inventory_overlay`) while failing closed when the restored checkpoint's last history entry is `lesson_or_exam`.
- [server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py):
  - Added positive replay & `resume_campaign` tests (`test_wave70c_owned_cards_overlay_classified_and_dismissed_safely`, including `/tmp/run28_meta_paused3_scene.json`), fail-closed negative tests (`test_wave70c_owned_cards_overlay_fail_closed_negatives`), and battle deck-inspect / card-effect / `lesson_or_exam` `所持Pアイテム` resume boundary tests (`test_wave70c_battle_inventory_and_effect_text_boundaries`, including `/media/gakumas/data/produce/reviews/20261212-reopen-w10stop.json`).

## Verification / CRN Results

- Isolated replay of `/tmp/run28_meta_paused3_scene.json`: `inspect_produce_screen -> setup_modal ('所持スキルカード', 'owned_inventory_overlay')`, `scout_scene -> dismiss_setup_modal` tapping `閉じる @ [0.5, 0.90625]`, `ProduceGuard.check_tap == "allow"`.
- Targeted pytest: `test_produce.py -k wave70c` (`3 passed`), `test_pile_scan.py` + `test_exam_resume.py -k "inventory or pile"` (`19 passed`).
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps

- Resume Live Run #28 (`20261229-182232-初-legend-氷渡香名江_メタモルフォーゼ_`) via the guarded controller; it will cleanly close `所持スキルカード` and resume the underlying W1 P-drink reward picker.
- Port the `owned_inventory_overlay` exclusion into Rust `gk-produce-ui` in a follow-up maintenance wave once the live run completes.
