# Why five 基本 cards reached Lilja’s final

[Second Legend run](agitato-second-review.md) · [Reproduce the comparison](../docs/setup.md#replay-the-second-agitato-medal) · [Recorded simulation results](../tools/exam/archive/agitato/agitato_medal_trials.jsonl)

**One more qualifying card would have activated はつぼしメダル（橙）.** The original opening inventory in trace `1797101489` showed 26 cards, three in hand, 23 in the draw pile and zero excluded. Only **20** qualified, comprising five R, ten SR, four SSR and one Legend. The medal requires 21 R or higher. The first HUD showed zero 好調, eight 集中 and a 15% score boost.

At the threshold the medal grants five turns of 好調 and excludes cards containing 基本. The five were ステップの基本, ステップの基本+, ステージングの基本+, 思考の基本 and タイミングの基本+. The sixth N card was 眠気, which stays. Upgrading an N card leaves its rarity unchanged. Deleting an N card reduces the total but leaves the qualifying count unchanged too.

The December 13 W8 shop (114945, steps 47–52) had 13 qualifying cards and no medal. The picker valued deleting 視線の基本 for the coming midterm. It did not price the chance of receiving a medal later. With the medal equipped, matched tests at 21 and 22 qualifying cards gave zero score change for deleting or upgrading 視線の基本.

## Where the extra card could have come from

| Week | Confirmed evidence | What it permits us to conclude |
|---|---|---|
| 5 | Segment `134007` steps 1–2 list 情熱ターン for 50 P with 330 P held. The saved shop shows an unupgraded 11-point, 6-cost card at that price. Only this Sense SR active matches the numbers. The controller valued the purchase at +269.84 in its own comparison and prioritized deletion. The next segment still had 330 P. | This was an affordable extra R+ card. Later balances of 110 P after W13 and 80 P after W17 would leave 60 and 30 P if only that expenditure changed. An early purchase could change draws, later offers and trigger timing. |
| 13 | At entry, 22 cards included 16 R+. One accepted 静かな意志+ added one. A 100 P upgrade landed on タイミングの基本. A deletion was canceled. | The upgrade contributed zero R+. The later 静かな意志+ receipt does not prove another copy for sale. The end balance of 110 P alone does not establish another affordable qualifying offer. |
| 14–16 | 天真爛漫, 始まりの合図+ and トークタイム added three. W15 segment `164107` steps 29–31 contain a choice, acceptance and reward popup. The 26-card final inventory has one 始まりの合図+. | The early record counted the popup twice and temporarily showed a false 21st qualifier. This was a bookkeeping error. It did not take away a second physical card. |
| 17 | The original 64-deal comparison used the inflated count and ranked 特別指導 above a modeled shop plan involving an upgrade and deletion. The actual 190 P of training improved two cards. | No extra card entered the deck. The unseen shop might have supplied one, at the cost of training. We cannot prove which cards it would have offered. |

## What the first hand history shows

The trace recorded ステップの基本 in the first hand with 静かな意志+ and 天下無双. The solver selected タイミングの基本+ on turn 5 and 思考の基本+ on turn 6, both Visual opportunities. The turn 6 preview showed a temporary upgrade. The opening list establishes the permanent rarity.

On turn 8, after 国民的アイドル+, only ステージングの基本+ and ステップの基本+ remained in hand. The solver skipped. On turn 9 it played ステップの基本 after 天下無双. Individual basics could help, and their presence limited other draws. Turn 10 held 成功への道筋+ and two copies of 眠気. Turn 11 opened at 55,745 with 大胆不敵+, 楽観的+ and ひと呼吸. After 大胆不敵+ the controller identified and played the trained 楽観的+. Turn 12 began at 63,984 with the untrained 楽観的+, 存在感+ and 眠気. **None of the nine initial hand slots on turns 10–12 contained 基本.** Filtering basic cards would change the earlier draw order, but it could not guarantee a strong finish.

**First attempt only.** The last play was the untrained 楽観的+ with 眠気 left beside it. The pre-play capture shows **77,125**. The final trace truncated that reading to 77, so its simulated endpoint of 13,793 is unusable. The actual ranking showed sixth and an obscured player score. The five rivals posted 395,627 / 251,696 / 136,457 / 122,306 / 119,360. The player's score was therefore between 77,125 and 119,360 inclusive. Even the upper bound falls 17,097 points short of the third-place score. With unchanged post-exam stats that interval corresponds to 13,635–14,269 evaluation. It is separate from any retry outcome.

## Matched final simulations

These are **20 simulated finals per row**. The first row measures the recorded setup on fresh deals. Its mean is separate from the game's actual result. All five rows use identical seeds and the same drawn rival field within each trial. Differences in legal actions and deck contents change subsequent draws.

| Setup | Mean exam points | Mean 評価値 | Change in 評価値 vs recorded setup, approximate 95% paired interval | Passed | SS or higher | SS+ or higher |
|---|---:|---:|---:|---:|---:|---:|
| Recorded 26 cards | 160,110 | 15,251 | — | 9/20 | 7/20 | 0/20 |
| Exclude 基本 only | 213,903 | 16,529 | +1,278 [806, 1,749] | 20/20 | 14/20 | 1/20 |
| Add 好調 5 only | 166,597 | 15,386 | +135 [−268, 538] | 10/20 | 8/20 | 0/20 |
| Both effects forced on the 26 cards | 221,938 | 16,646 | +1,395 [743, 2,047] | 18/20 | 18/20 | 5/20 |
| Add 情熱ターン and let the medal activate naturally | 231,860 | 16,818 | +1,567 [824, 2,310] | 18/20 | 17/20 | 4/20 |

**Excluding 基本 produced the clearest gain.** It improved 17 of 20 paired grades and added 53,793 exam points on average. Holding the five turns of 好調 constant, exclusion still added 1,260 evaluation points [511, 2,009]. Adding 好調 on top of exclusion changed the mean by +117 [−501, 736]. Adding the SR compared with forcing both effects changed it by +172 [−605, 949]. The evidence supports the threshold benefit more strongly than any particular SR. These changes overlap and must not be summed.

No trial reached SSS. The extra-card SS+ count of 4/20 has a wide Wilson 95% interval of 8–42%. These are conditional final results. They do not estimate an entire run, predict a particular retry or establish exactly how many points the live deal lost.

### Sensitivity to the actual first-attempt rivals

Regrading the same 20 pairs against the observed field above gives +1,122 [660, 1,585] evaluation for exclusion, +130 [−294, 554] for 好調, +1,278 [666, 1,889] for both and +1,487 [852, 2,121] for the added 情熱ターン. That preserves the same main finding. The original choices and simulated plays never used these later opponent observations.

### Reproduction scope

The calculation holds the recorded final setup fixed at 1,488 / 1,390 / 1,896 with 36 HP, midterm 36,833 first, both drinks, five battle P-items, capped Challenge counts and recorded 12-turn order. The two single-copy customizations are the +6 scoring line with six turns of 好調 on one 楽観的+ and zero 好調 cost on 存在感+. Five opposing scores are drawn from the saved master ranges already scaled by 2.25. The Rust grade calculation applies placement bonuses once. This campaign lacks the previous rental's +37 Visual trigger.

Each arm uses the release battle engine, the final utility, a hidden-pile shuffle before each decision and a one-worker race search capped at 128 rollouts per choice with the q_v2 model. The live solver used variable time budgets. The simulated player sees complete card identities and suffers no OCR or input stalls. Arms share seeds 12911000–12911019. Intervals use the paired differences, mean ±1.96 standard errors, with sampling uncertainty only. Results are exploratory, especially where intervals include zero.

### What the retry actually saw

The free retry reshuffled the turn order. Its scan read 25 of 26 cards. A fallback used the older base titles for ステージングの基本+ and 成功への道筋+ despite both upgrades being visible again in the retry inventory. An [offline regression](../docs/setup.md#check-retry-inventory-reconciliation) now checks that both attempts independently confirm an upgrade before using it to correct the battle plan. The correction was not active during this run. No score effect has been established. The [campaign review](agitato-second-review.md) distinguishes the accepted S grade from the first attempt and from the modeled results above.

## Early shop pilot

**Keep the existing policy.** A new forecast reached SS+ on 1 of 8 starts, the same count as ordinary shopping. It lost one SS+ result and gained another, passed one fewer campaign and took about 36 extra seconds per run. Buying just the cheapest eligible card reached SS+ on 3 of 8. That small lead is worth investigating, but eight starts cannot justify an automatic purchase.

| First shop strategy | SS+ or better, first four | SS+ or better, held-out four | Passed overall | Removal active | Mean evaluation | Lowest evaluation | Mean seconds |
|---|---:|---:|---:|---:|---:|---:|---:|
| Ordinary shopping | 0 | 1 | 5/8 | 4/8 | 14,827 | 6,632 | 4.74 |
| Cheapest qualifying card, then leave | 1 | 2 | 7/8 | 5/8 | 17,920 | 14,754 | 4.94 |
| Forecast | 0 | 1 | 4/8 | 5/8 | 14,353 | 6,632 | 40.78 |

No strategy reached SSS+. The 95% Wilson intervals for SS+ are 2–47% for 1/8 and 14–69% for 3/8. Against ordinary shopping the forecast changed mean evaluation by −474 (paired standard error 920) and mean final points by −10,025 (37,531). Against the cheapest card it lost two SS+ results and gained none, with changes of −3,567 (1,356) and −127,681 (38,499). All starts count, including one midterm failure each for ordinary shopping and the forecast, scored as zero final points. Mean unspent P was 94, 131 and 147 respectively.

The forecast bought one card four times, saved twice and used ordinary shopping twice. It activated removal more often than ordinary shopping, yet its only SS+ came without the item. On seed 13164000, a 50 P purchase led to **20 qualifying cards** and training in week 17. Saving led to 24 and training. Ordinary shopping led to 21 and another shop. Later choices changed the deck enough to reverse the apparent one-card advantage.

The [eight matched starts](../tools/exam/archive/agitato/agitato_early_shop_trials.jsonl) use the first campaign's reconstructed formation with the three confirmed midterm memory grants, five possible redraws and no retry. They test the second campaign's hypothesis under a different formation. Each start used two deals per choice, eight lesson rollouts and 128 exam rollouts per move. All entered the shop in week 5. The forecast tried one future per possible removal item and one without it. These four futures are a noisy estimate, especially with shorter battle searches. The held-out batch used the same unchanged policy. Timings are shared-host measurements. See the [reproduction instructions](../docs/setup.md#offline-first-shop-pilot) and [decision rules](../docs/decision-policy.md#experimental-first-shop-before-the-midterm).

### Could the early card have fit the later budget?

The recorded Week 5 shelf priced 情熱ターン at 50 P with 330 P available. Holding later receipts and income fixed, that purchase would leave **370 P** at the observed 420 P point in Week 13, then 60 P on exit, 220 P at Week 17 and 30 P after the same 190 P in training. The shelf observation establishes the offered price. It does not establish that the purchase would have left subsequent draws or rewards unchanged.

The [shelf replay](../docs/setup.md#check-the-observed-shop-budget) found 16 qualifying cards at Week 13. Three scheduled reward opportunities plus one verified qualifying shop offer could reach only 20. With one earlier additional qualifying copy, the same ceiling reaches 21. That case favors 静かな意志+ for 110 P if all three opportunities add qualifying cards. The replay includes no speculative second shop offer and does not authorize spending before the medal is known.

### Projected deck pilot

**The medal mattered at exam entry. The early purchase remains unproven.** Starting with the second campaign’s saved W17 deck before training, adding 情熱ターン raised the qualifying count from 20 to 21. On 128 matched deals the extra card gained **1,142 evaluation** on average (paired standard error 150) and passes rose from 27 to 74. With the medal removed, the same card changed evaluation by **−13** (standard error 87) and passes went from 27 to 26. This was a hypothetical addition. No W17 shop offer was observed. The calculation used the actual item effects and awarded no points for reaching a particular card count.

Earlier in the run, the agent has to estimate what it will still be offered and what it can afford later. Each comparison below used 32 possible futures from the saved decision, keeping the offers and opponent draws matched where legal. The W5 comparison included one scenario without a removal reward for every three with one. Those proportions test uncertainty about availability. The game's actual odds are unknown.

| Decision | Item active after saving | Item active after buying | Average evaluation change from buying | Paired standard error |
|---|---:|---:|---:|---:|
| W5, 情熱ターン for 50 P, as logged | 12/32 | 20/32 | −336 | 392 |
| W5 with only one permanent 眠気 | 12/32 | 18/32 | −263 | 688 |
| W13, 静かな意志 for 110 P | 0/32 | 15/32 | +105 | 324 |

The W5 log carried three 眠気 from a resumed battle. Keeping only the opening copy changed the best estimated service from upgrading 演出計画 to removing 楽観的+. The W13 estimate used the earlier base title visible at the time, with 420 P left. It assumed that slot was still available after the drink purchase. Buying led upgrading 成功への道筋 by just six points. The subsequent upgraded receipt was excluded. None of these comparisons reliably identifies the best live action.

**Keep ordinary shopping enabled.** In [four separate paired starts](../tools/exam/archive/agitato/agitato_future_deck_trials.jsonl) the faster forecast saved about 15 seconds per campaign compared with the original forecast. All four projected runs failed the final, even though three activated removal. The cheaper card reached SS+ once. On start 13177000, two different 50 P purchases both activated removal, yet エキサイト earned 18,060 and 勢い任せ earned 14,310.

| First shop strategy | Mean evaluation | Passed | Item active | Lowest evaluation | Mean seconds |
|---|---:|---:|---:|---:|---:|
| Ordinary | 13,663 | 1/4 | 2/4 | 11,172 | 2.99 |
| Cheapest qualifying card | 15,271 | 2/4 | 3/4 | 13,392 | 3.21 |
| Original forecast | 15,231 | 2/4 | 3/4 | 13,426 | 23.82 |
| Projected decks | 13,943 | 0/4 | 3/4 | 13,065 | 8.40 |

The [offline pilot](../docs/setup.md#project-future-decks-offline) used the reconstructed second lineup, one start per possible removal item or none, five available redraws and no retry. Each actual run used two deals per choice, eight lesson rollouts and 128 exam rollouts per move. The forecast used much shorter battles and fewer later shopping and training options. In the W5 replay even its best option passed just three times in 32, so the early estimates may be especially unreliable. These four starts measure feasibility on a shared host. They cannot establish which strategy wins more often and are separate from the [larger fixed-medal validation](agitato-validation.md).

### Comparing reward cards through the final

The offline planner now tests the leading choices on the page the agent actually keeps. It starts at the last lesson before the midterm, when the next shop and training can still change the deck. It also tests every Legend option after a pass and the leading choices on later unrestricted reward pages. Playing out the remaining weeks lets the planner see whether a card helps the deck cycle, works with the scheduled memories or leaves enough qualifying cards after later deletions. The medal still requires 21 R+ cards.

In a [four-start check](../docs/setup.md#smoke-test-paired-card-rewards) with the Dance lineup, the planner changed 10 of 22 choices and completed every comparison. Both strategies passed the two archived starts. On two fresh starts the original strategy failed both finals and the planner passed both. Across all four starts the number reaching SS+ or higher rose from one to two. **Keep the experiment off by default.** Four starts can verify that the planner changes real decisions, but cannot establish how often it improves the result. These runs used the rules from `0c48311` before the separate support item updates.

The December 13 final retry confirmed all four basic cards were excluded. The live planner now reads the separate piles from a verified scan, so those cards stay in the collection without inflating the chance of drawing a basic card.
