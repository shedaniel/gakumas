# Wave 73I — Fix `event_choice` trailing confirm-chevron offer jitter (`スポーツ +` vs `スポーツ`)

## 1. Goal

Root-cause and fix Speedrun Idol #5 (`十王星南【赤裸々】`) W13 `おでかけ` (`event_choice`) pause (`Failed: campaign offer changed during calculation`) right after step 101 selected `スポーツ` for confirmation.

## 2. Commit SHA

`pending` (branch `t3/wave-73i-event-offer-changed`)

## 3. Root Cause & Key Changes

- **Evidence:** `/tmp/speedrun_paused34.{jpg,json}`, `/media/gakumas/data/produce/runs/20261230-201457-初-legend-十王星南_赤裸々_.jsonl` (steps 97–101), `/media/gakumas/data/produce/evidence/20261230-201457-初-legend-十王星南_赤裸々_/events.jsonl` (`seq 1796`, `seq 1798`, `seq 1800`).
- **Root cause:** On selected (`state="primary"`, orange-highlighted) `event_choice` buttons, the game draws a white `>>` confirm chevron at the right edge separated from the left-aligned choice title by wide horizontal whitespace. On the pre-simulation scene (`seq 1796`), PP-OCR read that right-edge chevron as a whitespace-separated trailing `+` (`"スポーツ +"`), while post-simulation fresh scenes (`seq 1798`, `seq 1800`, and `/tmp/speedrun_paused34_scene.json`) read `"スポーツ"`. All parsed choice effects, costs (`P -80`), and trouble flags (`add_trouble: "眠気"`) were identical. Because `ocr_norm.strip_icon_glyphs("スポーツ +")` collapsed whitespace into `"スポーツ+"` before `terminal._event_choice_labels_equivalent()` ran, it became indistinguishable from an attached upgrade suffix (`カード強化+`), failing both `_keys_equivalent()` and `_same_planned_tap()` across 2 fresh checks and raising `Failed: campaign offer changed during calculation`.
- **Changes (pure Python, zero Rust changes, zero hardcoded names/coords):**
  - `server/gk/agent/ocr_norm.py`:
    - Added shared helper `strip_trailing_choice_chevron(text)` stripping whitespace-separated trailing confirm-chevron OCR artifacts (` +`, ` ＋`, ` >`, ` >>`, ` ＞`, ` ＞＞`, ` »`, ` ≫`) only when at least 2 non-whitespace characters precede the whitespace — keeping attached upgrade/sign suffixes (`カード強化+`, `カード強化＋`, `体力回復-`), whitespace-separated non-chevron tokens (`プラン選択 A`, `選択肢 1`, `体力 +10`, `体力回復 -`), and 1-char stems (`A +`) strictly intact.
  - `server/gk/agent/terminal.py`:
    - Wired `ocr_norm.strip_trailing_choice_chevron()` into `_event_choice_labels_equivalent()` before `strip_icon_glyphs()` / `_norm_tap_label()` so `_keys_equivalent()`, `_find_equivalent_event_key()`, and `_same_planned_tap()` all handle trailing confirm-chevron jitter consistently while preserving fail-closed rejection of attached upgrade suffixes and genuine offer changes.
  - `server/gk/agent/produce.py`:
    - Wired `ocr_norm.strip_trailing_choice_chevron()` into `_converge_choice_icon_prefix()` so `_stabilize_event_review()` converges trailing confirm-chevron jitter across preview frames via the same single helper.
  - `server/tests/agent/test_terminal.py`:
    - Added `test_wave73i_strip_trailing_choice_chevron_and_equivalence` (positive + strict fail-closed negative cases) and `tmp_path`-isolated `test_wave73i_event_choice_trailing_chevron_scout_replay_and_fail_closed` (exact W13 `おでかけ` `スポーツ +` → `スポーツ` replay verifying `rust_calls == 1`, `confirm event choice (2nd tap)`, `ProduceGuard().check_tap() == "allow"`, plus fail-closed negatives for attached `スポーツ+`, swapped `水泳`, and changed cost `-50`).

## 4. Verification

- Saved-frame replay against `seq 1796` → `seq 1798`, `seq 1796` → `/tmp/speedrun_paused34_scene.json`, and `saved34` → `saved34` with `campaign_state.restore()`: all 3 passed with `rust_calls=1`, `planned_tap = {'label': 'スポーツ', 'point': [0.50005, 0.62495], 'reason': 'confirm event choice (2nd tap)'}`, and `ProduceGuard().check_tap() == "allow"`.
- Targeted pytest (`test_terminal.py -k "event_choice or wave73i"`, `test_event_review.py`): all passed.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Critic review and push to `origin/main` while live speedrun resumes W13 `おでかけ` → Final Exam → Idols #6–#9.
