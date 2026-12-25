# Which Agitato supports are worth leveling?

**Save the resources if the lineup stays the same.** The five owned supports in the second setup are all at their current limits. For a future substitution, the cheapest clear breakpoint is **体当たりのラブコール from 40 to 41**. If the aim is a second Dance SP support, **合格おめでとう！ from 1 to 15** is the first test.

The December 12 inventory covers 99 owned cards. Of the 64 センス or Free cards, 14 were capped and 50 could gain levels (7 SSR, 29 SR, 14 R). The [master extract](../tools/exam/masterdata.py) gives these caps at zero through four stars.

| Rarity | 0 | 1 | 2 | 3 | 4 |
|---|---:|---:|---:|---:|---:|
| SSR | 40 | 45 | 50 | 55 | 60 |
| SR | 30 | 35 | 40 | 45 | 50 |
| R | 20 | 25 | 30 | 35 | 40 |

## Conditional priorities for the next run

All costs below are **EXP between the two level floors** from the card's `SupportCardLevel.totalExp` table. Partial progress could reduce the remaining amount. The saved inventory does not verify support point conversion, current balances or any other currency costs. No additional stars, purchases or level changes are assumed.

| When useful | Card | Current → target (cap) | EXP gap | What changes |
|---|---|---:|---:|---|
| Trying a Visual growth alternative | SR **体当たりのラブコール** 2-0000 | 40 → 41 (45) | 3,024 | Exam-end Vi rises from 9 to 17, twice. The first extra 8 can help final scoring. The second only affects evaluation. |
| Moving toward Dance lessons | SSR **合格おめでとう！** 3-0052 | 1 → 15 (40) | 8,400 | Da SP 14→21 percentage points, opening Da 26→35. Lv5 adds 3 Da per SSR pickup, Lv10 adds 2 Da per Focus-effect pickup. |
| Testing a different Dance item | SSR **すっかり仲良しって感じ♪** 3-0059 | 1 → 20 (40) | 15,200 | Opening Da 26→39, +9 Da per Da SP at Lv10 and +11 Da at each of two exams at Lv20. Da SP chance stays +14 points. |
| Keeping Vocal SP and collecting items | SSR **レディ・セット、ゴー！** 3-0078 | 20 → 30 (40) | 20,800 | Opening Vo 39→45 and +8→11 per P-item acquired, up to six times. Vo SP stays +21 points. Lv35 raises the active-card upgrade effect from 5 to 7 (39,000 EXP from 20). |
| Switching away from the currently rented copy | SSR **こんなお写真もありますわ** 3-0122 | 50 → 51 (60) | 6,840 | +3→5 Vo per SSR pickup. No improvement when the rental still occupies that role. Lv60 costs 74,900 EXP from 50. |
| Testing an exchange-heavy route | SR **キュッと締めて** 2-0024 | 1 → 10 (30) | 2,160 | +4 Da per drink purchased at 相談. Even eleven purchases yield only 44 Da before accounting for a lost support. The +8 tier at 41 is unavailable. |

The **current** W5 resume screen showed 533 / 260 / 589 and growth of 18 / 21.4 / 18%. The five owned cards were 小悪魔になっちゃえ♪, まるで王子様みたいな, 新たな挑戦の成功ですわ！, おい、来てやったぞ！ and お嬢様、失礼いたします, each 40/40. The setup's +65 opening Vo and 仲良しアルバム indicate the Lv60 rental こんなお写真もありますわ. The **earlier completed run** used ほら、一緒に持と♪ at 50/50 instead of お嬢様、失礼いたします and a different rental. The [177-memory review](agitato-memory-review.md) concerns a separate source of growth. The calculations retain the displayed growth once, without adding another assumed memory set.

## What each campaign started with

