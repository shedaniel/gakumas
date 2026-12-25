# Why Dance matters for Lilja's final

[Recorded run](produce-retrospective.md) · [Known cards and missing slots](produce-deck-review.md) · [Reproduction](../docs/setup.md#replay-exam-criteria-and-turn-order)

**Agitato's exam puts Visual first, Dance second and Vocal third.** The final still applies a penalty to all three multipliers when Dance misses its criterion. In the December 12 recording, Dance was 928 against 1,360. The final had enough excess Visual to cover that gap at the same stat total.

## Where the priorities come from

The [pinned data](../server/gk/exam/master_pin.json) covers 167 idol cards, 14 characters and nine Legend exam profiles. The [extractor](../tools/exam/masterdata.py) follows each card's `produceStepAuditionDifficultyId` to the phase-specific `ProduceStepAuditionDifficulty` record for `produce-006`, then to `ProduceExamBattleConfig`. It divides the three criteria by their sum and rounds each share to four decimals. All 14 Lilja versions in this extract use the same profile. Across the roster each character has a consistent profile here, and several characters share one.

Numbers in the table are in Vocal / Dance / Visual order. Turn counts are the [Rust model's predictions](../crates/gk-produce/src/pick.rs).

| Idol card | Growth | Midterm criteria | Midterm turns | Final criteria | Final turns |
|---|---|---|---|---|---|
| 葛城リーリヤ【白線】 | 14 / 16 / 18% | 323 / 414 / 556 | 2 / 3 / 5 | 1,062 / 1,360 / 1,827 | 3 / 4 / 5 |
| 葛城リーリヤ【Agitato】 | 14 / 16 / 18% | 323 / 414 / 556 | 2 / 3 / 5 | 1,062 / 1,360 / 1,827 | 3 / 4 / 5 |
| 藤田ことね【学園生活】 | 4 / 17 / 21% | 324 / 583 / 389 | 3 / 4 / 3 | 1,063 / 1,913 / 1,276 | 3 / 5 / 4 |

Kotone illustrates why growth and exam priority must be kept separate. Her fastest growth is Visual but the exam favours Dance. Training alters the score multipliers. Exam weights come from the card and phase. Lilja's midterm weights are 24.98 / 32.02 / 43.00%, her final weights 24.99 / 32.01 / 43.00%. The model rounds the lowest and middle shares times the turn count to the nearest integer (half up), assigns the remainder to the top type and reserves the last three turns in ascending weight order. This rule fits the observed Agitato exams. The master data provides criteria and total turns without an explicit algorithm for individual turns. Kotone's 2.5 rounding boundary needs an independent capture.

## Replaying the shortfall

The [offline check](../tools/exam/archive/agitato/agitato_criteria.py) uses 256 paired deals, the 25 known cards, 13 opening Focus and 15% boost, the recorded drinks and the corrected December 12 schedule. The unknown slot is omitted. These are final scores from the distilled policy, conditional on a particular deck. The intervals are approximate 95% intervals on the paired mean change. They exclude uncertainty about card identity, support effects and game rules.

| Visual moved to Dance | Dance | Mean final | Change (95% interval) |
|---:|---:|---:|---:|
| 0 | 928 | 125,049 | — |
| 60 | 988 | 125,453 | +404 (−2,231 to +3,039) |
| 245 | 1,173 | 134,150 | +9,101 (+4,168 to +14,034) |
| 395 | 1,323 | 138,486 | +13,437 (+7,926 to +18,948) |
| 431 | 1,359 | 139,635 | +14,586 (+8,621 to +20,551) |
| 432 | 1,360 | 151,054 | +26,005 (+18,837 to +33,173) |
| 455 | 1,383 | 152,161 | +27,112 (+20,024 to +34,200) |

At 1,360 all three multipliers improve from 11.30 / 9.24 / 19.85 to 12.98 / 14.48 / 20.39. Only one of those 256 trials beat the recorded 387,596 first-place rival. This identifies a way to improve typical results. A dependable SSS still requires substantially more scoring power.

## Was Dance available?

Weeks 14 and 16 both listed Dance as an alternative. Week 14 was recorded as week 13 with Dance still at the placeholder 100, so the quantitative comparison uses week 16 only. Its schedule read 1,226 / 774 / 1,718. The saved options marked every lesson normal. The earlier [run review](produce-retrospective.md) identified an SP Visual confirmation. We compare SP Visual and normal Dance under that assumption. No saved week 16 tile image resolves the other SP flags.

[The planner](../crates/gk-produce/src/pick.rs) already computes the global penalty when comparing actions. The recorded input with no cap bonus reproduced its Visual choice. Restoring +90 while keeping all lessons normal switched it to Dance. Marking Visual SP and using +90 switched it back to Visual, 1,376 versus 1,346. Supplying the reconstructed 18 / 28.9 / 18% growth then changes the pick to Dance, 1,587 versus 1,401. Its default assumes Perfect. The full simulator supplies per-stat support growth and SP chances and the [loadout search](../crates/gk-produce/src/loadout_search.rs) evaluates those runs. The desktop schedule planner can fall back to idol growth, 50% future SP chances and a 2.01 final rival multiplier when exact support inputs are absent.

The second experiment pairs 128 lesson deals per assumption with fresh paired final draws and the observed rival results. For week 16 the reconstruction removes バズワード and restores base 勢い任せ. It assumes the other 24 cards, the recorded lesson item effects including a Dance-only extra play, no lesson drinks used, and independent opening draws. The final always uses the same 25 cards. The effects of other acquisition sequences, different shops and HP carryover remain unknown. The recorded lesson mirror started at 30 HP with no reliable HUD read. A second scenario uses 36. Master Clear / Perfect including the +90 cap are 395 / 720 for Dance and 455 / 800 for SP Visual.

| Assumptions | Mean evaluation, Visual | Mean evaluation, Dance | Dance change (95% interval) | SS or higher out of 128, Visual → Dance |
|---|---:|---:|---:|---:|
| Other gains except Vi-only triggers, 30 HP | 14,661 | 15,057 | +396 (+198 to +594) | 27 → 36 |
| Other gains except Vi-only triggers, 36 HP | 14,661 | 15,054 | +393 (+194 to +592) | 27 → 36 |
| Pre-lesson stats and growth alone, 36 HP | 14,546 | 15,028 | +482 (+287 to +676) | 25 → 36 |

Dance reached Perfect 125 times and SP Visual 123 times at both starting HP values. The first two rows subtract the [estimated SP award](agitato-week-ledger.md) at 800 from the final schedule. They retain the remaining six Dance and two Visual points in both cases, and the 30 Visual lesson bonuses only on Visual. The last row excludes those extras entirely. All cases add the verified 37 Visual after the exam and apply the actual ranking thresholds. Each comparison had at most one SSS hit per option. Using 645 as the actual Visual score would overstate unrelated gains. That previous sensitivity has been superseded by the stat evidence.

**Decision rule to test.** With the inferred growth, a normal Dance Perfect projects 1,353 / 1,429 / 1,847. Removing the Visual-only 30 raises the lesson score needed for all three criteria from 593 to 668. At Clear alone, both Dance and Visual would fall short. The W16 choice favours Dance under this model. It depends on the available lessons, actual growth and ability to score above that threshold.

## Does the early order matter?

The two recorded finals began with Visual and ended Vocal, Dance, Visual. Their first nine turns differed. A live schedule overrides any prediction. For an unknown schedule, this experiment compares the emulator's fixed interleave with both recordings and two hypothetical shuffles. Each keeps the type totals and the last three turns. One locks turn 1 to Visual. Neither distribution has been established as game behaviour.

| First turns | Mean final | Change from emulator (95% interval) | Gain from moving 432 to Dance |
|---|---:|---:|---:|
| Emulator interleave | 136,544 | — | +24,912 |
| December 12 | 125,049 | −11,494 (−20,352 to −2,637) | +26,005 |
| Earlier recording | 124,423 | −12,120 (−21,674 to −2,566) | +27,717 |
| Shuffled, Visual first | 134,379 | −2,165 (−10,010 to +5,681) | +25,439 |
| Shuffled, any first | 137,294 | +751 (−8,977 to +10,478) | +24,644 |

Both observed schedules scored lower than the fixed interleave. The difference between the shuffles was +2,915 for allowing any first turn (−7,303 to +13,133), too uncertain to select a default. The benefit of reaching the Dance criterion persisted in all five cases. The trial uses a separate seed per deal for turn order, shared between the two stat lines. No game or simulator defaults changed.

## How the desktop planner uses growth

The weekly planner now uses a complete growth row when the final setup or weekly schedule shows it twice for the current idol. Those percentages already include equipped bonuses. The planner passes them through once and keeps exam priorities separate. Partial readings and old saves fall back to the idol rates when no verified row exists. The W16 comparison uses a reconstruction to test the decision. It does not backfill this historical run or make an assumed formation count as equipped.

In the second Agitato run, Week 7 had 755 Vocal, 260 Dance, 670 Visual and 19/36 HP. The controller missed the SP badge over Vocal. Replaying the image through the corrected detector identified only Vocal as SP and recovered the displayed 18.0%, 21.4% and 18.0% growth rates. With the same +90 lesson cap bonus the planner still ranked Dance first at 556.61, ahead of SP Vocal at 540.63 and Visual at 502.70. These are planning scores. The replay cannot tell us the actual outcome of the unplayed Vocal lesson.
