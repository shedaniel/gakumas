# Lilja 【Agitato】 · Second Legend run

**Lilja earned S with 13,607.** Lilja finished sixth and failed the final after using one free retry. The game showed 13,607 on three result frames. That is 893 below S+, 2,393 below SS and **4,393 below SS+**.

**The memory was generated and Produce completed.** On 13 December JST the official ranking appeared at 05:06:31, the S evaluation at 05:08:44 and メモリー生成完了 at 05:09:41. The memory showed 成功への道筋 as its obtainable skill card at 05:09:44. The controller recognized プロデュース完了 at 05:09:52 and the saved 05:10:05 screenshot confirms it. Returning to the lobby is a separate transition.

**Why the five 基本 stayed.** The final opened with 20 R-or-higher cards, one short of the 21 required by はつぼしメダル（橙）. All three midterm items shared this requirement. Upgrading a basic or deleting one leaves the qualifying count at 20. With one extra qualifying card the medal would have excluded the five basics and granted five turns of 好調. It leaves 眠気 in play.

## Why the grade was low

The first three rows separate the confirmed score deficit, the strongest measured intervention and the effect of the retry. These quantities overlap. The remaining findings describe specific opportunities or failures without assigning invented point losses.

| Priority | What the record establishes | Size and limits of the effect |
|---|---|---|
| 1 · Final score and place | The retry ended sixth. The last HUD read 75,210. The official third-place score was 132,195. | The HUD gap to third was 56,985. With the recorded stats and opponents, SS+ required at least 274,467 and second. Of the 4,393 evaluation gap, 1,404 comes from the second-place stat and placement awards and 2,989 from exam score. |
| 2 · Missed medal | W5 offered 情熱ターン for 50 P with 330 available. The shop bought nothing. W17 ended with 80 P. | The [paired study](agitato-medal.md) found **+1,567 evaluation** on average [824, 2,310] when that one card activated the medal on the original final setup. Exclusion alone averaged +1,278. These are overlapping estimates on 20 simulated pairs. Only 4/20 extra-card trials reached SS+. |
| 3 · Retry downside | The first attempt was also sixth. Its score was at least 77,125 and at most 119,360. The retry replaced it. | Under the same grade rules the original was worth 13,635–14,269. The replacement therefore cost **28–662 evaluation**. The original also fell below S+. The decision had positive expected gain but explicitly modeled a 29–38% chance of a worse grade. |
| Unpriced · Draws and timing | On the retry, turn 9 held 存在感+ and three 眠気. Two basics occupied turn 10 and one occupied turn 11. 天下無双 was offered on turn 5 but first played on turn 12. | The record shows limited scoring options late. Changing the timing would change subsequent plays. No controlled estimate establishes that using 天下無双 on turn 5 would improve the final. |
| Unpriced · Deck building | W8 and W11 went to rest. W9 left training without spending. W13 upgraded a different card from the recommendation. W15 logged one reward twice. | The W5 opportunity is already included above. W8 and W17 shop stock is unknown. W9 training could improve existing cards only. The duplicate W15 receipt made the deck look qualified temporarily. It did not award another physical card. |
| Unpriced · Incomplete readings | The retry scanned 25/26 cards and fell back to the tracked roster. Both attempts' opening scans showed ステージングの基本+ and 成功への道筋+, but the retry planner used both base names. W2, W6 and W12 redraw dialogs closed without a redraw. | The two weaker card rules and missing redraws were real discrepancies. Effects on final grade are unknown. Replacing one qualifying card with another would not increase the count. |
| Unpriced · Lesson selection | The W7 detector missed SP Vocal. W16 ranked normal Dance above SP Vocal. | Both Dance choices addressed a Dance deficit. Earlier evidence does not establish a large lesson shortfall or that an SP Dance option existed. |
| First attempt only · Coffee | Coffee was used on turn 4 of the original attempt. Both drinks were used on turn 2 of the retry. | [Same-play replay](../tools/exam/coffee_timing.py) suggests 611 more early raw points on the original attempt, about nine evaluation if that advantage persisted at the same placement. This cannot explain the retained result. |

### What actually cycled

All five basics have the master once-per-exam flag. An unplayed card can return after a discard. Seven of the 26 cards were repeatable, comprising シュプレヒコール+, 無自覚チャーム+, 存在感+, 大胆不敵+, one 楽観的 and two 楽観的+. The late hands show two distinct problems.

