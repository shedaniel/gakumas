# Agitato slot 20 campaign validation

This study follows the [second campaign](agitato-second-review.md) from the opening decision to the final result or an earlier failed exam. Every start counts. Winning one replay of an already strong final would answer a different question.

## What was held fixed

The second lineup uses five level-40 supports, a level-60 rental, the observed opening totals and the reconstructed memory abilities. The opening has seven cards before the first memory. The class can add 眠気. Picking it up depends on what the controller chooses.

Every successful midterm grants the recorded orange medal. At final entry, 21 or more R-or-higher cards qualify for basic removal and five turns of Good Condition. We count qualification for all starts and separately for every final entrant, including failures. We cannot tell from qualification alone how often that effect helps. The offer rate and value of alternatives in the game remain unknown.

The policy can spend up to five redraws and gets one exam attempt. The simulator uses two sampled deals for ordinary picks, eight search trials per lesson decision and 128 per exam decision. Some decisions such as the final venue comparison use a higher minimum. The simulated exam order is fixed. Offers, support events, opponent draws, memory identities and the exact timing of starting upgrades remain partly modeled. The earlier [96-run study](agitato-rerolls.md) used different equipment and reward rules, so a difference in rates cannot isolate a policy effect.

The [runbook](../docs/setup.md#validate-agitato-slot-20-offline) explains how to rerun the study. The [test design](../docs/architecture.md#held-out-agitato-campaigns) keeps timing runs, matched experiments and held-out validation separate. No game interaction or account spending is involved.
