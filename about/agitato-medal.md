# Why five 基本 cards reached Lilja’s final

[Second Legend run](agitato-second-review.md) · [Reproduce the comparison](../docs/setup.md#replay-the-second-agitato-medal) · [Recorded simulation results](../tools/exam/agitato_medal_trials.jsonl)

**One more qualifying card would have activated はつぼしメダル（橙）.** The original opening inventory in trace `1797101489` showed 26 cards, three in hand, 23 in the draw pile and zero excluded. Only **20** qualified, comprising five R, ten SR, four SSR and one Legend. The medal requires 21 R or higher. The first HUD showed zero 好調, eight 集中 and a 15% score boost.

At the threshold the medal grants five turns of 好調 and excludes cards containing 基本. The five were ステップの基本, ステップの基本+, ステージングの基本+, 思考の基本 and タイミングの基本+. The sixth N card was 眠気, which stays. Upgrading an N card leaves its rarity unchanged. Deleting an N card reduces the total but leaves the qualifying count unchanged too.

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