- In the original final, the player used タイミングの基本+ on turn 5, 思考の基本+ on 6 and ステップの基本 on 9. None of the nine initial hand slots on turns 10–12 contained 基本. Three contained 眠気.
- On the retry, the turn 9 scan showed **29 total cards and four 眠気**, three in hand and one discarded. The permanent inventory had one. The extra cards are consistent with a doubled スリリング+ and one 無自覚チャーム+. Playing 存在感+ left only the three 眠気. On turn 10 the solver chose ステップの基本+ from a hand with two basics. On turn 11 it used 大胆不敵+ and 演出計画 while another basic sat in hand. Turn 12 started at **25,124**, then 天下無双 and 無自覚チャーム+ took the last observed score to **75,210**.

### What the game retained

| Evidence | First final | One free retry |
|---|---|---|
| Turn order | Vi Da Vi Vo Vi Vi Da Da Vo Vo Da Vi | Da Vo Vo Da Vi Vi Vi Vi Da Vo Da Vi |
| Opening | 36 HP, two drinks, 集中 8, score boost 15%, 好調 0 | Same resources and counters |
| Placement | Sixth, failed | Sixth, failed |
| Ranked rivals | 395,627 / 251,696 / 136,457 / 122,306 / 119,360 | 398,292 / 260,467 / 132,195 / 124,564 / 117,605 |
| Player score | 77,125–119,360, exact value clipped | 75,210 on the last HUD, exact row clipped |
| Evaluation | 13,635–14,269 calculated | **13,607 S displayed** |

Both rankings clipped Lilja's numeric score. The first trace truncated 77,125 to 77 on its last decision, invalidating its simulated endpoint of 13,793. The interrupted review issued no retry request. The corrected review used the fifth-place ceiling, then the controller requested and confirmed the same free retry once. The retry's final HUD and simulator agree on 75,210. A daily reset interrupted the ranking animation at 05:00 JST. The table uses the post-reset official ranking after the campaign resumed. The intermediate opponent scores were still changing.

The retained 4,774 stats contribute 10,025. The first-place 36,833-point midterm contributes 2,454. The final contributes 1,128, with zero placement bonus. These sum to **13,607**. Rounding permits a final score from 75,200 to 75,266, consistent with the HUD. All three stats exceeded Lilja's criteria. The prior campaign’s +37 Visual rental bonus did not apply.

## Weekly record

The [18-week simulator comparison](agitato-simulator.md) separates direct lesson gains, recorded purchases and undated support bonuses.

Stats are **Vocal / Dance / Visual** after each interval, including nearby rewards. Grouped weeks lack reliable intervening readings. The opening drink took 257 / 182 / 321 to **257 / 186 / 323** with 70 P.

| Week | What happened | Stats | P |
|---|---|---|---:|
| 1 | Whey, class, change to 一発勝負 and pick 楽観的. | 357 / 186 / 325 | 70 |
| 2–3 | Class, 楽観的+ and 大胆不敵+. Supplies brought 180 P, パワフル漢方ドリンク and 演出計画. | 469 / 190 / 346 | 250 |
| 4 | SP Visual, Perfect. Used both drinks. Received 初星水 and 大声援+. | 533 / 260 / 589 | 330 |
| 5 | Shop. The ステージングの基本 deletion preview showed 330 → 230. No charge followed. | 573 / 260 / 589 | 330 |
| 6 | Class, ひと呼吸 and another 楽観的+. | 755 / 260 / 670 | 330 |
| 7–9 | Normal Dance, スリリング+ and whey. Rest restored 3 → 28 HP instead of visiting the shop. Training showed two available card slots and warned that more cards could be customized. The controller evaluated zero options and exited. | 832 / 466 / 764 | 410 |
| 10–11 | Midterm **first, 36,833** vs 21,911. Both drinks used. Three memories, orange medal and 天下無双. Outing previewed, rest confirmed at 19/36 HP. Supplies were also on the schedule. | 968 / ~546 / 912 | 410 |
| 12 | SP Visual, Perfect. ミックススムージー and 成功への道筋. | 1,050 / 634 / 1,250 | 490 |
| 13 | Whey 70, macchiato 100, タイミングの基本 upgrade 100, 静かな意志+ 110. Deletion canceled at 420 P. 成功への道筋 upgraded separately after leaving. | 1,050 / 642 / 1,252 | 110 |
| 14 | SP Visual. Used smoothie and whey. 天真爛漫, herbal drink and a ステージングの基本 upgrade. | 1,161 / 775 / 1,720 | 190 |
| 15 | Class, 始まりの合図+ once. | 1,361 / 775 / 1,737 | 190 |
| 16 | Normal Dance, Perfect. Used herbal drink. Iced coffee and トークタイム. | 1,488 / 1,390 / 1,866 | 270 |
| 17 | Trained one 楽観的+ for 70 + 40 + 40 and 存在感+ for 40. Both card slots used. The final entry showed another 30 Visual. | 1,488 / 1,390 / 1,896 | 80 |
| 18 | Sixth after one free retry. Final evaluation 13,607 S. | 1,488 / 1,390 / 1,896 | 80 before exam |

