# Does redrawing skill cards help Agitato?

## Corrected baseline with the three post-midterm cards

**32 of 96 starts reached SS+ or higher (33.33%, 95% Wilson interval 24.71–43.24%).** This is the closest current reconstruction of the recorded formation. The earlier five-redraw comparison omitted three memory cards that the player already received. Restoring them corrects a modeling error. The increase cannot be claimed as an improvement over the player.

The 082537 guard record shows 存在感+ at the start. Entries 7–9 of the 085909 audit show 国民的アイドル+, シュプレヒコール+ and 至高のエンタメ+ after the midterm, before the P-item and Legend choice. The [memory review](agitato-memory-review.md) identifies likely inventory entries. The experiment restores only the observed cards. Opening stats and growth already reflect memory bonuses, so those totals stay fixed. Unconfirmed customizations, conditional memory abilities, the starting drink difference and the true redraw distribution are still unresolved.

| 96 matched starts, 128 rollouts, no retry | Final passes | 21 R+ | SS+ or above | SSS or above | SSS+ | Mean evaluation |
|---|---:|---:|---:|---:|---:|---:|
| Earlier five-redraw baseline | 54 | 14 | 16 | 6 | 0 | 15,710 |
| Confirmed cards, fixed forecast | 71 | 61 | 32 | 14 | 0 | 16,863 |
| Confirmed cards, December 12 order | 67 | 61 | 32 | 11 | 0 | 16,662 |
| Confirmed cards, earlier order | 70 | 61 | 29 | 12 | 0 | 16,706 |

The fixed-order comparison gained 23 SS+ results and lost seven. The paired change was +16.67 percentage points (bootstrap 95% interval +6.25 to +27.08), and the evaluation change was +1,153 (+599 to +1,711). The original pilot improved 7→12 out of 32. The replication improved 9→20 out of 64. On the 16 seeds with both old and corrected order replays, SS+ changed from 2→4 on the fixed order, 1→5 on the December 12 order and 1→6 on the earlier sequence.

All 96 reproduced the weekly history through W9 and the entire midterm battle before any of the three cards arrived. Each grant uses the simulator's unique-card rule. A higher copy can upgrade an existing card without adding a slot. There were 36 collisions on シュプレヒコール and ten on 国民的アイドル. That left 53 runs gaining three slots, 40 gaining two and three gaining one. A static insertion into the old final decks would have activated the basic-removal item on 43 runs. Replaying later choices reached 61. Both the card effects and later decisions changed, so this does not isolate the value of the 21-card trigger.

The [replay](../docs/setup.md) used the same three Challenge items, 128 final rollouts and up to five calculated redraws. It matched base rival rolls and checked all three orders on every restored deck. The corrected runs had 129 lessons without a card pickup out of 480. The highest-priority remaining check is whether these assumed opportunities to decline a card exist in game. No comparison here establishes a redraw, retry or larger-search benefit on the corrected formation.

### Could one removal explain the missed rewards?

The restored model took no card on 129 of 480 lesson pages. That happened 18 times in W4, 38 in W7, 28 in W12, 21 in W14 and 24 in W16. Of 96 starts, 73 skipped at least one and 36 skipped more than one. Even treating the one displayed removal as a full skip would leave 56 unexplained omissions.

