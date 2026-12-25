# Agitato slot 20 campaign validation

This study follows the [second campaign](agitato-second-review.md) from the opening decision to the final result or an earlier failed exam. Every start counts. Winning one replay of an already strong final would answer a different question.

## Results from 512 independent starts

**The current policy missed all five targets.** Twelve campaigns ended at midterm. Of the 500 that reached the final, 174 failed it. The medal qualified in 421 of those 500, yet 129 of those qualifying decks still failed. The 48 that ended one card short are worth investigating, but improving card count alone cannot explain most failures.

| Measure | Observed | 95% interval | Target |
|---|---:|---:|---:|
| Pass | 326/512 · 63.67% | 59.42–67.72% | 90% |
| SS+ or higher | 82/512 · 16.02% | 13.09–19.44% | 60% |
| SSS or higher | 27/512 · 5.27% | 3.65–7.56% | 30% |
| SSS+ or higher | 0/512 | 0–0.74% | Repeated successes |
| Medal qualified across all starts | 421/512 · 82.23% | 78.68–85.29% | — |
| Medal qualified when equipped | 421/500 · 84.20% | 80.74–87.13% | 90% |

Mean evaluation was 15,341 including partial scores at midterm failure. The middle 80% ranged from 12,185 to 18,645. The best result was 22,392 with 685,309 exam points, 608 evaluation short of SSS+. The policy spent 3.45 redraws on average. These intervals describe sampling uncertainty under one simulator model. They exclude any error in how well that model represents live play.

The [512 saved results](../tools/exam/agitato_validation_baseline.jsonl) took 348 seconds on five workers on December 13, 2026. The baseline used the 14:31 JST simulator build with the corrected seven-card formation loaded separately before testing. It included the reconciled class and lesson rewards, lesson rounding, memory triggers and copy-specific training. The later experiments use a separate build and separate seeds.

## Which changes earned a larger test?

The [pilot](../tools/exam/archive/agitato/agitato_validation_pilot.jsonl) gave each approach the same 32 fresh starts. The integrated build first reproduced the five timing histories from the baseline build. No pilot reached SSS+.

| Approach | Pass | SS+ or higher | SSS or higher | Medal | Mean evaluation | Wall time |
|---|---:|---:|---:|---:|---:|---:|
| Current | 20 | 6 | 0 | 28 | 15,674 | 19 s |
| Cheapest qualifying card at the first shop | 23 | 6 | 2 | 32 | 16,193 | 20 s |
| Rank later choices by projected evaluation | 22 | 9 | 5 | 27 | 16,411 | 21 s |
| Forecast first-shop purchases | 20 | 5 | 1 | 30 | 15,919 | 39 s |

Only the cheapest purchase qualified for confirmation. Compared with current shopping it gained nine passes and lost six. Mean evaluation rose 519 points with a paired standard error of 588. The forecast took about twice as long as current shopping and lost one SS+ result. Its mean gain was 245 points with a standard error of 520.

Ranking later choices by projected evaluation gained three SS+ and five SSS results. The mean gain was 738 points with a standard error of 455. One fewer medal qualification ruled it out under the original criteria. The separate follow-up on 128 new starts was requested after seeing these gains. It is exploratory and cannot authorize adoption.

## Buying the cheapest qualifier on 512 fresh pairs

**Early buying cleared the medal target, with no reliable gain in passing or grades.** Across [512 new matched starts](../tools/exam/archive/agitato/agitato_validation_confirmation.jsonl), it turned 91 failures into passes and 78 passes into failures. It gained 58 SS+ outcomes and lost 67. The pilot's apparent improvement in mean evaluation did not repeat. Keep the current policy.

