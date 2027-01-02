# Wave 78I — Lesson over-skipping (`lesson_outcome` tie-break hierarchy, `verify_rest` extension, and `LESSON_ROLLOUTS = 64`)

**REJECTED** — Eliminated W12/W14/W16 replay over-skipping and lifted 4-loadout CRN lesson `PERFECT` rate from `90.6% → 93.2%` (Arm 1) / `94.3%` (Arm 2, W12 `92.1% → 98.0%`, W16 `85.4% → 89.4%`), but failed the promotion gate: joint paired `Δ Eval` was statistically indistinguishable from zero (`+36.55 ± 107.67`, `t=+0.34` Arm 1; `+51.67 ± 129.15`, `t=+0.40` Arm 2), `SS+` fell `128 → 122` in Arm 2, Final pass fell `233 → 229 / 230`, Sense `Agitato` dropped `−281.14 / −404.00` Eval (`SSS 34 → 29 / 28`), and clamping `hp_tie` above `hp_free_cap` on non-pre-exam weeks (`W4`, `W12`, `W14`) burned real carryover HP and more than doubled W13 `おでかけ` (`76 → 153 / 159`) while raising W8 `休む` (`33 → 59 / 55`). All Rust and Python heuristic changes were reverted; only this report and policy record remain.

## Goal and commit

Evaluate fixes for lesson over-skipping diagnosed in Research 78F-Prep on Hakusen W12 Da SP (`葛城リーリヤ【白線】-produce-lesson-1798778804.{config.json,jsonl}`), where Hakusen missed `PERFECT 400` (`346/400`, `−200..240` Eval) by skipping four playable hands (`キラメキ+`, `仕切り直し+`, `励まし+`/`手拍子+`, `盛り上げの基本+`) at `HP 20–26/36` (`8–14` HP above `hp_free_cap = 12`), with the same pathology hitting W14 (`3` skips at `HP 20–24/36` vs `hp_free_cap = 16`) and W16 (`5` skips up to `HP 33/36` vs `hp_free_cap = 11`, including skipping `ラブリーウインク+` `1,000` for `SKIP` `852` on `T8/9` by `2.7e-5` HP tie-break).

Base revision: `7b2b4b9d0ad05119742e80de6b1f90a3d50405d2`. Find the Wave 78I report commit with `git log -1 --format=%H -- docs/waves/wave-78i.md`.

## Root Cause and Tested Candidates

1. **`SEMIFAST_ROLLOUTS = 16` ÷ 4 actions = 4 rollouts/action neutered `verify_rest` (`POLICY[BATTLE-08]`):**
   - `server/gk/agent/road.py` capped live produce lessons at `SEMIFAST_ROLLOUTS = 16`, so `race_worker` exited at `rounds = 4` (`done_n >= cap`) on every 4-action hand.
   - `verify_rest` suppressed early elimination against `Action::Rest` for `rounds < 32`, but never extended `done_n` past `cap`, letting lucky 4-rollout `SKIP` streaks win (e.g., W12 `row[2]` `SKIP` led `キラメキ+` by `0.30` Eval at `rollouts = 4`, whereas 512-rollout ground truth favors `キラメキ+` by `+4.29` Eval, `250/252` vs `247/252` PERFECT).
2. **`hp_tie = 1e-3` dominated `perfect_tie = 1e-4` and ignored `hp_free_cap` & score margin (`POLICY[BATTLE-05]`):**
   - When all rollouts hit `score >= perfect_score`, `hp_tie = 1e-3 * (end_hp / (max_stamina + 1))` strictly beat `perfect_tie = 1e-4` even when `end_hp > hp_free_cap` and `hp_eval_above_cap == 0.0`.

Two incremental arms were tested against baseline `HEAD` (`Arm 0`):

