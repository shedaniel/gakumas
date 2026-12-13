# Lilja 【Agitato】 · Before the next Legend run

**Keep Dance as the comparison lineup. The 32-pair card planner pilot is inconclusive. Larger strategy trials are ongoing.** The live preset remains unchanged. The [last live campaign](agitato-second-review.md) took 9 h 59 min including downtime. After one free retry, Lilja finished sixth with **S, 13,607**.

| Workstream | Since the last report | Now and why | Next |
|---|---|---|---|
| [Automatic completion](produce-readiness.md) | Delayed replays improved from 0/32 to 32/32. Each completed the same 59 actions. | One route uses a synthetic Home, fills in resources before training and skips most battles. | Verify uninterrupted play through Home. |
| [State continuity](produce-agent.md#resuming-the-same-produce) | All 73 saved interruptions passed recovery checks. | For 12 other starts only the preceding checkpoint survived. | Verify recording before play. |
| [Speed](produce-timing-review.md#offline-controller-latency-check) | Processing 58 saved pages fell from 21.55 to 1.22 CPU seconds. All 218 entries matched. | This excludes OCR. All 80 moving-hand probes waited for stable cards. | Measure against the 30-minute goal. |
| [Simulator accuracy](agitato-simulator.md) | Updated class and outing menus, Week 8 rest and per-copy training. | Support timing and a 32-point Visual discrepancy remain uncertain. | Check reward timing. |
| [P-items](agitato-supports.md#which-missing-items-could-affect-agitato) | Four more items grant lasting upgrades. | All 1,129 entries parse. Effects remain incomplete for 315, none from Dance’s five supports. | — |
| [Week 11](agitato-activities.md) | An unreadable outing label no longer substitutes rest. Recovery uses 60% after midterm. | At 15 P, rest beat outing by 1,601 evaluation points across 24 pairs (+411 to +2,791). The live menu had 410 P. | Test 512 pairs across activity choices. |
| [Dance lineup](agitato-support-levels.md#larger-check-on-512-matched-starts) | SS+ rose from 82 to 126 of 512 starts. Evaluation gained 839 (+545 to +1,133). | Menu corrections changed all eight rechecked histories. The earlier 24.6% SS+ rate describes the old model. | Use fresh controls. |
| [Joint lineup search](agitato-support-levels.md#can-a-different-support-memory-and-challenge-item-improve-dance-early) | Screened 18 combinations. On 64 fresh pairs the challenger raised passes from 40 to 49 and evaluation by 943 (+175 to +1,710). | SS+ rose from 10 to 12, an uncertain +3.1 percentage points (−10.7 to +16.9). | Retest before adoption. |
| [Medal and shopping](agitato-validation.md#buying-the-cheapest-qualifier-on-512-fresh-pairs) | Buying the cheapest qualifier raised medal qualification among finalists from 84% to 95%. | SS+ fell from 89 to 80 of 512, an uncertain change. | Keep ordinary shopping. |
| [Card planner](agitato-validation.md#dance-lineup-policy-tests) | Changed 92 of 186 choices. SS+ rose from 8 to 11 of 32. SSS stayed at 5. | Evaluation gained 637 (−301 to +1,575). Simulation took 14.7 seconds longer per start. | Finish the 128-pair follow-up. |
| [Final evaluation](agitato-validation.md#exploratory-follow-up-on-later-choices) | Ranking later choices by projected evaluation gained five SS+ finishes but lost three SSS in 128 pairs. | Mean gain was 117 (−256 to +490). | Keep experimental. |
| [Fast final simulations](agitato-student.md) | A model trained on search decisions gained 104,492 exam points over the fast policy in 256 paired finals (+92,116 to +116,868). | Both decks closely resembled the same recorded deck. | Check unfamiliar decks. |
| Simulation targets | Earlier Dance results reached 73.6% pass, 24.6% SS+, 8.6% SSS and zero SSS+ in 512 starts. | Only medal qualification among finalists cleared its target, at 93.7% versus 90%. | Aim for 90% pass, 60% SS+, 30% SSS and repeated SSS+. |

The [Dance candidate](../tools/exam/agitato_dance_early.json) uses owned Lv50 0017 and #172 instead of 0115 and #54. The challenger replaces 新たな挑戦の成功ですわ！ with owned Lv55 次の桜の季節には。 (3-0005), #81 with #46 and メイクアップミラー with ビジュアルの教科書. Both assume the same Lv60 rental (0122). Neither is promoted.

Grade rates include higher grades and count every start. Simulations use one exam attempt. Live play permits one retry that replaces the original result. Intervals estimate 95% sampling uncertainty within each study. The lineup and planner studies predate the latest item fixes.

**Unattended completion remains unproven.** All 365 [readiness checks](../docs/setup.md#check-unattended-produce-readiness) passed offline with the updated simulator. A separate, overlapping set of 204 integration checks also passed. Count success only with [recorded evidence](../docs/setup.md#capture-produce-evidence-offline-for-later-review) from a single controller, no manual input, restarts or duplicate actions, memory generation and [verified Home](../docs/setup.md#verify-one-recorded-produce-exit-offline).