| Measure | Current | Buy early | Change ± paired standard error |
|---|---:|---:|---:|
| Pass | 319/512 | 332/512 | +2.54 ± 2.54 percentage points |
| SS+ or higher | 89/512 | 80/512 | −1.76 ± 2.18 percentage points |
| SSS or higher | 25/512 | 26/512 | +0.20 ± 1.25 percentage points |
| SSS+ or higher | 0/512 | 0/512 | No observed successes |
| Medal across all starts | 427/512 | 474/512 | +9.18 ± 1.86 percentage points |
| Mean evaluation | 15,487 | 15,331 | −156 ± 142 |

Midterm losses rose from four to 14. Among final entrants with the medal equipped, qualification rose from 427/508 (84.06%, 95% interval 80.62–86.98%) to 474/498 (95.18%, 92.93–96.74%). The number one card short fell from 52 to 17. The policy buys the cheapest legal qualifying card when available at the first early shop and leaves. That also changes later purchases and draws. These results do not isolate the value of one card or prove that qualifying helps every deck.

Five workers ran the control in 383 seconds and the early purchase in 287 seconds. Other jobs shared the host, so elapsed times cannot establish a policy speedup.

## Exploratory follow-up on later choices

On [128 new pairs](../tools/exam/archive/agitato/agitato_validation_exploratory.jsonl), ranking later choices by projected evaluation gained five passes (77 to 82) and five SS+ results (20 to 25). **The SSS gain reversed**, from seven SSS or higher under current play to four under the alternative. Neither reached SSS+. Qualification rose from 100 to 102 of 126 final entrants. Both approaches lost the same two midterms.

The paired changes were +3.91 percentage points for passes, +3.91 for SS+ and −2.34 for SSS, with standard errors of 4.76, 3.91 and 2.34 points respectively. Mean evaluation rose from 15,427 to 15,544, a gain of 117 with a standard error of 190. Sixty starts improved, 65 worsened and three tied. The size and direction of the scoring benefit remain uncertain. This comparison ran on one worker alongside confirmation and took 476 seconds for current play and 230 for the alternative.

## Dance lineup policy tests