- **Arm 1 (`lesson_outcome` tie-break hierarchy only, `crates/gk-exam/src/search.rs`):**
  - Extracted shared `lesson_hp_tie(end_hp, max_stamina, le)` (weight `5e-4`; clamped `end_hp` numerator at `le.hp_free_cap` whenever `le.hp_eval_above_cap <= 0.0`) and wired it into both `lesson_outcome` and `lesson_heuristic_value`.
  - Ordered equal-`E[Eval]` `lesson_outcome` tie-breakers as: `perfect_cushion_tie (1e-2)` > `perfect_tie (2e-3 * rem_turns / (max_turns + 1))` > cap-aware `hp_tie (5e-4)` > `drink_tie (1e-4 * rem_drinks)` > non-final `score_margin_tie (1e-4 * ((score - p) / p).clamp(0.0, 0.5))` > `fewer_plays_tie (1e-5 * (1 / (2 + cards_used)) / (max_turns + 1))`.
- **Arm 2 (Arm 1 + `verify_rest` rollout extension + live `LESSON_ROLLOUTS = 64`):**
  - Shared `VERIFY_REST_EXTEND_ROUNDS = 16`, `VERIFY_REST_ELIM_ROUNDS = 32`, and `lesson_verify_rest_margin(s, lesson_mode)` (`5.0` Eval unified / `0.1` legacy `hp_weight == 0.0`, reused by `race_worker` and `nested2_evaluate`).
  - In `race_worker`, when `done_n >= cap` on an unfinished hidden-draw non-final produce lesson and `Action::Rest` leads runner-up by `< rest_margin` while `rounds < VERIFY_REST_EXTEND_ROUNDS.div_ceil(workers)` and `done_n < 4 * cap`, narrowed `alive` (once `rounds >= 2`) to `[Rest, best non-Rest]` and continued paired rollouts up to `16` total paired rounds.
  - In `server/gk/agent/road.py`, added `LESSON_ROLLOUTS = 64` (up from `SEMIFAST_ROLLOUTS = 16`) for live produce lessons under `semifast`/`balanced`.

## Exact W12 / W14 / W16 Live Trace Replay

Replayed `/media/gakumas/data/road/traces/葛城リーリヤ【白線】-produce-lesson-1798778804.{config.json,jsonl}` (`W12`, `hp_free_cap = 12`, `32` search seeds per row), plus `W14` (`1798779260`, `hp_free_cap = 16`, `16` seeds) and `W16` (`1798779715`, `hp_free_cap = 11`, `16` seeds).

### Per-Turn `SKIP` Rate & `verify_rest` Verification (`Base` → `Arm 2`)

| Trace / Row | State (`HP / cap`) | Config | Base `SKIP` (`skip_r_min`) | Arm 2 `SKIP` (`skip_r_min`) | 512-Rollout Ground Truth |
|---|---|---|---:|---:|---|
| W12 `row[2]` T1 | `20/36` (`cap=12`) | `mt=8, mr=16, w=1` | `20/32` (`6`) | `17/32` (`6`, `max_r=16`) | `キラメキ+` (`250/252`, `+4.29` Eval) |
| W12 `row[5]` T3 | `22/36` (`cap=12`) | `mt=9, mr=16 / 64` | `1/32` (`4`) / `0/32` | `0/32` / `0/32` | `仕切り直し+` (`209/209`, `+0.31` Eval) |
| W12 `row[7]` T4 | `24/36` (`cap=12`) | `mt=8, mr=16 / 64` | `6/32` (`4`) / `0/32` | `2/32` (`max_r=11`) / `0/32` | `励まし+` (`+25.6` Eval on `mt=8`) |
| W12 `row[7]` T4 | `24/36` (`cap=12`) | `mt=9, mr=16` | `25/32` (`4`) | `7/32` (`skip_r_min=16`) | `SKIP` (`+0.30` Eval real `<cap` HP on `mt=9`) |
| W12 `row[8]` T5 | `26/36` (`cap=12`) | `mt=9, mr=16 / 64 w=4` | `1/32` (`4`) / `0/32` | `1/32` / `0/32` | `笑顔の基本+` (`40/40`, `+25.48` Eval) |
| W14 `row[11]` T6 | `22/36` (`cap=16`) | `mr=16 / 64` | `6/16` / `2/16` | `0/16` / `0/16` | Card plays cleanly beat `SKIP` |
| W14 `row[14]` T8 | `24/36` (`cap=16`) | `mr=16 / 64` | `5/16` / `0/16` | `0/16` / `0/16` | Card plays cleanly beat `SKIP` |
| W16 `row[4]` T2 | `23/36` (`cap=11`) | `mr=16 / 64` | `13/16` / `8/16` | `8/16` / `6/16` | Reduced surplus-HP `SKIP` |
| W16 `row[10]` T6 | `27/36` (`cap=11`) | `mr=16 / 64` | `10/16` / `0/16` | `0/16` / `0/16` | Card plays cleanly beat `SKIP` |
| W16 `row[13]` T7 | `29/36` (`cap=11`) | `mr=16 / 64` | `10/16` / `5/16` | `7/16` / `5/16` | Reduced surplus-HP `SKIP` |
| W16 `row[14]` T8 | `31/36` (`cap=11`) | `mr=16 / 64` | `9/16` / `1/16` | `1/16` / `1/16` | Eliminates `31/36` HP `2.7e-5` tie-break |

