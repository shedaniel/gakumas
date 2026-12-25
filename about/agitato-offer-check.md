# Can a short card ranking discard the best Agitato offer?

[Reproduce this check](../docs/setup.md#check-the-w15-and-w16-card-rankings) · [Adaptive budget test](agitato-adaptive.md) · [Recorded deck](produce-deck-review.md) · [Turn search comparison](agitato-search.md)

**Keep close offers in contention.** On both pages, the highest mean with 2,048 fast deals also had the highest mean with 96 searched deals. But the default 32-deal screen put the W15 leader, 天真爛漫, **last**. The strongest evidence for selective rescoring here is instability across small samples. The search estimates are too imprecise to establish a different best card.

## How much does a swap buy?

Each row changes only the named week. Scores are raw final exam points. Both change columns compare with the same recorded-choice deck within their own method. Parentheses give approximate paired 95% intervals. The fast sample is independent of search.

| Final deck | Fast mean | Fast change, 2,048 deals | Search mean | Search change, 96 deals | Search ≥387,597 |
|---|---:|---:|---:|---:|---:|
| 準備運動+ and バズワード | 129,833 | — | 244,350 | — | 9/96 |
| W15 天真爛漫 | 134,779 | +4,945 (+1,771 to +8,119) | 252,917 | +8,567 (−12,527 to +29,661) | 10/96 |
| W15 飛躍+ | 127,808 | −2,025 (−5,113 to +1,062) | 249,222 | +4,872 (−14,737 to +24,481) | 4/96 |
| W16 大声援 | 131,575 | +1,742 (−1,597 to +5,080) | 230,901 | −13,448 (−33,785 to +6,888) | 6/96 |
| W16 静かな意志 | 136,919 | +7,085 (+3,741 to +10,429) | 248,530 | +4,180 (−19,621 to +27,981) | 9/96 |

Under search, 天真爛漫 beat 飛躍+ by 3,694 on average (−18,523 to +25,912) and 静かな意志 beat 大声援 by 17,629 (−5,320 to +40,577). The last column counts hits at the [fixed-field SSS threshold](produce-deck-review.md#how-often-would-this-final-reach-sss). The recorded final scored 175,135. The real draw, incomplete pile scan and one final cannot establish the effect of a different pick or the chance of a grade.

To isolate the effect of switching policies, we also ran the fast scorer on **the same 96 deals** as search. The baseline rose from 130,471 to 244,350. The relevant question is how much the *advantage over baseline* changed on each seed.

| Swap | Fast change on these 96 | Search change minus fast change (95% interval) |
|---|---:|---:|
| W15 天真爛漫 | +8,883 | −317 (−27,170 to +26,537) |
| W15 飛躍+ | +1,749 | +3,123 (−23,282 to +29,528) |
| W16 大声援 | +4,993 | −18,441 (−42,906 to +6,023) |
| W16 静かな意志 | +16,841 | −12,660 (−40,241 to +14,920) |

大声援 changed sides relative to バズワード, but its interval allows either sign. No swap shows a reliable shift in relative value. All differences use unrounded scores.

## What gets through the screen?

The current default screen, seed 5000, ranked 準備運動+ (119,363), 飛躍+ (113,817) and 天真爛漫 (113,207) at W15. At W16 it ranked 静かな意志 (147,834), 大声援 (128,742) and バズワード (119,363). The recorded W16 picker had preferred バズワード.

We split the 2,048 fast deals into consecutive batches. Each row tracks the card with the highest search mean. The same deals are regrouped for the larger batches.

| Card | First in 32-deal batches | Last in 32-deal batches | First in 128-deal batches | Last in 128-deal batches |
|---|---:|---:|---:|---:|
| W15 天真爛漫 | 36/64 | 8/64 | 12/16 | 2/16 |
| W16 静かな意志 | 31/64 | 11/64 | 13/16 | 1/16 |

Keeping only the top two after 32 deals would discard these contenders on 12.5–17.2% of batches. Neither trailed its batch leader by more than two paired standard errors on any 32-deal batch. That rule would drop only 15 of 192 candidate entries at W15 and 13 of 192 at W16. It saves little work here. This is a descriptive check on two pages, with the leader chosen from the same batch.

For high-impact offers with small gaps, first add fresh fast deals across all plausible choices. Use matched search on the remaining contenders when the decision matters enough to justify the cost. Avoid using fast scores alone to forecast grades. No agent policy changed.

## What changed in each replay

The December 12 run segment starting at 09:22:13 UTC records W15 step 69 with 準備運動 ahead of 天真爛漫 and 飛躍+, and W16 step 95 with バズワード ahead of 大声援 and 静かな意志. The baseline uses the [25 reconstructed final cards](produce-deck-review.md), including 準備運動+ in its final form. Each swap changes one slot, leaving the other week as played. Alternatives keep the upgrade shown on the offer. That gives no credit for possibly upgrading 天真爛漫 later. The result measures a final-deck change, with no replay of the intervening lessons, other acquisitions, spending or redraws.

All decks start with 45 HP, 13 Focus, 15% boost and the captured 青汁, スタミナ爆発ドリンク and アイスコーヒー. The order is **Vi Vi Vi Vo Da Vo Da Vi Da Vo Da Vi**, correcting the stage file from the trace. Multipliers are 11.30 Vo, 9.24 Da and 19.85 Vi. The experiment omits the unresolved 26th slot, uncertain customs and temporary support upgrades. The [earlier 48-deal check](agitato-rerolls.md#reconstructed-final-48-paired-deals) used different inputs including support upgrades. Its results are kept separate.

The fast score comes from Rust’s `eval_deck` with q_v2. The tool checks all six means against `rank_cards` on the first 32 of the separate 2,048 deals, with the final as the next exam and no skip. It also runs the picker with its default seed of 5000. These are retrospective screens on a known deck. The archived recommendations used incomplete inputs and earlier scoring rules.

Rust race uses q_v2 for rollouts, the Legend final utility and a 128-rollout budget per non-forced decision. Search gets a separately shuffled view of the unknown pile and follows its chosen targets. Both methods use the same keyed game draws. Shared cards keep their relative shuffle order by seed, base name, copy and cycle. A different opening card, especially the extra starting 静かな意志, or a different action can change hands and subsequent draws. The live controller had partial pile reads and a time budget. These simulations cannot recover the hands that would have appeared in the game.

Intervals are paired means ±1.96 standard errors over seeds, with no adjustment for multiple comparisons. They describe random deal variation under these assumptions. They omit uncertainty in the deck and rules.

## Reproduction

With the [archived inputs and release libraries](../docs/setup.md#check-the-w15-and-w16-card-rankings), run from the checkout root.

```sh
GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_offer_check.py --seed 12470000 --pairs 96
```

The shared draws span 12470000–12470095. The separate fast draws span 12470096–12472143. The five decks took about six minutes on one core. A repeat check reproduced all ten searched results on the first two seeds and the first 2,050 fast scores per deck exactly.