**Budget.** Opening 70 + supplies 180 + five lesson rewards of 80 = 650 P. The shop used 380 and training used 190, leaving 80. A 50 P W5 card fits that budget with later receipts held fixed. The extra card could change draws, later offers and Challenge bonuses. We cannot reconstruct that entire route.

The **4,008** increase from the first schedule includes the **240** first-place midterm award. The midterm score itself contributes **2,454** evaluation points, at most 216 short of the curve ceiling. Final criteria were 1,062 / 1,360 / 1,827. In battle the multipliers read 1,374% / 1,466% / 1,982%.

- **Lesson evidence.** All five lessons ran. W7 showed SP Vocal, which the controller missed. W16 ranked SP Vocal below normal Dance. Both Dance choices addressed a Dance deficit. SP Dance is unproven on either map. W7’s recorded 246 fits the +172 Dance receipt against a 250 limit. W14 logged a pass and an estimated 595. The change from 1,050 / 642 / 1,252 to 1,156 / 751 / 1,688 fits the 550 limit. Neither estimate proves a large missed payout.
- **Reconciliation.** W12’s opening Dance is inferred from 630 after +84, consistent with 466 + 80. W13’s closing Dance and Visual use the shop and lesson opening, consistent with two +4 drink bonuses and +2 Visual. The schedule still carried 634 / 1,250. Other gains include support and event effects. No previous campaign’s rental bonus is assumed.
- **Inventory.** The R-or-better counts at W10, W12, W14, W16 and W18 were **11 → 15 → 17 → 19 → 20**. The midterm’s 17 cards included 存在感+, 楽観的 ×1 and 楽観的+ ×2. 国民的アイドル+, シュプレヒコール+, 至高のエンタメ+ and 天下無双 brought that to 21 total. The next verified openings had 23, 25 and 26. The final six ordinary cards were 眠気, ステップの基本 with and without +, 思考の基本, タイミングの基本+ and ステージングの基本+. No later picker label counts as a second acceptance.
- **Items.** The three challenges were はつぼし手鏡（紫）, 初星名刺ケース（橙） and メイクアップミラー. They also raised rival scores. The inventory tracked 天性の才能, ピークタイムフラッグ, とうちょーのきろく, 仲良しアルバム and 星のリトルプリンス. The W10 item scores tied. The choices were はつぼしメダル（橙）, ガラスはつみ（橙） and はつぼし記章. Only one Legend card was permitted. [The comparison with 最高傑作](produce-agent.md#post-midterm-reward-audit) was inconclusive.

## Timing and evidence

Setup to the original final took **8 h 38 min** including pauses. Through the first handoff 29 controller segments ended in failure, 26 stopped and one was blocked. These are interruptions within one campaign. W5 included a shutdown and a gap of over 2½ hours. W17 selection to exam handoff took about 96 minutes. Neither delay carries a demonstrated point penalty.

[Reproduce the evidence](../docs/setup.md#second-agitato-run-review). All segment IDs use 20261212 UTC. Setup 101342 precedes the linked 101537 history. The 50 P offer appears in 134007 step 1. W9 is 143532 steps 35–36, W10 items 160120 step 1, W11 rest 160414 steps 11–13, W13 upgrade 163243 steps 6–12 and W17 payments 174250 through 184231. Match the midterm trace 1797087333 and original final 1797101489 to their own rankings. Older rival history and estimated targets are excluded.

The first final is trace 1797101489 and the retry is 1797104494. In the local 20261212 review archive, `w18t12` and `final-evidence-11032-1797104034` bound the first score. Segments 193028, 193519 and 193930 distinguish the interrupted review, request and confirmation. `r2t9` and the 04:52:43 JST inventory log show the retry hand and four 眠気. `retrytail-11418-1797105617` shows the late score. `final-evidence-11530-1797105991` gives the official ranking, `final-evidence-11538-1797106007` the failure and `final-evidence-11598-1797106126` the S result. Segment 200548 records 13,607. The retained grade is separate from all forecasts and earlier attempts. See `final-evidence-11620-1797106181`, `final-evidence-11621-1797106184` and `w18complete` for the memory and completion receipts.
