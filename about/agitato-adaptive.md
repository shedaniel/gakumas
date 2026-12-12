# Does spending extra deals on close offers help?

[Reproduce the comparison](../docs/setup.md#compare-adaptive-and-fixed-offer-budgets) · [Original screening check](agitato-offer-check.md) · [Turn search](agitato-search.md)

**Keep the live budget unchanged.** More deals made the W15 and W16 picks much more consistent. A fixed 214 deals per card did about as well as deciding when to stop. Neither showed a clear improvement in the chance of reaching SS+ (18,000 evaluation points). These results concern two pages on one reconstructed final.

## What did the extra work buy?

Each row uses 512 fresh blocks per page. Cost counts a single quick simulation of one candidate as one deal. “Same pick” compares two independent screenings. The reference is the highest mean on a separate 8,192 quick deals. The last two columns use fresh searched finals.

| Deals per card | Mean cost per page | Same pick | Reference first | Reference last | Final points | SS+ |
|---|---:|---:|---:|---:|---:|---:|
| Fixed 32 | 96 | 40.4% | 54.8% | 15.7% | 254,358 | 37.08% |
| Adaptive 32–256 | 640.5 | 74.5% | 85.6% | 3.3% | 258,261 | 38.36% |
| Fixed 214 | 642 | 74.4% | 85.5% | 3.7% | 258,191 | 38.35% |
| Fixed 256 | 768 | 76.5% | 86.9% | 2.4% | 258,437 | 38.41% |

The adaptive screen put the reference last on 19/512 W15 and 15/512 W16 decisions, down from 76 and 85. An eliminated rival counts as last. The screen stopped at 32, 64 and 128 deals on 56, 70 and 100 of the 1,024 decisions. **798 reached the cap.** That saved 16.6% of the work compared with always using 256, at a cost of 1.27 percentage points of reference agreement (95% interval 0.49 to 2.15).

| Paired change | Same pick, percentage points | SS+, percentage points | Evaluation points | Final points |
|---|---:|---:|---:|---:|
| Adaptive minus 32 | +34.10 (+30.47 to +37.53) | +1.28 (−1.33 to +3.89) | +71 (−20 to +163) | +3,903 (−557 to +8,404) |
| Adaptive minus 214 | +0.06 (−3.01 to +3.01) | +0.01 (−0.21 to +0.26) | +1 (−7 to +10) | +70 (−341 to +559) |
| Fixed 214 minus 32 | +34.04 (+30.42 to +37.75) | +1.27 (−1.27 to +3.80) | +70 (−18 to +160) | +3,834 (−492 to +8,320) |

Top-three finishes changed by −0.10 percentage points (−1.96 to +1.68) for adaptive versus 32. Rerunning the first 16 blocks per page incrementally took 38 ms per page at 32, 195 ms adaptive and 195 ms at 214. All 96 decisions reproduced their cached rankings and costs. These are single-worker wall times on a shared host for the three candidate decks only. They exclude setup, a separate no-pick deck used by the full picker for comparisons, and live screen handling.

**Near the old cost**, a shorter adaptive screen averaged 103.5 deals per page versus 96 for fixed 32 and 102 for fixed 34. Across 3,640 blocks per page, it matched the reference 56.5% of the time versus 55.5% and 55.7%. Its SS+ change against 32 was +0.04 percentage points (−0.07 to +0.17), and against 34 was +0.03 (−0.07 to +0.15). The shorter screen still ranked the reference last on 16.0% of decisions.

## Which card is best?

The two quick leaders also led on this sample of searched deals. The final column shows how often each option led on SS+ rate when resampling the 96 paired searches, splitting ties. It describes sensitivity to the sample, without assigning a probability that the card is truly best.

| Week | Card | Quick mean | Searched mean | SS+ out of 96 | Share leading on SS+ |
|---|---|---:|---:|---:|---:|
| 15 | 準備運動+ | 129,665 | 247,157 | 34 | 15.1% |
| 15 | 天真爛漫 | 136,270 | 265,349 | 39 | 60.7% |
| 15 | 飛躍+ | 127,775 | 251,588 | 36 | 24.2% |
| 16 | バズワード | 129,665 | 247,157 | 34 | 34.6% |
| 16 | 大声援 | 130,630 | 243,698 | 29 | 4.9% |
| 16 | 静かな意志 | 137,929 | 254,863 | 36 | 60.5% |

天真爛漫 led 飛躍+ by 3.13 percentage points on SS+ (−8.33 to +14.58). 静かな意志 led バズワード by 2.08 (−10.44 to +15.63). Both quick leaders won every bootstrap of the quick reference means. The remaining uncertainty lies in how those rankings translate to grades under search.

## What was tested

These are the [same two offers and 25-card final](agitato-offer-check.md#what-changed-in-each-replay). Each comparison changes one slot and keeps the other week as played. Neither recorded choices nor search results guide the screen. Rust ranks by mean q_v2 final score. All surviving cards get the same new deal seeds. At each checkpoint, compare the current leader with each rival using the sample standard deviation of their **paired score differences** divided by the square root of the deal count.

* Stop when the leader beats every rival by more than 1.65 such standard errors. Otherwise drop only rivals more than 2.5 behind and add deals to the rest. At the cap, take the highest remaining mean. Exact ties use input order. The wider cutoff limits premature elimination. Repeated checks and choosing the current leader make these spending rules unsuitable as confidence guarantees.
* The short schedule checks at 16, 32 and 36 deals to stay near today's cost. The longer one starts at 32 and doubles to 256. No card name affects either rule. Fixed comparisons use the same prefixes. For each schedule one uniform budget rounds the observed average number of candidate simulations per page divided by three. It is a retrospective cost match across both pages, held fixed for the intervals.
* Quick seeds 13200000–13331071 supply 512 independent 256-deal blocks per page. The short experiment regroups those same seeds into 3,640 blocks of 36 and discards the final 32 deals. Neither schedule confirms the other. The next 8,192 quick deals supply the independent reference. Repeatability is the fraction of all distinct block pairs on the same page that agree.
* A separate 96 seeds at 13080000–13080095 supply 128-rollout search outcomes for each deck. Grade uses the [fixed December field](produce-deck-review.md#how-often-would-this-final-reach-sss), including the rental's 37 Vi after the exam and losing ties. Evaluation of 18,000 requires 272,134 raw points here. Each policy's value weights the searched alternatives by its selection frequencies, averaging the two pages equally. This estimates a random single swap. It does not simulate changing both weeks or reaching this deck through a full run.
* Approximate 95% intervals use 5,000 percentile bootstrap draws. Resample whole screening blocks, quick reference deals and searched deals independently. Keep alternatives, policies and both pages paired within each draw. This accounts for the reused baseline and avoids counting every pairing of a choice and a final as an independent observation. Intervals exclude reconstruction, model, field and page uncertainty and have no multiple-testing correction.