Both [offline setups](../docs/setup.md#reconstruct-the-two-agitato-formations) reproduce the opening screen using PLv60, five owned cards at their scanned levels, one level-60 rental and the three recorded Challenge items. The figures include the starting benefits of all four memories. They precede the +2 Visual from receiving 存在感+ and +4 Dance from the whey pickup.

| Campaign | Fifth owned slot | Rental | Vocal / Dance / Visual | Growth (%) | HP | P |
|---|---|---|---|---|---:|---:|
| First | ほら、一緒に持と♪ 50 | もうすぐ本番ですね | 140 / 182 / 321 | 18 / 28.9 / 18 | 45 | 110 |
| Second | お嬢様、失礼いたします 40 | こんなお写真もありますわ | 257 / 182 / 321 | 18 / 21.4 / 18 | 36 | 70 |

The second rental matches 仲良しアルバム and the increase from 132 to 197 Vocal. The owned copy was level 50. Only the first rental can pay the +37 Visual reward. The inferred [memory set](agitato-memory-review.md) uses #174 at the start and #4, #54 and #81 after a passed midterm. The three later cards are visible in both campaigns. The equipped IDs remain uncertain. The reconstruction restores the Dance SP effect on #4 and Visual recovery on #81 from the raw scans and treats the extra Dance on #81 as a duplicated Vocal reading. These adjustments stay in the comparison. The two upgrades visible by week four are assumed present at the start. Each class can add 眠気 through its own choice. The recorded second midterm had exactly one.

## Which changes improved whole campaigns?

**The strongest challenger uses resources already owned.** Swap お嬢様、失礼いたします for ほら、一緒に持と♪ at level 50, and move シュプレヒコール+ to the start with #172 in place of #54. Keep #174, #4 and #81 and the same level-60 Vocal rental. This trades 52 opening Vocal and a Vocal SP bonus for 40 P and 7.5 points of Dance growth. The memory change adds 5 / 15 / −5 starting stats and costs 1.4 points of Dance growth.

| On 48 fresh matched starts | Current | Challenger |
|---|---:|---:|
| Mean evaluation including failures | 15,717 | 16,592 |
| Lower tenth percentile | 13,266 | 13,352 |
| Passed | 33 | 39 |
| SS+ or higher | 9 (18.75%) | 15 (31.25%) |
| SSS+ | 0 | 0 |

The challenger scored higher on 30 starts and lower on 18. Its mean gain was **875 evaluation** with an approximate paired 95% interval of +72 to +1,678. It added 12 SS+ finishes on starts where the current lineup missed and lost six where the current lineup succeeded. The difference of **+12.5 percentage points** has an interval from −4.6 to +29.6. The evidence for higher average scores is stronger than the evidence for more SS+ finishes. The live lineup remains unchanged.

The [study](../docs/setup.md#compare-owned-agitato-formations) screened eight alternatives on eight starts each, then compared only the highest average challenger against the current lineup on the fresh starts above. The other options included a Visual growth swap, alternate memory grants and the four previously saved recommendations. Both changes in the winner were tested together on the fresh starts. We cannot attribute the gain to either one alone or rule out stronger combinations. Both used the same rental, orange medal after passing, five available redraws and no retry. The intervals cover variation across simulated starts. [Uncertain event timing](agitato-simulator.md) and inferred memory effects can still change the result.

### Larger check on 512 matched starts

**Prefer the combined change for the next offline comparisons.** It raised both average evaluation and SS+ frequency in the [larger study](../docs/setup.md#confirm-the-formation-change-on-512-starts). The challenger was fixed before running it on the 512 starts in the [published baseline](agitato-validation.md). Those starts are separate from the screening and 48-pair tests. This compares formations with the same shopping policy.

| Result | Current | Dance support and earlier #172 |
|---|---:|---:|
| Mean evaluation | 15,341 | 16,180 |
| Tenth percentile | 12,185 | 13,114 |
| Passed | 326/512 | 377/512 |
| SS+ or higher | 82/512 (16.02%) | 126/512 (24.61%) |
| SSS or higher | 27/512 | 44/512 |
| SSS+ | 0/512 | 0/512 |
| Medal qualified among final entrants | 421/500 | 474/506 |

Evaluation rose by **839 points** with an approximate paired 95% interval of +545 to +1,133. SS+ improved by **8.59 percentage points** (+4.19 to +13.00). The challenger gained 90 SS+ finishes and lost 46. It finished one qualifying card short 20 times versus 48, but 114 qualifying decks still failed. Its best result was 22,721. These are simulated results.

The separate [candidate report](../tools/exam/agitato_dance_early.json) passed both setup reader checks without game input. It leaves the active recommendation unchanged. The reader handles five owned cards and four memories. It cannot ensure the same friend rental will be offered or selected. Check [the report assumptions](../docs/setup.md#check-the-separate-slot-20-report) before relying on this comparison.

### Can a different support, memory and Challenge item improve Dance early?

The [joint search](../docs/setup.md#screen-joint-agitato-loadouts) tested all 18 combinations of three supports, two memories and three first-slot items. On the six screening starts the top challenger averaged 17,472, just 15.5 points ahead of the next alternative. It replaced 新たな挑戦の成功ですわ！ with 次の桜の季節には。 (3-0005, owned level 55), #81 with #46 魅惑のパフォーマンス+ after passing the midterm, and メイクアップミラー with ビジュアルの教科書. The textbook reduces the lesson cap bonus from 90 to 80, adds Visual growth and lesson scoring, and changes how rivals gain points.

**The challenger improved average evaluation and pass rate. Its SS+ advantage remains uncertain.** These are fresh simulations on 64 shared starts under the corrected activity menus. The active preset is unchanged.

| Result including failures | Dance early | Challenger | Paired change and approximate 95% interval |
|---|---:|---:|---:|
| Mean evaluation | 15,151 | 16,094 | +943 (+175 to +1,710) |
| Passed | 40/64 | 49/64 | +14.1 percentage points (+1.1 to +27.1) |
| SS+ or higher | 10/64 | 12/64 | +3.1 percentage points (−10.7 to +16.9) |

The challenger gained 11 SS+ finishes and lost nine. The [trial archive](../tools/exam/archive/agitato/agitato_joint.jsonl) counts every start. The same campaigns produced higher evaluations on 38 starts and lower on 26. Memory #46 supplied a new card 43 times, upgraded a base copy 14 times and added nothing seven times. The game model never gave it a second unique copy. The other late grant, #4, was already upgraded once in the challenger. Dance early had one redundant #81 and two failed midterms.

Both sides used PLv60, the level-60 0122 rental, early #174 and #172, late #4, the purple hand mirror and orange case. The identities in the earlier run and the [ability corrections for #4 and #81](agitato-memory-review.md) are inferred. The December inventory distinguishes each tested grant by plan, timing and upgraded card name. Rental availability and actual setup remain unverified. These intervals cover simulated starts only. The comparison cannot attribute the gain to any one swap or establish a live improvement.

## The cost of freeing a slot

- **Visual.** 体当たりのラブコール retains the +21 points of Vi SP chance from 新たな挑戦の成功ですわ！. At 41 it still gives +5.4 growth points. Going to 45 raises growth to +5.9 and costs **15,720 EXP from 40**. On the [earlier observed route](agitato-supports.md), the Lv41 swap projects **−22 to +8 Vi before the final** and **−5 to +25 after**. Lv45 gives **−17 to +13 before**, **0 to +30 after**. These include the lost 52 opening Vi, five assumed active-card rewards, the difference between second events and one to three lost class triggers. They exclude the lost 2–6 HP, the missed random upgrade and any effect of adding お姉ちゃんだもの！. Upgrading a card and deciding to equip it are separate decisions.
- **Dance.** Replacing お嬢様、失礼いたします with 合格おめでとう！ at 15 changes the second setup's Vo/Da/Vi SP bonuses from **42/21/63 to 21/42/63**. It trades 52 opening Vo for 35 Da and loses Vocal-specific effects. Keep おい、来てやったぞ！ for this comparison. Replacing it instead gives no additional Da SP chance and loses 4 Da per drink acquisition. Four SSR confirmation records in the earlier run would be worth 12 Da at Lv15 if all qualified. At 30 the rate is 5 per SSR and the cumulative gap from 1 is 36,000 EXP. 花海メモリアル can reward qualifying Focus cards after 700 Da, but the trigger timing is uncertain.
- **Alternative Dance item.** すっかり仲良しって感じ♪ at 20, in the same Vocal slot, changes modeled pre-final stat totals by +8.3 with a Dance finish and −12.3 with a Visual finish. 合格おめでとう！ at 15 gives −4.7 and −27.6 respectively before pickup effects. The first card's event can grant 勝利をその手に, which creates 静かな意志+ after the opening draw. Its event is available at level 1. The normal item compiler only partially models it. A level purchase is not needed to test this effect.

The [offline screen](../tools/exam/archive/agitato/agitato_levels.py) assumes a 25% base SP chance, additive support bonuses capped at 100%, +90 caps and Perfect on each offered tier. It uses Vi, Da, Vo, Vi and either Da or Vi, with the second setup's starting growth. It counts opening stats, growth, matching unconditional lesson rewards and one unconditional midterm stat reward. It excludes uncertain event timing, acquired items, HP, purchases and exam multiplier changes, so the deltas are **conditional stat totals**, not SS+ forecasts.

On 128 matched final deals with the completed run's known cards and fixed stats, adding お姉ちゃんだもの！ changed mean score by −6,324 (95% interval −15,680 to +3,033). 奥義、受け流し！ changed it by −8,272 (−19,173 to +2,629). Manually modeling the generated opening 静かな意志+ changed it by −3,899 (−15,145 to +7,347). All three intervals include zero. These fast policy checks isolate card effects if acquired, exclude other changes and cannot establish a live advantage.

**Inventory confidence.** The 12:27 snapshot is dated and OCR-derived. The SR name was read ラプコール and resolved to ラブコール at 0.985 confidence. すっかり仲良しって感じ♪ had a noisy title (0.904) with matching cap, plan and rarity. レディ・セット、ゴー！ has a matching master identity and cap but no separate rarity text. The script flags three explicit rarity disagreements, two lower-confidence matches and one Anomaly-only unknown cap. None is used for an upgrade recommendation. Check the actual identity and visible cap before spending.
