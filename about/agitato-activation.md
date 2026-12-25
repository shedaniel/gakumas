# What early 最高傑作 buys in Agitato’s final

[Reproduce the comparison](../docs/setup.md#test-early-最高傑作-in-the-recorded-final) · [Recorded deck](produce-deck-review.md) · [January and March rules](hajime-legend-comparison.md#which-decisions-transfer)

**Keep early plays available.** When ordinary search wanted 最高傑作 before turn seven, forcing the best alternative through turn six lost **1,661 evaluation points** averaged over all 96 deals (paired 95% interval 1,314 to 2,009). This is the effect of denying early use, including lost chances to draw it again. It does not establish a fixed value per activation. Forcing immediate use or building an early reserve of 好調 gave no clear gain over search.

| Policy | Active by T6 | Plays through T9 | Mean final | Mean evaluation | Change from search (95% interval) | Fail | SS+ or higher | SSS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Search with recorded drinks | 70 | 1.56 | 245,217 | 17,165 | — | 9 | 32 | 7 |
| Defer through T6 | 0 | 0.57 | 166,389 | 15,503 | −1,661 (−2,009 to −1,314) | 38 | 3 | 0 |
| Play at first legal chance | 70 | 1.58 | 242,390 | 17,123 | −42 (−181 to +97) | 11 | 29 | 9 |
| Also build 好調 | 71 | 1.62 | 245,835 | 17,154 | −11 (−272 to +250) | 13 | 33 | 7 |
| Buy 初星黒酢, ordinary search | 69 | 1.71 | 252,960 | 17,298 | +133 (−355 to +621) | 14 | 36 | 11 |
| Buy 初星黒酢, reserve for early play | 96 | 1.97 | 278,509 | 17,714 | +549 (+86 to +1,012) | 6 | 47 | 9 |
| Buy 初星ホエイプロテイン, ordinary search | 79 | 1.78 | 276,045 | 17,733 | +568 (+87 to +1,049) | 6 | 45 | 12 |

Counts are out of 96 including failures. Plays through T9 are mean successful 最高傑作 plays. Every first place earned SSS, nobody reached SSS+. The changes use unrounded means.

**Where the gap opened.** Search and deferral produced identical results on 26 deals. On the other 70, search won 66 and lost four by evaluation. Across all 96 deals it gained 78,828 exam points (61,760 to 95,897), only 4,234 of them through T6. It added 4.03 card plays overall and reached T12 with 6.06 more Focus and 7.46 more 好調. On T8 and T12, the late 19.85× Visual turns, it scored 65,540 per turn versus 45,486, including opening effects. Both volume and value increased, from 2.36 to 2.88 plays per turn and from 19,237 to 22,797 points per card played. This last ratio includes passive points.

**Why a stricter rule did little.** Taking the first qualifying play through T6 changed action order on 17 deals and moved the first activation to an earlier turn on zero. The reserve policy intervened before the first activation through T6 when the planned turn end projected fewer than five 好調 after decay. It chose the highest-ranked play improving that balance, ignoring future gains. Through T9, search saw 最高傑作 on 170 distinct deal-turns, sometimes short of five on 21. Only nine ended with the card still in hand and insufficient 好調. The reserve cut that to four but added just 31 evaluation versus immediate play (−217 to +279). None of the 233 control plays missed the pile requirement.

**Buying access and choosing a target are different decisions.** Through T6 the targeted policy saved 黒酢 until it could fetch and immediately play 最高傑作 with five 好調 and at least ten cards in draw plus discard, or took a natural qualifying play first. It resumed search after activation or T6. It fetched the card 81 times, including 19 from discard. Ordinary search with 黒酢 selected it once. Against that same inventory, targeting gained **25,549 exam points** (+1,516 to +49,583) and **416 evaluation** (−67 to +898). Late Visual points rose by 10,821 per turn with only 0.04 more plays. The grade benefit remains uncertain and includes timing as well as target choice.

**Practical choice.** If offered at this price with the same deck and spare P, favor the extra play from ホエイ over keeping 青汁. The two 48-deal batches gained 467 and 670 evaluation. Targeted 黒酢 was statistically indistinguishable from ホエイ (−19, −527 to +488). There is little basis for a compulsory target, a five-stack floor or a general shopping rule.

## Why timing matters

The [six winning simulations](agitato-rerolls.md#what-the-hands-show) averaged 2.50 successful plays through turn nine versus 0.73 in the other 30. Only five winners and 13 others actually held the card. Among holders the averages were 3.00 and 1.69. Selecting by outcome mixes differences in decks, resources, play and luck.

In the March rules each play costs five 好調. With nine cards left across draw and discard it adds one 好調, one Focus, two draws and a play on each of the next three turns. Turn nine is the last chance to receive all three. The five-card hand limit sends excess draws to discard. 国民的アイドル+ can repeat the effect without another copy. Repeated effects count separately from successful plays. More 好調 also raises ordinary hits during 絶好調, and Agitato can score from it after a play with 眠気 in hand.

None of these 25 cards holds a card for later or selects one from the pile. アイドル宣言 and スリリング can draw and extend a turn. スポットライト draws on later turns. A played 最高傑作 goes to discard and can return after a reshuffle or via 初星黒酢. The drink needs space, takes two HP, makes the next two cards cost zero stamina and doubles stamina costs for one turn. Five 好調 is still required. Pulling the card reduces the qualifying pile by one.

## What was held fixed

The [offline replay](../tools/exam/archive/agitato/agitato_activation.rs) uses 96 deals, seeds 12340000–12340095, the December 12 schedule and 128-rollout q_v2 search with final utility. The 26th card is omitted. Each pair starts from the same deck and opening hand. The unknown pile is sorted then independently shuffled for search. Actual draws and reshuffles follow the engine, keyed by seed, card and shuffle cycle. Play can change what returns. The opening has 45 HP, 13 Focus, zero 好調 and 15% boost. Temporary support upgrades and uncertain customs are omitted. In both 黒酢 arms the drink is hidden from search while the hand is full or HP is below two. The archived 眠気 is mapped to the same internal card as generated copies, so the simulator’s target exclusion applies to both.

Evaluation uses 1,361 / 928 / 2,422, a 74,393 first-place midterm, the recorded rivals with ties lost, +37 Visual after the final and current placement rewards. The three drinks are 青汁, スタミナ爆発ドリンク and アイスコーヒー. Each purchase replaces 青汁 and leaves 365 of 445 P at the simulated SSR price. The actual W17 shelf is unknown. The comparison freezes other shopping, stats and pickup bonuses. It cannot price a different use of the money. Intervals are approximate paired 95% intervals on means across all deals. They cover seed variation only and are unadjusted for multiple comparisons.

## Offline and live targeting

[Search](../crates/gk-exam/src/search.rs) chooses a card for the current drink use. Future simulated picks can sample a target. The [desktop controller](../server/gk/agent/road.py) previously dropped that choice. It now checks the chosen card and its modifiers on a copy of the battle before touching a drink.

**Live pile selection remains unverified.** If search picks 初星黒酢 or ほっと緑茶, the controller stops with the drink untouched. We need to see how the game identifies draw and discard cards, distinguishes modified copies and confirms the selection. The existing hand-copy popup cannot establish any of those details. This check leaves search and the experiment policies unchanged.
