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

The [pilot](../tools/exam/agitato_validation_pilot.jsonl) gave each approach the same 32 fresh starts. The integrated build first reproduced the five timing histories from the baseline build. No pilot reached SSS+.

| Approach | Pass | SS+ or higher | SSS or higher | Medal | Mean evaluation | Wall time |
|---|---:|---:|---:|---:|---:|---:|
| Current | 20 | 6 | 0 | 28 | 15,674 | 19 s |
| Cheapest qualifying card at the first shop | 23 | 6 | 2 | 32 | 16,193 | 20 s |
| Rank later choices by projected evaluation | 22 | 9 | 5 | 27 | 16,411 | 21 s |
| Forecast first-shop purchases | 20 | 5 | 1 | 30 | 15,919 | 39 s |

Only the cheapest purchase qualified for confirmation. Compared with current shopping it gained nine passes and lost six. Mean evaluation rose 519 points with a paired standard error of 588. The forecast took about twice as long as current shopping and lost one SS+ result. Its mean gain was 245 points with a standard error of 520.

Ranking later choices by projected evaluation gained three SS+ and five SSS results. The mean gain was 738 points with a standard error of 455. One fewer medal qualification ruled it out under the original criteria. The separate follow-up on 128 new starts was requested after seeing these gains. It is exploratory and cannot authorize adoption.

## Buying the cheapest qualifier on 512 fresh pairs

**Early buying cleared the medal target, with no reliable gain in passing or grades.** Across [512 new matched starts](../tools/exam/agitato_validation_confirmation.jsonl), it turned 91 failures into passes and 78 passes into failures. It gained 58 SS+ outcomes and lost 67. The pilot's apparent improvement in mean evaluation did not repeat. Keep the current policy.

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

On [128 new pairs](../tools/exam/agitato_validation_exploratory.jsonl), ranking later choices by projected evaluation gained five passes (77 to 82) and five SS+ results (20 to 25). **The SSS gain reversed**, from seven SSS or higher under current play to four under the alternative. Neither reached SSS+. Qualification rose from 100 to 102 of 126 final entrants. Both approaches lost the same two midterms.

The paired changes were +3.91 percentage points for passes, +3.91 for SS+ and −2.34 for SSS, with standard errors of 4.76, 3.91 and 2.34 points respectively. Mean evaluation rose from 15,427 to 15,544, a gain of 117 with a standard error of 190. Sixty starts improved, 65 worsened and three tied. The size and direction of the scoring benefit remain uncertain. This comparison ran on one worker alongside confirmation and took 476 seconds for current play and 230 for the alternative.

## Dance lineup policy tests

The [Dance opening](agitato-support-levels.md#larger-check-on-512-matched-starts) uses 0017, memory 172 and the same level-60 rental. We rechecked eight of its published starts with the original simulator. All eight matched, including each week. Correcting class and outing choices and aligning the shopping and stamina thresholds with live play changed all eight histories. The original 24.61% SS+ rate describes the previous model. Each new comparison gets its own fresh control on the corrected model.

**The [Deck pilot](../tools/exam/agitato_dance_deck.jsonl) earned a larger test.** Reconsidering card choices before accepting them raised passes from 21 to 25 and SS+ or higher from eight to 11 in 32 pairs. Both arms reached five SSS, with no SSS+. Medal qualification rose from 27 to 31 of 32. Average evaluation rose 637 points, with an approximate paired 95% interval from −301 to +1,575. The planner changed 92 of 186 choices. It took 19.03 seconds per simulated start against 4.30 for the control. The four-worker comparison took 196 seconds. This small sample leaves room for a loss or a gain.

The [late activity planner](agitato-activities.md) compares eligible activities in Weeks 11 and 13. The primary test reserves 512 separate matched starts, with the first ten weeks and midterm held identical. The Deck follow-up reserves another 128 independent pairs. Both retain the ordinary shop policy, five redraws and one attempt per exam. All results are offline. [Reproduction instructions](../docs/setup.md#validate-the-dance-lineup-planners-offline) cover the scripts and assumptions.

## What was held fixed

The second lineup uses five level-40 supports, a level-60 rental, the observed opening totals and the reconstructed memory abilities. The opening has seven cards before the first memory. The class can add 眠気. Picking it up depends on what the controller chooses.

Every successful midterm grants the recorded orange medal. At final entry, 21 or more R-or-higher cards qualify for basic removal and five turns of Good Condition. We count qualification for all starts and separately for every final entrant, including failures. We cannot tell from qualification alone how often that effect helps. The offer rate and value of alternatives in the game remain unknown.

The policy can spend up to five redraws and gets one exam attempt. The simulator uses two sampled deals for ordinary picks, eight search trials per lesson decision and 128 per exam decision. Some decisions such as the final venue comparison use a higher minimum. The simulated exam order is fixed. Offers, support events, opponent draws, memory identities and the exact timing of starting upgrades remain partly modeled. The earlier [96-run study](agitato-rerolls.md) used different equipment and reward rules, so a difference in rates cannot isolate a policy effect.

The [runbook](../docs/setup.md#validate-agitato-slot-20-offline) explains how to rerun the study. The [test design](../docs/architecture.md#held-out-agitato-campaigns) keeps timing runs, matched experiments and held-out validation separate. No game interaction or account spending is involved.
