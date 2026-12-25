# Which activity should Lilja take?

**The choice depends on the week and what she can afford.** 初 Legend schedules 授業 separately in weeks 1, 2, 6 and 15. On the ordinary activity weeks, the published menu contains the following options. Rest is also possible with HP missing and a use left in the simulator.

| Week | Published activities |
|---|---|
| 3 and 11 | おでかけ (outing), 活動支給 (supplies) |
| 5 and 13 | Outing, supplies, 相談 (shop) |
| 8 | Shop. The recording also confirms rest. |

The simulator used to force the shop on week 8. With the recorded 3/36 HP and 410 P it now gives rest a priority of 305 and the shop 300, matching the controller. Those numbers rank today’s options. A separate experiment measures what happens to the final evaluation when we take each one.

## A low-budget week 11

This simulated checkpoint used the [second Agitato formation](agitato-second-review.md), **15/36 HP, 15 P, 21 cards and no drinks**. The simulated midterm was already won with 37,132. The live campaign had 19 HP and 410 P at this menu. Its result cannot establish which of these options would win with only 15 P.

| Activity | Mean final exam points | Mean evaluation | Paired change vs outing, approximate 95% interval | Passed | SS+ or higher |
|---|---:|---:|---:|---:|---:|
| Rest | 265,595 | 17,502 | +1,601 [411, 2,791] | 20/24 | 10/24 |
| Supplies | 262,871 | 17,386 | +1,485 [417, 2,554] | 20/24 | 10/24 |
| Outing | 197,539 | 15,901 | Reference | 17/24 | 3/24 |

Both versions of the weekly priority rules favored the outing in this position. With only 15 P, the 80 P card choice was unavailable. The outing restored full HP, provided a drink and changed a card while adding 眠気. Rest restored the same HP and preserved the deck. Supplies left 18 HP, 195 P, one drink and 22 cards. The comparison measures the net effect of each path, including later decisions. It cannot isolate the cost of 眠気 or any specific swap.

Rest led in the first 12 matched futures. Supplies led in the second 12. The combined difference of 115 evaluation points for rest had an approximate interval from −1,400 to +1,631. There is no clear winner between those two. The experiment took about 61 seconds across both batches, including recreating the initial state twice. It remains offline.

All failures count. Each pair uses the same independently sampled world for every activity. The intervals measure sampling noise in one simulated position. They omit uncertainty about menus, support effects, card selection and real play. The controller still uses the [existing priority rules](../docs/decision-policy.md#weekly-activity-and-picker-replacements). A general change needs evidence across different HP, budgets and decks.

[Inputs and reproduction](../docs/setup.md#compare-weekly-activities-offline) · [Recorded trials](../tools/exam/archive/agitato/agitato_activity_trials.jsonl)

## Faster offline comparison

A separate experiment screens the available choices in weeks 11 and 13. If a different choice leads, the simulator compares it with the current recommendation in four new futures with a stronger battle search. It uses final evaluation including failures and reports SS+ separately. A two-sample screen can discard the better action. The experiment leaves live recommendations and all pre-midterm decisions unchanged. The 24-pair study above used the original, more expensive comparison.

### Timing check on the second formation

In a [three-seed timing check](../tools/exam/archive/agitato/agitato_activity_timing.jsonl) the faster planner took **9.07 seconds per full simulated campaign** on average, including ordinary play. The standard simulation took **3.45 seconds**. All three pairs had identical histories through the midterm. Each planner run evaluated both W11 and W13, and in these cases every screen required a second comparison. Across those six comparisons the additional cost averaged about 2.81 seconds per menu.

| Seed | Standard seconds | Planner seconds | Standard evaluation | Planner evaluation |
|---|---:|---:|---:|---:|
| 13110000 | 3.15 | 9.90 | 13,590 | 16,021 |
| 13110001 | 3.15 | 7.53 | 16,898 | 16,016 |
| 13110002 | 4.06 | 9.78 | 16,997 | 14,414 |

The pilot changed four of six choices. One run improved and two declined. Neither arm reached SS+ in this sample. These were timing probes with the second recorded formation on a busy host. They cannot establish that the planner scores better. The [24-pair comparison](#a-low-budget-week-11) examines one position at a larger budget, and the [bounded planner](../docs/decision-policy.md#bounded-activity-challenger) uses inexpensive play, no optional redraws and very few independent continuations. Do not pool these studies or translate their timings into live decision latency.