### Closed-Loop W12 Lesson Simulation from `row[2]` (`32` Seeds, `known = 0` to Search)

| Replay Regime | Budget | Base `PERFECT` / Mean / Min / Avg Skips | Arm 2 `PERFECT` / Mean / Min / Avg Skips |
|---|---|---|---|
| Exact live realized draw order | `mr=16` | `31/32 (96.9%)` / `422.4` / `386` / `2.50` | `32/32 (100.0%)` / `443.4` / `401` / `1.16` |
| Exact live realized draw order | `mr=64` | `32/32 (100.0%)` / `418.6` / `400` / `1.97` | `32/32 (100.0%)` / `446.9` / `400` / `1.28` |
| 32 independent deck shuffles | `mr=16` | `30/32 (93.8%)` / `424.3` / `374` / `2.62` | `32/32 (100.0%)` / `446.8` / `403` / `0.69` |
| 32 independent deck shuffles | `mr=64` | `31/32 (96.9%)` / `423.8` / `394` / `1.75` | `31/32 (96.9%)` / `435.8` / `394` / `0.97` |

Isolated single-threaded `dev-release` W12 CPU latency (`gk-exam` `-O3`, `w=1`): `mr=16` `6.07 ms/turn`, `mr=64` `17.22 ms/turn`.

## Held-Out 64-Seed 4-Loadout CRN Campaign Benchmark

All three arms ran `produce_sim` (`dev-release` `-O3`) on identical held-out seeds `78,900,000–78,900,063` across all 4 live loadouts (`256` runs per arm), `--deals 8 --exam-rollouts 128 --lesson-rollouts 16 --workers 4` at `nice -n 10`. Joint SE uses the 64 per-seed mean differences across the 4 loadouts (matching Wave 76J / 76T; pooled 256-run SEs are nearly identical: `±112.47` Base→Arm 1, `±129.34` Base→Arm 2, `±87.86` Arm 1→Arm 2).

Loadout SHA-256 prefixes: `loadout_hakusen.json` `289478d9067fdb46`, `loadout_kotone_sekaiichi.json` `441f918649c850a9`, `loadout_agitato.json` `dcf57664af7c8dde`, `loadout_kotone_garakuta.json` `138e08095c8c7f94`.

### Base (`HEAD`) → Arm 1 (`lesson_outcome` tie-break hierarchy)

