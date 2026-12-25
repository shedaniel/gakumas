# Wave 45A — Final-Aware Midterm Drink Reserve & Non-Zero Midterm `hp_weight` (CRN Ablation)

1. **Goal**
   Test Wave 44A Hypotheses **H1** (Final-aware Midterm `drink_reserve` pricing held W10 drinks for W18 Final carry-over across `offer_weeks = [12, 14, 16]`) and **H3** (non-zero Midterm `hp_weight = marginal_hp_eval(w = 11)` accounting for zero post-Midterm HP recovery) in `crates/gk-produce/src/pick.rs`, `crates/gk-produce/src/sim.rs`, and `crates/gk-exam/src/{state,search}.rs`, validated via matched 50-run CRN (`--runs 50 --deals 16 --seed 42 --workers 6`) across all 3 idols (`Agitato` A0 with `q_v2.npz`, `白線` H2 pure Heuristic, `Ume` Rolling Riceball pure Heuristic).

2. **Commit SHA**
   **Reverted (CRN rejection) — docs-only commit** on branch `t3/midterm-drink-reserve` (baseline `HEAD 4c309945`). Code changes were cleanly reverted because neither H1+H3 nor H1-only cleared the 3-idol promotion gate.

3. **Candidates Tested**
   - **Candidate A (H1 + H3):**
     - `gk-exam`: added per-slot `BattleUtility::eval_for_drinks` / `eval_interior_for_drinks` / `has_drink_value` and updated `terminal_utility`, `exam_interior_utility`, `value`/`value_timed` `W_DRINK_HOLD` guard, and `rollout_actions_distilled`.
     - `gk-produce`: priced Midterm `hp_weight = marginal_hp_eval(w = 11, ...)` in `battle_utility_for_exam_with_hp`; fixed `drink_reserve` for `final_exam && week == midterm` (`offer_weeks = [12, 14, 16]`, excluding Midterm itself from drink rewards, plus `+80` Midterm #1 stat projection); attached Final-aware `drink_values` in `sim.rs::run_exam` (and live `produce.py` / `road.py`).
   - **Candidate B (H1 only, `hp_weight = 0.0`):**
     - Kept Final-aware Midterm `drink_reserve` (`drink_values`) and reverted Midterm `hp_weight` to `0.0` to isolate H1 from H3.
   - **Candidate C (H1 + per-slot `rollout_actions_distilled`, tested on `Agitato`):**
     - Retained `hp_weight = 0.0` and changed `rollout_actions_distilled` to filter interior `Action::Drink(slot)` per slot (`values[slot] <= 0.0` remains playable) instead of banning all interior drinks whenever any slot has `drink_value > 0`.

4. **Verification / Matched 50-Run CRN Results (`--runs 50 --deals 16 --seed 42 --workers 6`)**

| Candidate / Idol | Mean Eval (Base → Cand) | Paired Δ ± SE | t | W–L–T | Mid #1% | Mid Drk Left | Mid End HP | W18 Final Drk | Mean Final Pt | `>=SS+` | `>=SSS` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Cand A (H1+H3)** · `Agitato` A0 (`q_v2`) | `19,827.1 → 19,707.4` | `-119.7 ± 283.4` | `-0.42` | `21–29–0` | `96% → 96%` | `0.00 → 0.80` | `21.5 → 32.7` | `2.72 → 2.60` | `403,091 → 391,758` | `82% → 82%` | `50% → 50%` |
| **Cand A (H1+H3)** · `白線` H2 (Heur) | `17,597.8 → 17,795.8` | `+198.0 ± 227.7` | `+0.87` | `27–23–0` | `98% → 86%` | `0.00 → 0.14` | `18.6 → 33.8` | `2.94 → 2.88` | `275,307 → 292,036` | `42% → 44%` | `18% → 16%` |
| **Cand A (H1+H3)** · `Ume` Riceball (Heur) | `16,634.3 → 15,572.2` | **`-1,062.1 ± 407.3`** | **`-2.61`** | `15–35–0` | **`84% → 44%`** | `0.00 → 0.08` | `18.2 → 32.6` | `2.31 → 2.36` | `251,741 → 232,948` | `28% → 16%` | `12% → 10%` |
| **Cand A Pooled (n=150)** | `18,019.8 → 17,691.8` | **`-328.0 ± 186.0`** | **`-1.76`** | `63–87–0` | — | — | — | — | — | — | — |
| **Cand B (H1 only)** · `Agitato` A0 (`q_v2`) | `19,827.1 → 19,299.6` | `-527.5 ± 408.2` | `-1.29` | `20–28–2` | `96% → 98%` | `0.00 → 0.82` | `21.5 → 21.4` | `2.72 → 2.60` | `403,091 → 380,554` | `82% → 72%` | `50% → 42%` |
| **Cand B (H1 only)** · `白線` H2 (Heur) | `17,597.8 → 17,860.2` | `+262.3 ± 154.7` | `+1.70` | `22–13–15` | `98% → 98%` | `0.00 → 0.46` | `18.6 → 19.1` | `2.94 → 2.90` | `275,307 → 286,166` | `42% → 50%` | `18% → 18%` |
| **Cand B (H1 only)** · `Ume` Riceball (Heur) | `16,634.3 → 16,813.3` | `+179.0 ± 282.6` | `+0.63` | `19–14–17` | `84% → 86%` | `0.00 → 0.14` | `18.2 → 19.6` | `2.31 → 2.34` | `251,741 → 251,253` | `28% → 22%` | `12% → 12%` |
| **Cand B Pooled (n=150)** | `18,019.8 → 17,991.0` | `-28.7 ± 174.6` | `-0.16` | `61–55–34` | — | — | — | — | — | — | — |
| **Cand C (H1 + per-slot distilled)** · `Agitato` A0 | `19,827.1 → 19,294.0` | `-533.1 ± 404.5` | `-1.32` | `20–26–4` | `96% → 98%` | `0.00 → 0.88` | `21.5 → 21.6` | `2.72 → 2.64` | `403,091 → 377,513` | `82% → 72%` | `50% → 42%` |

### Root-Cause Diagnosis

1. **Why H3 (`hp_weight = marginal_hp_eval(w=11)`) Failed Decisively:**
   - Baseline post-Midterm `休む` rests (W11–W16) are already **`0/50`** on both `Agitato` and `白線`, and total rests/run stayed bit-identical (`0.30 / 0.14 / 0.22`) under Candidate A.
   - Linear `hp_weight = 14–22` Eval/HP caused severe Midterm HP hoarding (`end HP 18–22 → 32.6–33.8`), directly causing **100% of the Midterm #1 rank drops** on `白線` (`7/7` rank-drop seeds saved `0` drinks, ending at `27–36 HP`) and `Ume` (`20/20` rank-drop seeds saved `0` drinks, mean end HP `15.9 → 32.3`), and incentivizing burning 0-HP drinks to skip HP-costing cards.
   - On `Agitato`, inflated W10 end HP (`32.7`) also shifted W11/W13 `recommend_week_action` from `おでかけ` (`38 → 9`) to `相談` (`16 → 42`), losing `-291.6` Eval on the 28 shifted seeds vs `+99.0` on the 22 unchanged seeds. This independently confirms the 2026-12-12 finding in [docs/architecture.md](../architecture.md).

2. **Why H1 (`drink_reserve` in Midterm) Was Split by Rollout Policy & Did Not Lift W18 Final Drinks on `Agitato`:**
   - **Logic (Heuristic rollouts) gained `+220.7 ± 160.3` pooled (`t=+1.38`, `n=100`):** `白線` gained `+262.3 ± 154.7` (`t=+1.70`, `>=SS+ 42% → 50%`, `+493.2` mean Δ on the 20 seeds saving `>=1` drink) with zero Midterm #1 regression (`98% → 98%`). `Ume` gained `+179.0 ± 282.6` (driven by 1 Midterm pass flip on seed 48, `+11,611` Eval = `+232` mean; the 7 seeds saving `>=1` drink averaged `-640.9`).
   - **Sense `Agitato` (`q_v2.npz`) regressed `-527.5` (Cand B) / `-533.1` (Cand C):**
     - `q_v2.npz` outputs raw exam Q-values without drink-continuation pricing, so suppressing interior drinks in `rollout_actions_distilled` (even per-slot in Cand C) degrades Midterm playout quality (`94,948 → 69,377 Pt`) and shifts post-Midterm trajectories even on seeds that save `0` drinks (`-523.6` mean Δ on 0-saved seeds vs `-529.8` on `>=1`-saved seeds).
     - Baseline `Agitato` already enters W18 Final with **`2.72 / 3.00`** drinks via W12/W14/W16 lessons and W11/W13/W17 venues; drinks carried out of Midterm (`0.82–0.88`) were frequently consumed during W12–W16 lessons, resulting in slightly *fewer* W18 Final drinks (`2.72 → 2.60/2.64`) and fewer top Final bottles (`厳選初星マキアート 15 → 10`, `初星ホエイプロテイン 12 → 9`).

5. **Next Steps**
   - Keep `battle_utility_for_exam` at `hp_weight = 0.0, drink_weight = 0.0, drink_values = None` (do **not** retry linear `marginal_hp_eval(w=11)` in Midterm).
   - If revisiting Midterm drink carry-over in a future wave, scope it either to **Heuristic-routed exams only** (where `白線` showed `+262.3 ± 154.7`, `t=+1.70`, `>=SS+ +8%`) or pair it with a drink-aware `q_v3` distilled value head so `rollout_actions_distilled` does not need hard interior drink suppression, and investigate W12–W16 lesson drink spending so carried Midterm SSR drinks actually reach W18 Final.
   - Prioritize Wave 44A **H2** (eliminating `<30k` / 2nd-place Midterm tail on `Ume` and live `白線` via W1–W9 deck/custom quality).
