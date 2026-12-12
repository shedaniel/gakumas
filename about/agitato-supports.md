# Agitato support receipts · 12 December 2026

[Run review](produce-retrospective.md) · [Deck and grade replay](produce-deck-review.md) · [Reproduce the audit](../docs/setup.md)

**The six supports explain 208 opening stats, 9 max HP and 40 P.** They also boost lessons and award stats on specific events. The card catalogue can calculate the effect of each trigger. Only a record of the run can establish whether it fired.

The five owned levels and limit breaks come from the dated inventory matched to the setup. The rental confirmation showed 素敵なお仕事, unique to もうすぐ本番ですね. Its post-exam award at 15 or more cards rises from 19 to 26 to 37 Visual at levels 10, 35 and 60. The last guard receipt shows **+37**, which identifies level 60 and requires four limit breaks. The other producer's PLV 90 does not measure card level.

| Support ID and name | Level / breaks | Fixed benefits | Conditional gains and limits |
|---|---:|---|---|
| 0111 小悪魔になっちゃえ♪ | 40 / 0 | +52 Vi, +21 points Vi SP chance | +13 per Vi SP. Gaining a card while holding eight 好調 cards gives +16 Vi up to four times. Count unknown, 0–64. |
| 0007 まるで王子様みたいな | 40 / 0 | +52 Vi, +21 points Vi SP chance | +13 per Vi SP, +2 Vi per mental card acquired. |
| 0025 新たな挑戦の成功ですわ！ | 40 / 0 | +52 Vi, +21 points Vi SP chance | +4 per Vi lesson, +2 Vi per active card acquired. Its とうちょーのきろく item paid +15 Vi and 2 HP after class. |
| 0070 おい、来てやったぞ！ | 40 / 0 | +52 Da, +21 points Da SP chance | +13 per Da SP, +4 Da per drink. Its ピークタイムフラッグ can pay +20 Da and 5 HP on qualifying 集中 pickups at 700 Da or more, up to three times. |
| 0017 ほら、一緒に持と♪ | 50 / 2 | +7.5 points Da growth, +40 P | +4 per Da lesson, +2 Da per active card acquired. |
| 0099 もうすぐ本番ですね | 60 / 4 rental | +9 max HP | +39 Vi per basic change up to three times, +37 Vi after each qualifying exam, recover 7 HP after Vi SP. Its 素敵なお仕事 can add +25 Vi and 2 HP on changes at 400 Vi or more, up to three times. |

**What actually fired.** Guard references are zero-based. W4 (084016 entries 6–7) shows two +13 awards, +4 Vi and 7 HP. W14 (092213 entry 42) shows both +13s. W16 (entry 66) shows +13 and the observed +32 Vi above the direct lesson reward fits 13 + 13 + 4 + 2. Three Vi SP lessons therefore imply 90 Vi from lesson triggers alone. The lone Da lesson was normal. Four distinct drink receipts (082537 entry 23, 084016 entry 2, 092213 entries 5 and 36) account for at least 16 Da. The class item appears at 092213 entries 51–52, two readings of one event. The W6 and W11 confirmed basic changes support 78 of the possible 117 Vi from 0099. Do not assume all three changes or all item activations.

There are nine mental and five active named card confirmations. If each triggered its pickup bonus once, these decisions account for +18 Vi from 0007 and +10 Vi / +10 Da from 0025 and 0017. This is a partial count. Changes, shopping, resume gaps and repeated screens make confirmations different from a complete trigger log.

**Event uncertainty.** At levels 1, 20 and 40, 0099 unlocks the item, a +20 Vi event and a random basic change. Its own event bonus doubles that +20 to +40. Across all six second events the maximum is +130 Vi and +65 Da. Exact occurrence is unknown. The simulator assumes an 80% continuation chance per event and ordered windows of W1–6, W5–13 and W11–17. These probabilities are assumptions. The +100% skill support bonus on 0099 separately doubles 37‰ to 74‰ in eligible battles. The catalogue also exports SupportCardBonus values with unconfirmed meaning. The model does not treat those values as an extra stat award.

## Separate the start, lessons and exams

- The idol starts at 55 / 55 / 65, 28 HP and 0 P. Adding the six supports gives **55 / 107 / 221, 37 HP, 40 P**. The observed opening before the first drink was **140 / 182 / 321, 45 HP, 110 P**. This leaves +85 / +75 / +100, 8 HP and 70 P from other sources. Only the 存在感+ memory card is confirmed. The residual cannot identify the other memories or distinguish all account-wide effects.
- The idol and supports give 14% / 23.5% / 18% growth and add 0 / 21 / 63 percentage points to SP chances. The setup displayed 18% / 27.5% / 18% and lesson receipts showed 28.9% Da. The extra 4 Vo and 5.4 Da growth points above the catalogue estimate add about **43 stats** on the observed route. Additional growth has no bearing on the raw lesson cap.
- The inferred direct lesson awards sum to **2,529**, excluding card pickups, support triggers, exams and placement. The W4 score of 179 is reconstructed from the visible gains. The W16 gain matches an 800 Perfect much more closely than the tracker reading of 645. With the observed subjects, perfecting W4 would add about **86**. Making W7 and W12 SP as well adds another **147** if both reach Perfect. These isolate possible effects and do not imply SP availability.
- The replay assigns leftover points after splitting the excess to the trained stat and floors each growth-adjusted gain. This matches the recorded W7, W12, W14 and W16 movements. On the same route, the simulator's previous rounding and discarded remainder add just five in total. Rounding cannot explain a multi-hundred-point gap.
- The last schedule shows 4,711. One reconciliation is 649 after the starting drink + 550 from four classes + 2,529 direct lessons + 240 from winning the midterm + 37 after the midterm + 706 other gains. The 706 includes support and item effects above. Adding them again would double count them. The second +37 arrives **after the final**, followed by +120 for third, giving the exact 4,868 total used for the 15,893 result.