| Loadout | Mean Eval | Paired Δ Eval ± SE (`t`, W–L–T) | SS+ | SSS | Fin Pass | PERFECT | Stat Sum (`Δ ± SE`) | Rests/run | Min HP | Wall / CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `白線` | `18,049.92 → 17,998.81` | `−51.11 ± 138.32` (`−0.37`, `25–33–6`) | `38 → 35` | `8 → 9` | `59 → 60` | `301/320 (94.1%) → 310/320 (96.9%)` | `5,054.8 → 5,063.5 (+8.8 ± 21.6)` | `0.08 → 0.25` | `9.33 → 8.20` | `2,701 → 1,240` / `938 → 907` |
| `世界一可愛い私` | `17,431.28 → 17,554.02` | `+122.73 ± 161.63` (`+0.76`, `30–27–7`) | `26 → 29` | `3 → 6` | `62 → 59` | `309/320 (96.6%) → 315/320 (98.4%)` | `4,931.3 → 4,943.0 (+11.7 ± 13.5)` | `0.00 → 0.16` | `12.44 → 8.80` | `1,875 → 1,034` / `967 → 947` |
| `Agitato` | `20,143.81 → 19,862.67` | `−281.14 ± 269.68` (`−1.04`, `28–30–6`) | `54 → 52` | `34 → 29` | `64 → 64` | `290/320 (90.6%) → 299/320 (93.4%)` | `5,054.4 → 5,056.8 (+2.3 ± 24.6)` | `0.23 → 0.30` | `9.48 → 8.70` | `1,435 → 988` / `1,204 → 1,136` |
| `ガラクタロード` | `15,441.05 → 15,796.78` | `+355.73 ± 288.73` (`+1.23`, `37–19–8`) | `10 → 12` | `2 → 3` | `48 → 46` | `254/314 (80.9%) → 266/317 (83.9%)` | `4,528.3 → 4,578.0 (+49.7 ± 61.8)` | `0.23 → 0.23` | `11.44 → 10.30` | `1,060 → 882` / `914 → 875` |
| **Joint (256)** | **`17,766.52 → 17,803.07`** | **`+36.55 ± 107.67`** (`+0.34`, `120–109–27`) | `128 → 128` | `47 → 47` | `233 → 229` | **`1,154/1,274 (90.6%) → 1,190/1,277 (93.2%)`** | `4,892.2 → 4,910.3 (+18.1 ± 16.9)` | `0.14 → 0.23` | `10.67 → 9.00` | `7,072 → 4,144` / `4,022 → 3,865 (−3.9%)` |

### Base (`HEAD`) → Arm 2 (Arm 1 + `verify_rest` rollout extension)

| Loadout | Mean Eval | Paired Δ Eval ± SE (`t`, W–L–T) | SS+ | SSS | Fin Pass | PERFECT | Stat Sum (`Δ ± SE`) | Rests/run | Min HP | Wall / CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `白線` | `18,049.92 → 18,033.89` | `−16.03 ± 205.50` (`−0.08`, `29–28–7`) | `38 → 37` | `8 → 10` | `59 → 59` | `301/320 (94.1%) → 307/317 (96.8%)` | `5,054.8 → 5,038.8 (−16.0 ± 48.6)` | `0.08 → 0.20` | `9.33 → 7.11` | `2,701 → 957` / `938 → 902` |
| `世界一可愛い私` | `17,431.28 → 17,705.80` | `+274.52 ± 149.01` (`+1.84`, `33–25–6`) | `26 → 28` | `3 → 6` | `62 → 62` | `309/320 (96.6%) → 319/320 (99.7%)` | `4,931.3 → 4,961.1 (+29.7 ± 13.0)` | `0.00 → 0.20` | `12.44 → 8.59` | `1,875 → 847` / `967 → 968` |
| `Agitato` | `20,143.81 → 19,739.81` | `−404.00 ± 299.06` (`−1.35`, `29–32–3`) | `54 → 49` | `34 → 28` | `64 → 64` | `290/320 (90.6%) → 300/320 (93.8%)` | `5,054.4 → 5,038.7 (−15.7 ± 28.3)` | `0.23 → 0.23` | `9.48 → 8.73` | `1,435 → 1,281` / `1,204 → 1,205` |
| `ガラクタロード` | `15,441.05 → 15,793.25` | `+352.20 ± 333.73` (`+1.06`, `39–22–3`) | `10 → 8` | `2 → 4` | `48 → 45` | `254/314 (80.9%) → 275/317 (86.8%)` | `4,528.3 → 4,643.4 (+115.1 ± 64.1)` | `0.23 → 0.25` | `11.44 → 9.62` | `1,060 → 1,188` / `914 → 872` |
| **Joint (256)** | **`17,766.52 → 17,818.19`** | **`+51.67 ± 129.15`** (`+0.40`, `130–107–19`) | `128 → 122` | `47 → 48` | `233 → 230` | **`1,154/1,274 (90.6%) → 1,201/1,274 (94.3%)`** | `4,892.2 → 4,920.5 (+28.3 ± 21.4)` | `0.14 → 0.22` | `10.67 → 8.52` | `7,072 → 4,274` / `4,022 → 3,947 (−1.9%)` |

