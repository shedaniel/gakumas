# Does redrawing skill cards help Agitato?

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

## Why the six wins deserve a closer look

The average leading opponent scored 382,150 in the six wins and 378,427 in the 185 other finals. The winning exams scored 407,148–572,976. All six beat their actual simulated field. The first three winning decks shared six cards and all visited the shop in W17. None of the three fresh winners had that whole set, and all three visited special guidance. All six held 大胆不敵, but 143 other finalists held it too. Five held 最高傑作, compared with 86 of 185 other finalists. Two met the basic-removal item's 21 R+ requirement.

Winners averaged 4,684 pre-final stats versus 4,590 elsewhere, 2.67 drinks versus 1.91, 22.3 cards versus 21.4 and 70,944 at midterm versus 57,609. SP lessons averaged 4.17 versus 4.02, W17 net spend 200 versus 195 P, and deletions 1.83 versus 1.86. These small, outcome-selected groups cannot tell us which changes caused a win.

Every simulated final used Vi, Da, Vo, Vi, Da, Vo, Vi, Da, Vi, Vo, Da, Vi. The logs preserve the stage sequence, deck and final score, but omit individual battle actions. The next check is whether the apparent gains survive different legal orders.

## Conditions held fixed

The [reproduction commands](../docs/setup.md) use the [six verified supports](agitato-supports.md), the Lv60 もうすぐ本番ですね rental, 140 / 186 / 323 opening stats, 45 HP, 110 P, 18% / 28.9% / 18% growth and the three recorded Challenge items. Only 存在感+ was verified among the memory cards. We omitted the other three and their ability triggers while pinning the observed opening totals and growth. The simulation starts with ブーストエキス in place of the recorded 初星ホエイプロテイン. It grants the recorded ガラスはつみ（橙） on passing W10. Week 17 permits one visit.

Each arm used the same model, eight deals per choice, 16 lesson rollouts and 128 exam rollouts. Both arms used the same observed skip rules. The five-redraw arm estimated the best fresh page from eight samples, charged the value of keeping a redraw for later and allowed one spend per page. The actual new page was drawn independently of those estimates. This assumes the same pool, level gates, family and rarity rules for both pages. The live replacement distribution and eligibility on other screens remain uncertain.

Each pair matched all ordinary offers through the first spend. The same weekly random streams and the same base opponent draws were used, including checks before applying the varying Challenge penalties. After divergence, later legal options, card counts, drinks and triggers can differ. A shared seed cannot force identical choices or card access.

Intervals for individual grade rates use Wilson's method. The difference in mean evaluation uses a paired bootstrap with 10,000 resamples. Each pair is one observation. The intervals cover seed variation only. They do not cover wrong assumptions about the starting deck, final turn ordering, shop contents or event frequency. The initial 32 pairs used seeds 12200000–12200031. The replication used 12210000–12210063 without adjusting the model or policy.