The [Dance opening](agitato-support-levels.md#larger-check-on-512-matched-starts) uses 0017, memory 172 and the same level-60 rental. We rechecked eight of its published starts with the original simulator. All eight matched, including each week. Correcting class and outing choices and aligning the shopping and stamina thresholds with live play changed all eight histories. The original 24.61% SS+ rate describes the previous model. Each new comparison gets its own fresh control on the corrected model.

**The [Deck pilot](../tools/exam/archive/agitato/agitato_dance_deck.jsonl) earned a larger test.** Reconsidering card choices before accepting them raised passes from 21 to 25 and SS+ or higher from eight to 11 in 32 pairs. Both arms reached five SSS, with no SSS+. Medal qualification rose from 27 to 31 of 32. Average evaluation rose 637 points, with an approximate paired 95% interval from −301 to +1,575. The planner changed 92 of 186 choices. It took 19.03 seconds per simulated start against 4.30 for the control. The four-worker comparison took 196 seconds. This small sample leaves room for a loss or a gain.

The two confirmations used separate fresh starts on the same frozen simulator with corrected menus, before the later item changes. Both kept ordinary shopping, five available redraws, the recorded medal after a passed midterm, fixed exam order and one attempt per exam. Each change below compares a planner with its own control. The ranges are approximate paired 95% intervals. Rate differences are in percentage points. An absence of SSS+ in both arms leaves no variation to estimate a paired interval. [Reproduction instructions](../docs/setup.md#validate-the-dance-lineup-planners-offline) cover the offline setup.

### Late activity choices on 512 new pairs

**Keep the current activity choices.** The [late activity planner](agitato-activities.md) gained 39 passes and lost 40. It gained 35 SS+ finishes and lost 42. Among the [512 matched starts](../tools/exam/archive/agitato/agitato_dance_weekly_confirmation.jsonl), medal qualification reached 90.34% of finalists. Its 95% interval spans 87.45% to 92.61%. The observed difference from current play is small and uncertain. Even with a qualifying medal, 133 planner runs failed the final.

| Measure | Current | Late activity planner | Change (95% interval) |
|---|---:|---:|---:|
| Pass | 342/512 | 341/512 | −0.20 (−3.60 to +3.21) |
| SS+ or higher | 132/512 | 125/512 | −1.37 (−4.73 to +1.99) |
| SSS or higher | 40/512 | 34/512 | −1.17 (−3.34 to +0.99) |
| SSS+ | 0/512 | 0/512 | — |
| Medal across all starts | 452/512 | 458/512 | +1.17 (−0.93 to +3.27) |
| Medal when equipped | 452/507 | 458/507 | +1.18 (−0.93 to +3.30) |
| Mean evaluation | 15,997.28 | 15,910.21 | −87.07 (−256 to +82) |
| Seconds per simulated start | 2.793 | 6.335 | +3.54 (+3.37 to +3.71) |

Every pair matched through Week 10, including its midterm exam. The same five starts in each arm failed there. In Weeks 11 and 13 the planner changed 310 of 1,014 decisions across the 507 remaining starts. Both arms peaked at 22,943 evaluation, 57 points short of SSS+. Four workers ran the comparison in 1,204 seconds.

### Card choices on 128 new pairs

**The small pilot's scoring gain shrank.** In the [128-pair follow-up](../tools/exam/archive/agitato/agitato_dance_deck_confirmation.jsonl), reconsidering cards gained 24 passes and lost 17. It gained 19 SS+ and lost 15, but gained only seven SSS and lost 14. The uncertainty covers both gains and losses. The planner took longer on every start. Keep current card choices.

| Measure | Current | Card planner | Change (95% interval) |
|---|---:|---:|---:|
| Pass | 82/128 | 89/128 | +5.47 (−4.33 to +15.27) |
| SS+ or higher | 31/128 | 35/128 | +3.125 (−5.82 to +12.07) |
| SSS or higher | 15/128 | 8/128 | −5.47 (−12.45 to +1.51) |
| SSS+ | 0/128 | 0/128 | — |
| Medal across all starts | 106/128 | 112/128 | +4.69 (−1.01 to +10.38) |
| Medal when equipped | 106/126 | 112/127 | +4.06 (−1.51 to +9.64) |
| Mean evaluation | 15,994.90 | 16,060.65 | +65.75 (−489 to +620) |
| Seconds per simulated start | 3.005 | 12.237 | +9.23 (+8.68 to +9.78) |

The planner changed 371 of 739 decisions across all 128 starts. All comparisons completed. Each pair matched through Week 6. Two workers ran both arms in 994 seconds alongside the activity test. These are shared-host simulation costs. Live play also depends on screen reading and input delays.

## What was held fixed

The original second lineup uses five level-40 supports, a level-60 rental, the observed opening totals and the reconstructed memory abilities. The opening has seven cards before the first memory. The class can add 眠気. Picking it up depends on what the controller chooses.

Every successful midterm grants the recorded orange medal. At final entry, 21 or more R-or-higher cards qualify for basic removal and five turns of Good Condition. We count qualification for all starts and separately for every final entrant, including failures. We cannot tell from qualification alone how often that effect helps. The offer rate and value of alternatives in the game remain unknown.

The policy can spend up to five redraws and gets one exam attempt. The simulator uses two sampled deals for ordinary picks, eight search trials per lesson decision and 128 per exam decision. Some decisions such as the final venue comparison use a higher minimum. The simulated exam order is fixed. Offers, support events, opponent draws, memory identities and the exact timing of starting upgrades remain partly modeled. The earlier [96-run study](agitato-rerolls.md) used different equipment and reward rules, so a difference in rates cannot isolate a policy effect.

The [runbook](../docs/setup.md#validate-agitato-slot-20-offline) explains how to rerun the study. The [test design](../docs/architecture.md#held-out-agitato-campaigns) keeps timing runs, matched experiments and held-out validation separate. No game interaction or account spending is involved.