*Incremental `Arm 1 → Arm 2` (`verify_rest` extension on top of Arm 1):* Joint `Δ Eval = +15.12 ± 77.14` (`t=+0.20`, `58W–42L–156T`), `PERFECT 1,190/1,277 (93.2%) → 1,201/1,274 (94.3%)`, `stat_sum +10.2 ± 14.2`, `W8 rests 59 → 55`, `Fin Pass 229 → 230`, `CPU +2.1%`. Per loadout: `白線 +35.08 ± 180.69 (15W–10L–39T)`, `世界一可愛い私 +151.78 ± 88.06 (16W–8L–40T, PERF 315→319/320)`, `Agitato −122.86 ± 218.80 (12W–11L–41T)`, `ガラクタロード −3.53 ± 190.00 (15W–13L–36T, PERF 266→275/317)`. Note: wall time differences across arms reflect concurrent live-box load; CPU time is the stable work metric.

### Joint `PERFECT` Rate by Week

| Week | Base | Arm 1 | Arm 2 |
|---|---:|---:|---:|
| W4 | `238/256 (93.0%)` | `247/256 (96.5%)` | `248/256 (96.9%)` |
| W7 | `228/256 (89.1%)` | `241/256 (94.1%)` | `242/256 (94.5%)` |
| W12 | `234/254 (92.1%)` | `243/255 (95.3%)` | `249/254 (98.0%)` |
| W14 | `237/254 (93.3%)` | `239/255 (93.7%)` | `235/254 (92.5%)` |
| W16 | `217/254 (85.4%)` | `220/255 (86.3%)` | `227/254 (89.4%)` |
| **Total** | **`1,154/1,274 (90.6%)`** | **`1,190/1,277 (93.2%)`** | **`1,201/1,274 (94.3%)`** |

## Root-Cause Diagnosis of the Rejection

Inspecting per-week lesson `end_hp` and activity choices explains why `+47` extra `PERFECT` lessons (`+28.3` `stat_sum`) produced only `+51.67 ± 129.15` Eval (`t=+0.40`) while hurting `SS+` (`128 → 122`), Final pass (`233 → 230`), and `Agitato` (`−404.00`):

| Metric (256 runs) | Base | Arm 1 | Arm 2 |
|---|---:|---:|---:|
| Mean lesson `end_hp` (`W4 / W7 / W12 / W14 / W16`) | `23.8 / 18.2 / 30.2 / 31.6 / 24.4` | `20.4 / 13.3 / 25.7 / 28.4 / 18.7` | `20.3 / 13.2 / 25.0 / 28.1 / 18.1` |
| **W8 `休む` (forfeiting W8 `相談`)** | `33 / 256 (12.9%)` | **`59 / 256 (23.0%)`** | **`55 / 256 (21.5%)`** |
| **W13 `おでかけ` (forfeiting `活動支給 +180P` / `相談`)** | `76 / 254 (29.9%)` | **`153 / 255 (60.0%)`** | **`159 / 254 (62.6%)`** |
| W13 `活動支給` / `相談` | `101 / 77` | `47 / 55` | `44 / 51` |

`crates/gk-produce/src/pick.rs::lesson_hp_continuation` returns `hp_eval_above_cap = 0.0` on **all** lesson weeks — not only pre-exam weeks (`W7..W9`, `W16..W17`) where the `+70%` pre-exam heal literally erases surplus HP above `free_cap = 11`, but also on early/mid weeks (`W4` `cap=12`, `W12` `cap=12`, `W14` `cap=16`) where `hp_eval_above_cap = 0.0` merely prevents real `eval_hp` from trading `PERFECT` for HP. Because Arm 1 & Arm 2 clamped `hp_tie` at `hp_free_cap = 12` whenever `hp_eval_above_cap <= 0.0` **and** elevated `perfect_tie (2e-3)` above `hp_tie (5e-4)` on every week:

