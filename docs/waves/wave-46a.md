# Wave 46A — Sense (`センス`) Pure Heuristic Routing & Midterm `drink_reserve` (CRN Ablation)

1. **Goal**
   Test retiring `q_v2.npz` on Sense (`センス` / `Agitato`) via `should_use_heuristic_for_state` / `should_use_heuristic_for_deck` (Arm 1) and combining it with Wave 45A Hypothesis **H1** (Final-aware Midterm `drink_reserve` across `offer_weeks = [12, 14, 16]`, `hp_weight = 0.0`, Arm 2) in matched 50-run CRN (`--runs 50 --deals 16 --seed 42 --workers 6`) on `Agitato` A0 (`/media/gakumas/data/produce/loadout_agitato.json`), with Logic (`白線`, `Ume`) already on pure Heuristic (`Wave 42A` / `Wave 45A` Cand B).

2. **Commit SHA**
   **Reverted (CRN rejection) — docs-only commit** on branch `t3/wave-46a-sense-crn` (baseline `HEAD 75fdf380`). All Rust changes were cleanly reverted because neither Arm 1 nor Arm 2 cleared the promotion gate on `Agitato` A0.

3. **Arms Tested (`Agitato` A0, `--runs 50 --deals 16 --seed 42 --workers 6`)**
   - **Arm 0 (Baseline):** Current `HEAD 75fdf380` (`q_v2.npz` on Sense, Midterm `drink_weight = 0.0`).
   - **Arm 1 (Sense Pure Heuristic):** Routed `センス` alongside `ロジック` in `should_use_heuristic_for_state` (`crates/gk-exam/src/search.rs`) and `should_use_heuristic_for_deck` (`crates/gk-produce/src/pick.rs`), leaving only `アノマリー` on `q_v2.npz`; Midterm `drink_weight = 0.0`.
   - **Arm 2 (Sense Pure Heuristic + H1 Midterm `drink_reserve`, `hp_weight = 0.0`):** Arm 1 plus per-slot `BattleUtility::{has_drink_value, drink_eval_for_slots, eval_for_drinks, eval_interior_for_drinks}`, Final-aware Midterm `drink_reserve` (`offer_weeks = [12, 14, 16]`, `+80` Midterm #1 stat projection), and `sim.rs::run_exam` Midterm `drink_values` attachment.

4. **Verification / Matched 50-Run CRN Results**

| Arm / Idol | Mean Eval ± SE | Paired Δ ± SE (vs Arm 0) | t | W–L–T | Lesson PF% | Mid #1% (Pass%) | Mid Drk Left | W18 Final Drk | Mean Final Pt | `>=SS+` | `>=SSS` | Wall Time |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Arm 0 (Base `q_v2`)** · `Agitato` A0 | `19,827.1 ± 325.8` | — | — | — | `94.0%` (`235/250`) | `96%` (`100%`) | `0.00` | `2.72` | `403,091` | `82%` | `50%` | `378.5 s` |
| **Arm 1 (Sense Heur)** · `Agitato` A0 | `19,202.7 ± 298.0` | **`-624.4 ± 376.4`** | `-1.66` | `19–31–0` | `92.8%` (`232/250`) | `98%` (`100%`) | `0.00` | `2.80` | `359,456` (`-43,635`) | `78%` | `38%` | **`188.0 s`** (`2.01×`) |
| **Arm 2 (Sense Heur + H1)** · `Agitato` A0 | `18,894.2 ± 448.8` | **`-932.9 ± 532.5`** | `-1.75` | `18–32–0` | `91.9%` (`227/247`) | `96%` (`98%`) | `0.70` | `2.92` | `361,082` (`-42,009`) | `70%` | `42%` | `207.3 s` (`1.83×`) |
| *Arm 2 vs Arm 1 (H1 isolated on Sense Heur)* | `19,202.7 → 18,894.2` | `-308.5 ± 445.9` | `-0.69` | `16–27–7` | `92.8% → 91.9%` | `98% → 96%` | `0.00 → 0.70` | `2.80 → 2.92` | `+1,626` (`t=+0.07`) | `78% → 70%` | `38% → 42%` | `+19.3 s` |

*Logic reference (identical to Arm 2 on Logic under Wave 42A Heuristic routing, from [Wave 45A](wave-45a.md) Cand B, `--runs 50 --deals 16 --seed 42`):* `白線` H2 `+262.3 ± 154.7` (`t=+1.70`, `>=SS+ 42% → 50%`), `Ume` Riceball `+179.0 ± 282.6` (`t=+0.63`). Even pooling Logic + Sense Arm 2 (`n=150`) gives `-163.9` Eval mean (`-932.9 + 262.3 + 179.0 = -491.6 / 3`), failing the 3-idol gate.

### Root-Cause Diagnosis: WHERE Sense `weights_for` Lags `q_v2.npz`

1. **Eval Decomposition (`Arm 1 − Arm 0 = -624.4`):**
   - `final_eval`: **`-354.1`** (`Final Pt 403,091 → 359,456`, `-43,635 ± 23,091`, `t = -1.89`)
   - `rank_bonus`: **`-120.0`** (Final #1 dropped `50% → 38%`, `25 → 19`)
   - `stats_eval`: **`-136.5`** (`stat_sum 5,114.4 → 5,049.4`, `-65.0` stats)
   - `midterm_eval`: **`-13.8`** (`Mid Pt 94,948 → 80,722`, `-14,226 ± 5,802`, `Mid #1 96% → 98%`)

2. **Primary Blindspot (75% of the Eval Gap): `eval_triggers_val` Prices Trigger `ExtraPlay` & `Draw` at `0.0`**
   - In `crates/gk-exam/src/search.rs::eval_triggers_val` (`L1143–1226`), `Trigger.then` handles `Gain`, `Score`, `ScorePct`, and `Buff("score_boost")` — while **`Effect::ExtraPlay` and `Effect::Draw` fall through to `_ => {}` (`0.0`)**.
   - As a result, `最高傑作` (`cost: good 5`, `trigger(turn_start, turns=3): [gain good +1; gain focus +1; draw 2; extra_play]`) pays a huge immediate `-5 × good` penalty in `value_timed` while receiving **`0.0` credit for `+3` extra plays and `+6` draws**.
   - Under Sense Heuristic coupled rollouts (`pick.rs`), `Agitato` **rejected `最高傑作` 29 times (`39 → 10`)** and drafted `完全無欠` (`0 → 16`, `+16`) or `王者の風格` (`4 → 12`, `+8`) on the Legend card pick instead.
   - **Stratifying all 50 seeds by `最高傑作` in `final_deck` proves this is the dominant gap:**
     - **Both Arm 0 and Arm 1 have `最高傑作` (`n=9`):** Sense pure Heuristic **beats `q_v2.npz` by `+144.1` Eval and `+22,654` Final Pt** while running **`2.01×` faster**!
     - **Only Arm 0 (`q_v2`) has `最高傑作` (`n=30`, `60%` of seeds):** Heuristic loses **`-779.1` Eval and `-61,522` Final Pt** (`30/50 × -779.1 = -467.5` Eval = **75%** of the entire `-624.4` deficit).
     - Neither has it (`n=10`): `-483.8` Eval (`-32,562` Final Pt); only Arm 1 has it (`n=1`): `-4,307.0` Eval.

3. **Secondary Blindspots in `value_timed` (`crates/gk-exam/src/search.rs:1617–1665`):**
   - `PctKind::Add(Resource::Good)` (`なりきりデビル`: `cost focus 2; buff add_good 2 for 2 turns; delayed gain good +3`), `PctKind::Gain(Resource::Good)`, `PctKind::BoostGood`, and `PctKind::BoostFocus` all hit `_ => {}` (`0.0`), driving `なりきりデビル` drafts down `39 → 27 (-12)` alongside `衝動` (`15 → 2`, `-13`) and `スリリング` (`39 → 29`, `-10`).
   - Unlike Logic (Wave 17A dynamic `weights_for`), Sense still uses static `PlanWeights::sense()` (`good=80.0`, `stamina=2.5`, `low=-12.48`).

4. **Lesson HP Bleed → Extra Rests & Fewer Consults (`stats_eval -136.5`):**
   - W7 `end_hp` fell `17.1 → 13.5` (`-3.6` HP) and W4 `end_hp` fell `22.8 → 21.3` (`Lesson PF 94.0% → 92.8%`), forcing `+8` extra `休む` rests (`15 → 23`, `0.30 → 0.46`/run) and `+16` extra `おでかけ` (`38 → 54`), crowding out `-15` `相談` (`133 → 118`), `-8` SP lessons (`162 → 154`), and `-0.50` deletes/run (`1.88 → 1.38`, leaving `+19` more `基本` cards in Final decks).

5. **Why H1 Midterm `drink_reserve` Still Did Not Help `Agitato` Even Under Pure Heuristic (`Arm 2 vs Arm 1 = -308.5 ± 445.9`):**
   - On `Agitato`, Arm 2 raised `Midterm Drk Left` (`0.00 → 0.70`) and `W18 Final Drk` (`2.80 → 2.92`), but triggered 1 Midterm fail (seed 48: `15,310 → 9,793 Pt`, rank 4, `-11,919` Eval). Even excluding seed 48 (`n=49`), `ΔEval = -71.5 ± 385.5` (`t = -0.19`, `16W–26L–7T`), and the 26 seeds that actually saved `>=1` Midterm drink averaged `-98.2` Eval — confirming that `Agitato` already enters W18 Final near drink capacity (`2.72–2.80 / 3.00`) without needing Midterm drink hoarding.

5. **Next Steps**
   - **Wave 46B (High-ROI Sense Heuristic Fix):** Fix the two exact `gk-exam` blindspots in `crates/gk-exam/src/search.rs`:
     1. Price `Effect::ExtraPlay` and `Effect::Draw` inside `eval_triggers_val` (so `最高傑作`'s 3-turn `draw 2; extra_play` trigger is properly valued against its `good 5` cost).
     2. Price `PctKind::Add(Resource::Good)` / `PctKind::Gain(Resource::Good)` / `PctKind::BoostGood` / `PctKind::BoostFocus` in `value_timed` (so `なりきりデビル` and Sense buff cards are accurately valued).
     Re-test Sense pure Heuristic on `Agitato` A0 in 50-run CRN — with `最高傑作` drafting restored, Heuristic has a clear path to **beating `q_v2.npz` at `2×` the speed**!
   - **Midterm `drink_reserve` (H1):** Keep disabled on Sense (`Agitato` already hits `2.72–2.80` W18 drinks); if revisited, scope exclusively to Logic (`ロジック`, where `白線` gained `+262.3 ± 154.7`, `t=+1.70`, `>=SS+ 42% → 50%`).
