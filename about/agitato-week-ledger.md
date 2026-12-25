# Where Lilja's stats came from

[Run review](produce-retrospective.md) · [Exam criteria and lesson alternatives](agitato-criteria.md) · [Reproduce the ledger](../docs/setup.md#reconstruct-the-december-agitato-stats)

**The recorded run entered the final with 4,711 stats, ahead of all three completed simulation controls.** It then scored 175,135 and placed third. The five-support control entered with 4,500, scored 359,447 and placed second. Its higher evaluation came from the final score and placement. It had 128 fewer stats even after placement bonuses.

The [human comparison](hajime-mao-ledger.md) uses もりし's 麻央 entering the final with 5,373 versus Lilja's last schedule with 4,711. That gap is 662 before final rewards. The characters, equipment and stat priorities differ. No full week-by-week human stat readings are available to prove higher gains on every lesson. Even assuming five SP Perfects for 麻央, the estimated difference in raw lesson payouts is 191 before growth. The fourth human lesson's Perfect is unconfirmed. The rest cannot be assigned to a particular cause from those screenshots.

## From opening to final

Each row ends after the indicated actions, normally at the following schedule. Read all triplets in Vo / Da / Vi order. The simulation columns are cumulative totals for the [original control traces](../tools/exam/archive/agitato/agitato_week_controls.json). The first two columns of simulation results used five known supports with inferred memories. The last two use the 12080001 seed with the opening stats, HP and P pinned, and the named rental at levels 40 or 60. These single trajectories illustrate mechanisms. They do not estimate averages.

| After | Live triplet | Total | Change | 12080000 | 12080001 | Rental 40 | Rental 60 |
|---|---|---:|---:|---:|---:|---:|---:|
| Opening drink | 140 / 186 / 323 | 649 | — | 572 | 572 | 649 | 649 |
| W1 class | 240 / 200 / 327 | 767 | +118 | 692 | 692 | 771 | 771 |
| W2 class | 340 / 218 / 378 | 936 | +169 | 828 | 810 | 889 | 889 |
| W3 supplies | 340 / 222 / 396 | 958 | +22 | 852 | 814 | 913 | 913 |
| W4 SP Vi | 376 / 265 / 612 | 1,253 | +295 | 1,102 | 1,162 | 1,261 | 1,261 |
| W5 shop | 376 / 265 / 614 | 1,255 | +2 | 1,138 | 1,186 | 1,269 | 1,269 |
| W6 class | 526 / 265 / 735 | 1,526 | +271 | 1,322 | 1,340 | 1,442 | 1,442 |
| W7–9 Da, shop, training | 588 / 458 / 895 | 1,941 | +415 | 1,731 | 1,787 | 1,893 | 1,893 |
| W10–11 midterm, outing | 668 / 548 / 1,129 | 2,345 | +404 | Failed midterm | 2,071 | 2,209 | 2,232 |
| W12 Vo | 920 / 626 / 1,231 | 2,777 | +432 | — | 2,593 | 2,758 | 2,793 |
| W13–14 supplies, SP Vi | 1,026 / 752 / 1,701 | 3,479 | +702 | — | 3,301 | 3,474 | 3,536 |
| W15 class | 1,226 / 774 / 1,718 | 3,718 | +239 | — | 3,518 | 3,691 | 3,755 |
| W16–17 SP Vi, visit | 1,361 / 928 / 2,422 | 4,711 | +993 | — | 4,500 | 4,545 | 4,598 |
| Final rewards included | 1,401 / 968 / 2,499 | 4,868 | +157 | — | 4,740 | 4,571 | 4,875 |

W9 is the last reliable pre-midterm schedule and can include a stale component. W12 combines two adjacent reads. The final triplet is reconstructed. The [ledger tool](../tools/exam/archive/agitato/agitato_ledger.py) checks the raw guard entries, including the early Dance misread of 3,186 and the 100 placeholders after resumes.

The [weekly replay](../docs/setup.md#reconstruct-weekly-produce-evaluations) recovers 15 of 18 week entries on this route. W8, W11 and W14 lack trustworthy full readings. W10 carries the last observed stats. Only later entries include the 74,393-point first-place midterm. The W18 forecast used 1,361 / 928 / 2,422 and estimated 14,997 評価値 with a middle 80% range of 13,592–16,364. The measured 15,893 appears separately. The original cumulative Challenge counters were incomplete, so this replay uses the planner’s rival prior.

## What each lesson paid

These columns separate the lesson from all nearby bonuses. **Only the window totals above are observed changes across complete stat lines.** The live split below is an estimate supported by intermediate stat reads. The trained stat gets Clear, overflow is divided by three, the remainder goes to the trained stat, and each grown value is rounded down. This fits visible partial awards. It is a reconstruction hypothesis, not a confirmed game formula.

Setup shows 18 / 27.5 / 18% growth. Later results show 28.9% and 18% without a full labelled triplet. Assigning the 28.9% to Dance fits the W4, W7 and W12 gains. The origin of the extra 1.4 points is uncertain. Using 27.5% instead reduces the five estimated direct lesson gains by seven points in total. The archived simulator used 14 / 23.5 / 18%, dropped the remainder and rounded to nearest.

| Week | Live evidence | Likely raw | Estimated direct Vo / Da / Vi | Other gains within window | Five-support 12080001 action and direct gain |
|---|---|---:|---|---:|---|
| 4 | SP Vi, Clear, below cap 250 | ~179 | 36 / 39 / 138 = 213 | 82 | SP Vi Perfect, 296 |
| 7 | Da Perfect, normal tier fits | 250 | 62 / 185 / 62 = 309 | 106 | SP Da Perfect, 361 |
| 12 | Vo Perfect, normal tier fits | 330 | 252 / 74 / 68 = 394 | 38 | SP Da Perfect, 484 |
| 14 | SP Vi, gains fit cap | ~550 | 106 / 116 / 436 = 658 | 44 | SP Da Perfect, 666 |
| 16 | SP Vi, gains fit cap | ~800 | 135 / 148 / 672 = 955 | 38 | SP Vi Perfect, 946 |

- W4 shows 376 Vo and 261 Da, then a +4 Da drink with 534 Vi. After the lesson, 78 more Vi arrived before W5. Even at the same SP tier, the player lost ground on the direct award and recovered some through other effects.
- W7 shows 588 / 450 / 797 at the end. W12 shows 622 Da and later 626 after a +4 drink. These support the normal-tier estimates despite unreliable battle scores.
- W14 reached 1,233 Vi with 280 to Clear. The next read shows 1,669 Vi, a gain of 436, consistent with flooring 370 × 1.18. Two +13 SP effects appear among the subsequent bonuses.
- W16 shows 455 to Clear and the Perfect limit increasing from 710 to 800. Vi moved from 1,718 to 2,173 at Clear. A later clipped read begins with 2390. The increase of 135 Vo independently fits 115 × 1.18 rounded down. The pair fits a capped 800 lesson and 32 additional Vi. The old mirror value of 645 conflicts with these gains. A result banner explicitly confirming 800 was not captured.

## Reconciliation without double counting

| Component before the final | Live | Five supports | Rental 40 | Rental 60 |
|---|---:|---:|---:|---:|
| Opening | 649 | 572 | 649 | 649 |
| Four classes, direct | 550 | 550 | 550 | 550 |
| Five lessons, direct after growth | 2,529 | 2,753 | 2,625 | 2,640 |
| Midterm first-place stats | 240 | 240 | 240 | 240 |
| All remaining changes | 743 | 385 | 481 | 519 |
| **Total** | **4,711** | **4,500** | **4,545** | **4,598** |

The five-support comparison is +77 at opening, −224 in direct lesson gains and +358 elsewhere, net +211. Other changes include story and support events, card and drink triggers, any midterm support bonus, and measurement error. They are a residual, not a measured support payout. The opening moved from 80 / 152 / 271 at support setup to 140 / 182 / 321 before the first drink, then 140 / 186 / 323. These snapshots cannot isolate each memory or rental contribution. The W10–11 change of 404 includes 240 for first place, leaving 164 across other effects. Do not add those effects twice.

After the final, guard entry 83 of segment 092213 explicitly shows a 15-card condition, +37 Vi and the value 2,459. That matches the level-60 skill on rental もうすぐ本番ですね. The raw Dance string is 3928, above the cap. The audit retains 928 from the schedule. Third adds 40 per stat. The [Rust grading check](../tools/exam/produce_fidelity.py) then yields exactly 15,893. Post-exam bonuses do not affect the score earned during that exam.

## Same basis across players

The following comparison uses the actual trained subjects for each route. Each cell is **raw award + growth = direct gain**. Base and growth exclude all card, drink, lesson-end and other triggers. 愛幸P's 手毬 values come from the [supplied video](hajime-video-ledger.md). They also match the 38.3 / 38.5 / 8.5% growth calculation, rounding down each axis. The [麻央 column](hajime-mao-ledger.md) assumes the listed SP subjects, 38 / 13 / 26.5% growth, and a hypothetical Perfect at W14. Agitato uses the reconstruction above. The original simulated run uses its archived rounding and growth inputs.

| Lesson | Agitato estimate | 愛幸P, 手毬 | もりし, 麻央 scenario | 12080001 five supports |
|---|---:|---:|---:|---:|
| W4 | 179 + 34 = 213 | 250 + 78 = 328 | 250 + 74 = 324 | 250 + 46 = 296 |
| W7 | 250 + 59 = 309 | 300 + 96 = 396 | 300 + 76 = 376 | 300 + 61 = 361 |
| W12 | 330 + 64 = 394 | 400 + 131 = 531 | 400 + 125 = 525 | 400 + 84 = 484 |
| W14 | 550 + 108 = 658 | 550 + 182 = 732 | 550 + 174 = 724 | 550 + 116 = 666 |
| W16 | 800 + 155 = 955 | 800 + 272 = 1,072 | 800 + 208 = 1,008 | 800 + 146 = 946 |
| **Total** | **2,109 + 420 = 2,529** | **2,300 + 759 = 3,059** | **2,300 + 657 = 2,957** | **2,300 + 453 = 2,753** |

The video route gained more on each lesson under this reconstruction. Its 530-point lesson advantage consisted of 191 more raw points and 339 more growth. At W16 both routes have 800 base points, but 手毬 trained Dance with 38.5% growth and Agitato trained Visual at 18%. The difference was 117 after growth. At final entry 手毬 had 5,232 against Agitato's 4,711. That **521** difference reconciles as +66 opening (715 versus 649), +530 lessons, equal 550 class and 240 midterm awards, and −75 in remaining gains (668 versus 743). The 14 after 手毬's opening are inside the 668.

Conditional fixed payouts for W4 / W7 / W12 / W14 / W16 are 30 / 4 / 0 / 30 / 30 for Agitato, 36 / 23 / 36 / 36 / 23 for 麻央 and 30 / 17 / 17 / 17 / 30 for the five-support simulator. They are part of the other-gains bucket. The two Vi SP bonuses of 13 plus the ordinary Vi bonus of 4 **make** 30. Never add 13 separately. Including those fixed payouts gives 麻央 an estimated 488-point advantage, or 150 at W14 Clear instead of Perfect. Other triggers and the opening account for the rest of that 662-point comparison.

The [video ledger](hajime-video-ledger.md) separately attributes 23 / 23 / 30 / 23 / 30 to 手毬's fixed lesson-end effects. The 129 is inside the 668, so it is excluded from the direct gains above.

The [January first-place award](https://github.com/vertesan/gakumasu-diff/blob/bcdae0d63f5e446e077fff91558f6bbf47dba2bb/ProduceStepEventDetail.yaml#L38347-L38354) was +120 per stat. This reconciles [麻央’s grade](hajime-mao-ledger.md) at 23,730. The later +160 award would inflate it by 252 evaluation. Neither award changes the pre-final comparison.

## Which account bonuses do we actually know?

Agitato's base growth is 14 / 16 / 18%. The six supports [resolved at their observed or inferred levels](produce-deck-review.md) bring this to **14 / 23.5 / 18%**. The support selection screen shows **18 / 27.5 / 18%**. That leaves a four-percentage-point difference each in Vo and Da before memory selection. The stored setup and inventory snapshots do not isolate 特訓, 才能開花 or True End unlocks for this account. The corresponding opening estimate from the idol and known support skills is 55 / 107 / 221 versus 140 / 182 / 321 before the first drink. The gap of 85 / 75 / 100 includes all other effects before this checkpoint.

Memory popups identify 存在感+ at the start and 国民的アイドル+, シュプレヒコール+ and 至高のエンタメ+ after midterm. The [candidate check](../tools/exam/archive/agitato/agitato_progression.py) finds eight possible combinations in the recorded inventory. Only #174 / #4 / #54 / #81 contributes the inferred additional 1.4 percentage points of Dance alone, from #54. Its listed starting bonus is 60 / 45 / 50, while the change from support selection to the opening before the drink is 60 / 30 / 50. No combination matches both differences using the resolved inventory alone. The [memory review](agitato-memory-review.md) finds just this one set after checking acquisition times. Counting the two overlapping reads of #81's first line once explains the extra 15 Dance. Equipped IDs remain unconfirmed.

The [loadout simulator](../crates/gk-produce/src/loadout.rs) applies known support and memory growth to the idol's master base. It has no separately verified talent, training or True End progression for this account. The [live planner](agitato-criteria.md) can instead consume the full displayed percentage row, verified twice, without stacking any inferred extra bonuses. The 18 / 28.9 / 18% historical analysis remains a reconstruction.