1. On **W12**, finishing 1 turn earlier at `20 HP` beat finishing 1 turn later at `30 HP` (even though both hit `PERFECT` with equal `E[Eval]`). Dropping W12 `end_hp` from `30.2 → 25.0` pushed runs below the W13 `55%` (`20 HP`) `おでかけ` threshold twice as often (`76 → 159`, `+83` forced `おでかけ`s), draining `活動支給 (+180P)` and `相談` visits (`final_p_points` fell `110.7 → 68.4` on `白線`, `103.1 → 76.0` on `世界一可愛い私`, `102.5 → 87.6` on `Agitato`).
2. On **W4**, burning `3.5` carryover HP (`23.8 → 20.3`) propagated through W6 (`−6 HP`) into W7 (`18.2 → 13.2`), increasing W8 `休む` (`33 → 55..59`) and causing `Agitato` W10/W11 HP cascades (e.g., `seed=78900058` W4 `30→14` → W7 `15→7` → W11 forced `おでかけ` + `眠気` → `−4,958` Eval).

In contrast, `Arm 1 → Arm 2` isolated the `verify_rest` rollout extension cleanly: it added another `+1.1 pp` `PERFECT` (`93.2% → 94.3%`, W12 `95.3% → 98.0%`, W16 `86.3% → 89.4%`), `+15.12 ± 77.14` Eval (`58W–42L–156T`), and slightly **reduced** W8 rests (`59 → 55`) at `+2.1%` CPU.

## Verification

- **Pre-revert Arm 2 test suite:**
  - `cargo test -p gk-exam` (debug): `130 passed, 5 ignored, 1 known pre-existing failure` (`distill_incremental_base_matches_raw_single_across_battles`, `1.335e-5 > 1e-5`, identical to Wave 76J); `search_tests` `35/36` including new `wave78i_lesson_outcome_tiebreak_hierarchy_and_cap_aware_hp` and `wave78i_verify_rest_extends_close_rest_lead_past_low_rollout_cap`.
  - Python tests against Arm 2 `libgk_py.so`: `1,651 passed, 0 failed` (excluding the known pre-existing `test_real_stage_snapshots_value_and_search` `1784.699` diff from Wave 76J).
- **Post-revert final tree (zero Rust/Python diff):**
  - `cargo test --profile dev-release -p gk-exam -- --skip distill_incremental_base_matches_raw_single_across_battles`: `128 passed, 0 failed, 5 ignored, 1 skipped` (only the known pre-existing `distill_incremental_base_matches_raw_single_across_battles` `1.335e-5 > 1e-5` failure, identical to Wave 76J).
  - `python3 tools/check_policy_tags.py`: `89 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps (Wave 78J)

1. **Isolate `verify_rest` rollout extension + `LESSON_ROLLOUTS = 64`:** Benchmark `verify_rest` (`16` paired rounds when `Action::Rest` leads runner-up by `< 5.0` Eval on unfinished hidden-draw non-final lessons) **without** clamping `hp_tie` or elevating `perfect_tie` over `hp_tie` on non-pre-exam weeks (`W4`, `W12`, `W14`).
2. **Distinguish true `+70%` heal erasure from carryover weeks in `LessonUtility`:** Add an explicit `hp_tie_cap` (or `pre_exam_heal_erases_above_cap`) field in `LessonUtility` populated by `pick.rs::lesson_hp_continuation` so `hp_tie` is clamped **only** on pre-exam weeks (`W7..W9`, `W16..W17`) where the `+70%` heal genuinely erases HP above `free_cap`, while keeping full carryover HP tie-break preference on `W4`, `W12`, and `W14` (where HP above `12` directly prevents W8 `休む` and W13 `おでかけ`). Test on fresh matched seeds before reconsidering promotion.
