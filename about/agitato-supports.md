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

- The idol starts at 55 / 55 / 65, 28 HP and 0 P. Adding the six supports gives **55 / 107 / 221, 37 HP, 40 P**. The observed opening before the first drink was **140 / 182 / 321, 45 HP, 110 P**. This leaves +85 / +75 / +100, 8 HP and 70 P from other sources. The [memory audit](agitato-memory-review.md) identifies all four card grants. Their names alone cannot identify every memory ability or distinguish all account-wide effects.
- The idol and supports give 14% / 23.5% / 18% growth and add 0 / 21 / 63 percentage points to SP chances. The setup displayed 18% / 27.5% / 18% and lesson receipts showed 28.9% Da. The extra 4 Vo and 5.4 Da growth points above the catalogue estimate add about **43 stats** on the observed route. Additional growth has no bearing on the raw lesson cap.
- The inferred direct lesson awards sum to **2,529**, excluding card pickups, support triggers, exams and placement. The W4 score of 179 is reconstructed from the visible gains. The W16 gain matches an 800 Perfect much more closely than the tracker reading of 645. With the observed subjects, perfecting W4 would add about **86**. Making W7 and W12 SP as well adds another **147** if both reach Perfect. These isolate possible effects and do not imply SP availability.
- The replay assigns leftover points after splitting the excess to the trained stat and floors each growth-adjusted gain. This matches the recorded W7, W12, W14 and W16 movements. On the same route, the simulator's previous rounding and discarded remainder add just five in total. Rounding cannot explain a multi-hundred-point gap.
- The last schedule shows 4,711. One reconciliation is 649 after the starting drink + 550 from four classes + 2,529 direct lessons + 240 from winning the midterm + 37 after the midterm + 706 other gains. The 706 includes support and item effects above. Adding them again would double count them. The second +37 arrives **after the final**, followed by +120 for third, giving the exact 4,868 total used for the 15,893 result.

## Could the owned cards deliver more growth?

**Yes, but replacing a support purely for growth has no clear advantage.** The [offline sweep](../docs/setup.md) evaluated 7,624,512 five-card combinations from the 64 センス or Free cards among the 99 dated inventory entries. It used their actual levels, fixed the 0099 rental and held growth outside the six supports constant. Dropping the uncertain OCR match 3-0004 did not change the best totals. There were 63,093 distinct growth and SP combinations.

Using +90 caps and all five SP Perfects lets us compare the same raw points. The recorded Agitato subjects were Vi / Da / Vo / Vi / Vi. The reference player took Vo / Vo / Da / Vo / Da. These are controlled lesson yields, not measured run totals.

| Growth and subjects | W4 | W7 | W12 | W14 | W16 | Sum |
|---|---:|---:|---:|---:|---:|---:|
| Agitato 18 / 28.9 / 18%, recorded subjects | 299 | 372 | 478 | 658 | 955 | 2,762 |
| Reference 38.3 / 38.5 / 8.5%, Agitato subjects | 303 | 396 | 530 | 649 | 936 | 2,814 |
| Reference rates and reference subjects | 328 | 396 | 531 | 732 | 1,072 | 3,059 |
| Replace 3-0025 with 2-0000, Agitato subjects | 306 | 376 | 482 | 678 | 986 | 2,828 |
| Highest owned growth yield, Agitato subjects | 329 | 388 | 512 | 733 | 1,069 | 3,031 |

The reference rates alone added 52 on Agitato's subjects. Matching the reference route added another 245 with those rates. This comparison excludes differences in the idol, exam multipliers and support rewards.

**Opportunity cost.** The largest lesson total used 3-0005, 3-0017, 3-0003, 3-0011 and 2-0000. It gives 26 / 28.9 / 36.4% growth. It also loses all 208 opening stats from owned supports and drops Da / Vi SP bonuses from 21 / 63 to 0 / 21 points. Assuming the simulator's 25% base SP chance, Perfect in either tier and no subject switches, the expectation for lessons plus support opening stats falls from 2,844 to 2,771. The best such narrow estimate, 2,913, replaces both Da supports with 3-0011 and 2-0000, losing 40 opening P, Da growth and Da SP chance. Keeping all SP bonuses can still give 2,865 on guaranteed SP Perfects but sacrifices 7.5 Da growth points and 40 P. None of these totals prices HP, event rewards or the effect of the stat mix on the final.

**The cleanest one-card test** replaces 新たな挑戦の成功ですわ！ (3-0025) with 体当たりのラブコール (2-0000, SR Lv40, three limit breaks). Vi rises from 18% to 23.4%, with the same SP chances. At the inferred actual lesson scores that adds 63 Vi. Deduct 52 starting Vi, add 21 from three SP triggers and 18 across two exams. Deduct the original 12 from three Vi lessons and 10 assuming five recorded active confirmations triggered gains. The original item appeared before the W2 class, so one confirmed to three possible class activations are worth 15–45 Vi and 2–6 HP. If both cards' second events fire, the SR awards 26 instead of 30. That puts the swap **between −30 and 0 Vi entering the final, or −21 to +9 after the final**. The extra card お姉ちゃんだもの！ and lost random upgrade could change the result further. A matched experiment would be useful, but the numbers do not justify a live switch.

**Other observed rental.** In the second setup, the 101342 audit entries 21–23 show a 65 Vo increase when selecting the friend with 仲良しアルバム, consistent with 3-0122 at Lv60. The owned copy was only Lv50. That rental adds 21 points of Vo SP chance and 65 starting Vo, with no growth increase. It gives up 9 max HP, +37 Vi per qualifying exam, up to +117 Vi on basic changes and the Vi SP heal. Its own conditional Vo and HP gains depend on the route.

## Which missing items could affect Agitato?

**Two of the twelve gaps from owned supports now work.** Across the 64 compatible cards in the December inventory, 38 distinct items can come from unlocked support events. 美鈴からの贈り物 (2-0001, Lv40) and 誓いの花びら (2-0013, Lv1) upgrade one random eligible card after a Vocal or Visual SP lesson respectively, once the matching stat reaches 400. The other ten unresolved items all come from Lv1 supports. They cover exam entry, HP checks, drinks, card choices, trouble removal and generating a card in hand.

Only 美鈴からの贈り物 appeared among the original gaps in saved item lists. It had two reward popups and appeared in 12 saved segments. Resumes can repeat an item. The Challenge menu also showed 初星ハット（紫） twice. Its outing reward and later exam effects remain unresolved. Neither observation establishes that the item activated.

With the December 11 opening of 301 Vocal, 226 Dance and 214 Visual, a simulated week 4 Vocal SP clear reached 409 Vocal in both versions. The new rule upgraded one card and the owned Lv40 3-0003 paid **3 extra Visual**, reaching 217. This comparison holds the saved opening fixed and uses a test formation. It does not measure a grade change.

The [offline audit](../docs/setup.md#p-item-catalog-audit) found no missing item rules among the five Dance supports, either recorded rental (0099 and 0122), or the six recorded slot-one choices. Eight gaps appear across all compatible SSR support events, including one also owned. Their presence in the catalogue says nothing about current rental availability. The 58 compatible memories bring a card and eligible abilities. None of their 227 ability entries grants a P-item.
