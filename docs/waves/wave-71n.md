# Wave 71N — Fix W18 `exam_ranking` `incomplete opening deck scan` on Turn-1 passive score & OCR-mangled `→ 次へ` (`7`)

## Goal
Fix Live Run #30 Step 22 (`20261230-054519-初-legend-藤田ことね_ガラクタロード_`, W18 `exam_ranking`, `/tmp/run30_kotone_paused12.{jpg,json}`), where the final exam stopped safely with `stop_final_retry: incomplete opening deck scan` even though `read_piles` retried cleanly to `28/28, complete: true`, and where `→ 次へ` on `exam_ranking` was OCR'd as `7`.

## Commit SHA
Pending commit on `t3/wave-71n-final-retry-deck-scan`.

## Root Cause
1. **Turn-1 passive `turn_start` score falsely set `is_resumed = True` and `deck_read["opening"] = False`:**
   - On W18 Final of Run #30, Turn 1 was a `da` turn (`20.18x`) and Kotone had P-item `【ダンス試験・ステージ・ダンスターンのみ】ターン開始時、やる気の50%分パラメータ上昇` plus Challenge passives (`やる気+8`, `score_boost +15%`), producing `hud.score == 101` before a single card was played (`捨札: 0`, and `除外: 5` solely from stage-start `remove_basic`).
   - `server/gk/agent/road.py` (`play_battle`) treated any `(hud.get("score") or 0) > 0` as `is_resumed = True`, setting `deck_read["opening"] = False`.
   - `final_retry.capture()` called `pile_scan.verified_opening_read()`, which returned `False` because `opening` was `False`, raising `restriction = "incomplete opening deck scan"` despite `observed_count == tab_count == 28` and `complete: true`.
   - On resume, `review_resume.archived_review()` rejected the sealed `.config.json` for the same `opening: false` flag.
2. **OCR-mangled `→ 次へ` (`7`) on `exam_ranking`:**
   - `produce_final_retry` evaluates Run #30 (`3rd 藤田ことね 172,111pt`, `current_evaluation=15603`) as `keep_final` (`retry=False`, `delta=-1071.71`, `SE=114.42`, `lower_gain=-1295.97`).
   - `final_retry._primary_next_fallback()` only accepted `norm(b.text) == "次"`, missing the bottom primary `→ 次へ` button OCR'd as `"7"` (`box=[0.3222, 0.8542, 0.3556, 0.0625]`, `state="primary"`).

## Key Changes
- **`server/gk/agent/pile_scan.py`**: Added shared fail-closed `turn1_passive_opening_score(counts, zones, item_rules, turn1_type)` (with `_rule_contains`, `_has_turn1_score_trigger`, `_has_stage_start_remove_basic`). Requires `捨札 == 0`, every card in `除外` (if any) to contain `基本` with a compiled `stage_start` `remove_basic` item, and a compiled `turn_start` (matching `turn1_type`) or `stage_start` scoring item.
- **`server/gk/agent/road.py`**:
  - Wired `pile_scan.turn1_passive_opening_score()` into `play_battle` so a Turn-1 passive opening score with `now == 1` and `not was_resumed` no longer sets `is_resumed = True` / `deck_read["opening"] = False`.
  - Extracted DRY `ranking_next_button(v, *, min_y=0.80)` from `road_ranking_next_button(v)` and hardened ambiguity checking to require a unique wide bottom `primary` button before rejecting forbidden tap labels.
- **`server/gk/agent/review_resume.py`**: In `archived_review()`, recognized a verified Turn-1 opening (`from_turn == 1`, `source == "piles"`, `turn_at_scan == 1`, `complete is True`, `plays[0]["turn"] == 1`, `turns_left == len(turns)`, `score > 0`, and `pile_scan.turn1_passive_opening_score(...)`) and restored `opening = True` on a deep copy while keeping all existing hand/HUD/inventory/custom-receipt/digest checks intact.
- **`server/gk/agent/final_retry.py`**: Updated `_primary_next_fallback()` to check `produce_guard.classify_danger(view).dangerous` and reuse `road.ranking_next_button(view, min_y=max(0.80, logs[0].centre[1]))` (requiring `state == "primary"`), covering both `final_retry.review()` (`keep_final`) and `produce.py` `exam_ranking`.
- **`server/tests/agent/test_review_resume.py`**: Added unit tests for `turn1_passive_opening_score`, `_primary_next_fallback` with `"7"` + 6 fail-closed negatives, and isolated `tmp_path` Run #30 replay (`campaign_state.restore` + `review_resume.recover` + `final_retry.review` + `ProduceGuard.check_tap == "allow"`) plus 3 fail-closed negative cases (`complete=False`, stripped `turn_start` item, non-`基本` card in `除外`).

## Verification / CRN Results
- Real Rust `produce_final_retry` on Run #30 (`藤田ことね【ガラクタロード】`, 3rd `172,111pt`, `current_evaluation=15603`): `keep_final` (`retry=False`, `expected_evaluation=14531.29`, `delta=-1071.71`, `SE=114.42`, `lower_gain=-1295.97`, `SS+ 0% · SSS 0% · worse 96%–100%`).
- Isolated `tmp_path` replay of `/tmp/run30_kotone_paused12_scene.json` with `resume_campaign="20261230-054519-初-legend-藤田ことね_ガラクタロード_"`: recovers verified 28/28 opening, plans `keep_final` tapping `"7"` (`[0.5, 0.88545]`), passes `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`test_review_resume.py`, `test_final_retry.py`, `test_road.py`, `test_actions_home.py`): `88 passed, 2 skipped, 173 deselected`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
Deploy to live controller and resume Live Run #30 on W18 `exam_ranking` to complete the run.