The W4 Vi SP captures `1797073489706` and `1797073494213` under `data/produce/reviews/20261212-101537-offers` show no free decline. Selecting 大声援+ activates カード除去 (one remaining) while 再抽選 shows five. The [PLv guide](https://seesaawiki.jp/gakumasu/d/PLv) and [Game8](https://game8.jp/gakuen-idolmaster/661602) describe excluding that one card from later offers. [4Gamer](https://ddo.4gamer.net/games/778/G077853/20241223046/) describes the immediate effect as a replacement of a single slot. This evidence supports distinguishing removal from declining a reward. These captures do not establish every reward type, the cost or the replacement distribution.

The [mandatory sensitivity](../docs/setup.md) used the first eight replication seeds. Requiring a pick on every ordinary reward reduced lesson omissions from 15 to zero. The number reaching SS+ rose from 2/8 to 5/8 (95% Wilson intervals 7–59% and 31–86%), passes rose from five to seven, and mean evaluation rose from 16,374 to 17,917. Each arm had one SSS and zero SSS+. This changes all uncertain ordinary rewards, including class and outing pages, and subsequently changes later decisions. Eight pairs cannot establish a reliable new rate. No live policy was changed.

## Historical redraw comparison with only the opening card

**Six of 96 runs reached SSS with up to five redraws. None did with zero.** All six won first place and beat the real recorded leader's 387,596. Neither arm reached SSS+. Allowing redraws raised average evaluation in the pooled runs, but the improvement in SS+ was smaller on fresh seeds and the pass rate barely moved. These are simulator results under a fixed turn order, not odds for a live run.

| Batch | Available redraws | Mean evaluation | Passed | SS+ or higher | SSS or higher | SSS+ |
|---|---:|---:|---:|---:|---:|---:|
| Pilot, 32 starts | 0 | 14,986 | 16 | 3 | 0 | 0 |
| Pilot | 5 | 15,780 | 16 | 7 | 3 | 0 |
| Fresh 64 starts | 0 | 15,311 | 37 | 8 | 0 | 0 |
| Fresh | 5 | 15,675 | 38 | 9 | 3 | 0 |
| Pooled, 96 starts | 0 | 15,203 | 53 | 11 | 0 | 0 |
| Pooled | 5 | 15,710 | 54 | 16 | 6 | 0 |

The pilot's mean change was +793 (paired 95% interval −28 to +1,652). The replication gained +364 (−217 to +953). Pooled, 51 outcomes improved, 40 worsened and 5 tied. The mean gain was +507 (+45 to +993) and the median paired gain was +192. The SS+ difference was +5.21 percentage points (−3.12 to +13.54). The SSS rate with redraws was 6.25% (95% Wilson interval 2.90% to 12.97%). For either arm, 0/96 SSS+ still leaves an upper Wilson bound of 3.85%.

The common failure was losing the final, 42 times in each arm. One zero-budget run also failed the midterm. Across starts with five available, 19 spent all five and one spent none. Only 12 control finals and 14 treatment finals reached 21 R+ cards. Missing memory cards limit how well this can represent the live activation rate.

## Does a larger final search help reach SS+?

**SS+ stayed at 16 of 96 starts when the final search grew from 128 to 512 rollouts per decision.** Six runs newly reached SS+ and six lost it. The paired change was zero percentage points, with a 95% bootstrap interval of −7.29 to +7.29. The larger search increased passes and average evaluation without improving the measured SS+ rate.

| Full Produce strategy | SS+ or higher | 95% Wilson interval | Passed | Mean evaluation | SSS or higher | SSS+ |
|---|---:|---:|---:|---:|---:|---:|
| No redraws, 128 | 11/96 (11.46%) | 6.52–19.36% | 53 | 15,203 | 0 | 0 |
| Up to five redraws, 128 | 16/96 (16.67%) | 10.53–25.37% | 54 | 15,710 | 6 | 0 |
| Up to five redraws, 512 | 16/96 (16.67%) | 10.53–25.37% | 63 | 16,057 | 4 | 0 |

With redraws, increasing the budget changed the pilot's SS+ count from 7 to 5 and the fresh sample from 9 to 11. Across all 96, mean evaluation rose by 347 (paired 95% interval +60 to +633). The final score rose from 193,547 to 212,118. All 33 failures under 512 occurred at the final. Compared with zero redraws and 128, the joint change to redraws and 512 was +5.21 percentage points for SS+ (−4.17 to +14.58). None of the strategies included an exam retry.

The [replay](../docs/setup.md) reproduced all earlier 128-rollout controls exactly, then forked the same state before final healing and draw. Only the final search budget varied. It checked identical stats, HP, deck, drinks, turn types, multipliers, opponents and pass lines in each pair. All starts count, including failures. This is distinct from [replaying the one recorded final deck](agitato-search.md) on 96 different openings, where SS+ rose from 32 to 42. The end-to-end test covers weaker decks and different weekly decisions, still subject to the fixed order and missing-memory limitations below.

## Why the six wins deserve a closer look

The average leading opponent scored 382,150 in the six wins and 378,427 in the 185 other finals. The winning exams scored 407,148–572,976. All six beat their actual simulated field. The first three winning decks shared six cards and all visited the shop in W17. None of the three fresh winners had that whole set, and all three visited special guidance. All six held 大胆不敵, but 143 other finalists held it too. Five held 最高傑作, compared with 86 of 185 other finalists. Two met the basic-removal item's 21 R+ requirement.

Winners averaged 4,684 pre-final stats versus 4,590 elsewhere, 2.67 drinks versus 1.91, 22.3 cards versus 21.4 and 70,944 at midterm versus 57,609. SP lessons averaged 4.17 versus 4.02, W17 net spend 200 versus 195 P, and deletions 1.83 versus 1.86. These small, outcome-selected groups cannot tell us which changes caused a win.

Every simulated final used Vi, Da, Vo, Vi, Da, Vo, Vi, Da, Vi, Vo, Da, Vi. The logs preserve the stage sequence, deck and final score, but omit individual battle actions. The separate replay below tests different legal orders.

## Conditions held fixed

The [reproduction commands](../docs/setup.md) use the [six verified supports](agitato-supports.md), the Lv60 もうすぐ本番ですね rental, 140 / 186 / 323 opening stats, 45 HP, 110 P, 18% / 28.9% / 18% growth and the three recorded Challenge items. The original experiment included 存在感+ alone. It omitted the three later grants and their ability triggers while pinning the observed opening totals and growth. The simulation starts with ブーストエキス in place of the recorded 初星ホエイプロテイン. It grants the recorded ガラスはつみ（橙） on passing W10. Week 17 permits one visit.

Each arm used the same model, eight deals per choice, 16 lesson rollouts and 128 exam rollouts. Both arms used the same observed skip rules. The five-redraw arm estimated the best fresh page from eight samples, charged the value of keeping a redraw for later and allowed one spend per page. The actual new page was drawn independently of those estimates. This assumes the same pool, level gates, family and rarity rules for both pages. The live replacement distribution and eligibility on other screens remain uncertain.

Each pair matched all ordinary offers through the first spend. The same weekly random streams and the same base opponent draws were used, including checks before applying the varying Challenge penalties. After divergence, later legal options, card counts, drinks and triggers can differ. A shared seed cannot force identical choices or card access.

Intervals for individual grade rates use Wilson's method. The difference in mean evaluation uses a paired bootstrap with 10,000 resamples. Each pair is one observation. The intervals cover seed variation only. They do not cover wrong assumptions about the starting deck, final turn ordering, shop contents or event frequency. The initial 32 pairs used seeds 12200000–12200031. The replication used 12210000–12210063 without adjusting the model or policy.

## Replaying the same finals on two actual turn orders

The [order replay](../docs/setup.md) checkpoints the simulated state before the last exam. This keeps the same deck, customs, support cards, drink inventory, HP, stats, rival scores and battle seed. It reruns 128-rollout turn search separately for each order. All fixed-order fields, including scores and receipts, had to reproduce the saved runs exactly.

- Fixed forecast uses **Vi Da Vo Vi Da Vo Vi Da Vi Vo Da Vi**.
- The December 12 final used **Vi Vi Vi Vo Da Vo Da Vi Da Vo Da Vi**. The observed turn 11 multiplier resolves an inconsistent OCR reading.
- The earlier Agitato final used **Vi Vi Da Vi Vi Vo Vo Da Da Vo Da Vi**.

All use 3 Vo, 4 Da and 5 Vi turns. The order matters even at identical counts. Among the first 16 pairs from the replication, replacing the fixed order by the average of the two recorded orders cost 597 evaluation points for the zero-budget arm (approximate paired 95% interval −1,227 to +34) and 522 for the five-budget arm (−1,292 to +249). The intervals include zero. This small subset also gave no reliable redraw advantage under any order.

We replayed four extra pairs to cover all six original SSS winners. **Four of those six still reached SSS under both observed orders.** The six selected finals averaged 463,304 with the fixed order, 427,509 on the December 12 order and 362,486 on the earlier order. These cases were selected because they won. They cannot estimate how many other decks would improve on a different order.

### What the hands show

Across the six original fixed-order SSS wins, the best immediately playable attack in the last opening hand averaged 54,977 points, versus 29,486 in the other 30 sampled finals. The winners averaged 67 Focus and 88 好調 at the last opening, versus 49 and 61. On the late Vi turns they made **1.83 attacks versus 2.20**, yet gained approximately **185,020 versus 94,454** points including triggered effects. No held card appeared at a late decision boundary. Points gained measure the full action transition, which can include the next turn's opening passives.

Among decks holding 最高傑作, winners triggered its nine-card effect by turn nine 15 times in five exams (3.00 per holder). Other holders managed 22 in 13 exams (1.69). When 最高傑作 was in hand and left unplayed, insufficient 好調 accounted for zero of 24 winner decision states and eight of 31 among the other holders. A card can appear in several decision states. They are not independent draws. These are associations with the chosen outcomes and do not prove a winning loop.

### Reconstructed final, 48 paired deals

The separate deck check restores the known 25 cards, three captured drinks and current support upgrade rules, then searches the December 12 order with 128 rollouts per decision. It is more expensive and uses different battle decisions than the [fast 4,096-deal checks](produce-deck-review.md). Keep their absolute scores separate.

| W16 and deletion scenario | Mean score | Attack available during T12 | Mean plays T8–12 | Mean late Vi score | T12 Focus / 好調 |
|---|---:|---:|---:|---:|---:|
| Recorded choices | 239,799 | 46/48 | 13.58 | 121,477 | 65.6 / 59.8 |
| Swap バズワード for 静かな意志 | 257,933 | 43/48 | 14.44 | 125,316 | 68.9 / 64.9 |
| Swap and remove 楽観的 | 275,178 | 41/48 | 14.33 | 134,944 | 70.4 / 62.1 |

The swap gained 18,134 (paired interval −15,021 to +51,289). Adding the conditional removal gained 35,379 against the recorded choices (+5,349 to +65,409). The number of late Vi attack plays barely changed. One of 111 actual 最高傑作 plays in the recorded-choice arm missed the pile threshold. The deck change improved the average without making last-turn attack access more reliable.

An available attack must be legal, have a score effect in its rules and score immediately in a cloned state. The probe uses a separate deterministic random stream for that action and cannot predict every target choice. The archived live final had no such direct attack in its last hand. It is one observation. The replay cannot establish how a particular human would have played the same hand.


## Week 12 confirmation

In the later Agitato run the solver wanted to redraw, but the controller cancelled even though five attempts remained. The confirmation described the allowance in a full sentence and explained the limit, rarity changes and notification settings. The guard now recognizes that exact dialog when it matches the preceding offer. A different count, unexplained cost or ambiguous control still prevents a redraw. This fixes a missed opportunity to apply the existing calculation. The outcome of that unplayed redraw is unknown.
