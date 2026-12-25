# Which memories help Agitato?

[December run](produce-retrospective.md) · [Weekly ledger](agitato-week-ledger.md) · [Final deck](produce-deck-review.md) · [Reproduce](../docs/setup.md#compare-agitato-memories-offline)

**Test #174, #172, #4 and #81 together.** Moving シュプレヒコール+ from after the midterm to the start improved the W10 mean by **9,558** points on 384 paired deals. The same card was already in the final. Against the recorded rivals both arms passed all 384 midterms, so the gain in the score component of evaluation was only **22 points**. The fourth slot is the real uncertainty. #46 can rescue a deck missing 魅惑のパフォーマンス+, but that benefit shrank away when we accounted for an alternative actually offered in W2.

## Which four were equipped?

The inventory taken at 12:39 JST on 12 December predates the run. Indices are zero-based in that snapshot. Of 177 memories, 59 have a センス idol. #138 carries ロジック-only オトメゴコロ+, leaving **20 start and 38 after a passed midterm**. Only the marked produce card transfers. The six stage cards, contest stats, rank and P-items do not. An initial stat, P or growth ability applies from setup even if its card arrives later. A lesson roll still has to fire.

**Recorded run.** Guard entry 19 in 082537 and entries 7–9 in 085909 show the first four cards below, in order. Eight combinations match by name and upgrade. The phase labels leave one. #2, #17 and #126 give 存在感+ too late, and #172 gives シュプレヒコール+ too early. #72 gives base 国民的アイドル. The timing match is strong evidence for #174 / #4 / #54 / #81. We have no direct capture of their equipped IDs.

**Saved recommendation.** The 18:03 search file proposes #174 / #172 / #56 / #82, with support 0115 instead of 0017 and no rental in its trial. It was written after the 17:26 start. The later, parked run used different supports and a rental. Its opening also rose by 60 / 30 / 50 from the support screen (197 / 152 / 271 → 257 / 182 / 321) and showed 70 P instead of 110 after losing the 40 P support. Both later lesson scans contain 存在感+ and neither shows シュプレヒコール+. Those observations favour the earlier memory set. The incomplete deck and missing later popups leave it unverified.

| # and produce card | Card arrives | Offer PLv | Fixed opening benefits in Vo / Da / Vi order | Other recorded ability opportunities |
|---|---|---:|---|---|
| 174 存在感+ | Start | 31 | 15 / 15 / 15 | — |
| 4 国民的アイドル+ | After W10 | 25 | 20 / 15 / 0 and 40 P | Vo 40% 元気 +2. Raw scan also shows Da SP 60% Focus +2. |
| 54 シュプレヒコール+ | After W10 | 33 | 10 / 0 / 20 and Da growth +1.4 points | Da SP 60% Focus +2, Vo 25% reduced stamina cost for one turn |
| 81 至高のエンタメ+ | After W10 | 50 | Likely 15 / 0 / 15 | Da SP 40% Focus +2, Vi SP 35% reduced cost for two turns, probable Vi lesson-end 30% heal 4 |
| 172 シュプレヒコール+ | Start | 33 | 15 / 15 / 15 | — |
| 56 アイドル魂+ | After W10 | 35 | 0 / 15 / 15 and 40 P | Vo SP 75% Focus +2, Da 25% Focus +1 |
| 82 鳴り止まない拍手 | After W10 | 38 | 15 / 0 / 0, 20 P and Vi growth +1.4 points | Vi SP 60% Focus +2, Vo 25% reduced cost for one turn |
| 46 魅惑のパフォーマンス+ | After W10 | 43 | Da and Vi growth +1.4 points each | Da 40% reduced cost for one turn, Vi SP 50% 好調 for two turns |
| 9 天真爛漫 | After W10 | 45 | 30 P, Da / Vi growth +2.1 / +2.8 points | Vo SP 55% 元気 +4, Vi 40% 元気 +2 |
| 129 ファンサ | Start | 2 | Growth +2.1 / +2.8 / +2.8 points | Vo SP 70% reduced cost for two turns, Vi 50% 好調 for one turn |

**A likely OCR error explains the 15 Dance discrepancy.** The [name-only audit](../tools/exam/archive/agitato/agitato_progression.py) totals 60 / 45 / 50. In #81's two raw reads, the first line below アビリティ changes from 初期术上昇+15 to 初期术カル上昇+15. Both are followed by +15 Visual and the same Da SP ability. The resolver assigned the first reading to Dance at 0.778 confidence and the second to Vocal. Counting one Vocal line and restoring the clipped Vi heal gives five abilities and **60 / 30 / 50**, exactly the observed increase from 80 / 152 / 271 to 140 / 182 / 321. #54 also explains 27.5 → 28.9% Dance. This is a reconstruction. The raw and resolved inventories remain unchanged.

**Level and access.** PLv is the ordinary offer gate for the base card. The simulation uses the account's reported 60. All 58 eligible cards clear it, up to #96 エキサイト+ at 56. Equipping a memory fixes its transfer timing, while an unlocked offer still needs the right pool and draw. #132 静かな意志+ and #96 arrive after W10. #89 and #125 give base ひと呼吸 at start. There is no eligible 仕切り直し (both carriers are ロジック), スポットライト (49), 覚醒 (53) or 最高傑作 (Legend choice). 天賦の才 (70) and 精神統一 (74) lack carriers and exceed the level. The [January video](hajime-video-ledger.md) shows different preview and winning builds. Its growth icons do not establish transferable cards for this account.

## Why start both cards?

シュプレヒコール+ spends two Focus for three 好調 turns, an attack and another play. 存在感+ spends one 好調 turn to return five Focus and another play. With enough starting Focus, the pair nets three Focus and two 好調 turns while preserving play count. This helps reach the eight turns needed for 無自覚チャーム+ and pay for 最高傑作 or 国民的アイドル+. Drawing both and meeting those conditions are separate hurdles. In the [actual final](produce-deck-review.md) each was played twice.

| W10 with the other recorded cards held fixed | Mean score | Paired change from recorded deck, 95% interval | At least the live 74,393 |
|---|---:|---:|---:|
| Only #174 at start | 57,086 | — | 67/384 |
| Neither | 46,163 | −10,923 (−12,990 to −8,856) | 11/384 |
| Only #172 | 59,271 | +2,185 (+126 to +4,245) | 70/384 |
| Both | 66,644 | +9,558 (+7,078 to +12,037) | 130/384 |
| Both and one fewer Challenge trigger | 63,669 | +6,583 (+4,200 to +8,966) | 111/384 |
| Both with 楽観的 omitted | 74,386 | +17,300 (+14,942 to +19,659) | 184/384 |

The last row needs a separate omission or paid cut. It holds the remaining effects constant. Adding #174 to #172 alone gained 7,372 (+4,900 to +9,844). Against the observed W10 leader's 23,768, first places moved from 379 to 381. The passing score contribution gained 21.6 (+10.7 to +32.4). This isolates the grade curve and excludes rank rewards.

**W1 cards first matter in W4.** With the W2 魅惑のパフォーマンス pick, adding #172 changed capped W4 score by −1.1 (−4.9 to +2.7), with 337 → 332 Perfects. Without that pick and with no replacement, #172 gained 16.6 (+8.8 to +24.4) and 115 → 150 Perfects. The baseline mean of 241 exceeds the reconstructed live 179. The lesson is a sensitivity test. The player's actual skips and HP remain uncertain.

**What #172 costs.** Swapping #54 for #172 trades 1.4 Dance growth points and two conditional lesson abilities for +5 / +15 / −5 at setup. The sole recorded Da lesson was normal. On the [same five lesson scores](agitato-week-ledger.md), lost growth costs seven Da, leaving **+8 stats** at final entry. Including these deterministic changes gave +9,497 at W10 (+7,041 to +11,954) and −1,059 in the final (−2,545 to +428) at 1,366 / 936 / 2,417. The final card list is identical. With fixed stats the timing change therefore has zero direct final effect. Different pickup triggers, offers, spending and HP can change that result.

## What deserves the fourth slot?

The 25 known cards at **4,711 stats** averaged **130,183** on fresh deals. Each single-slot comparison below pays for the displaced card. #56 opens in hand, protects against a debuff and upgrades the next hand. Its value depends on what it replaces.

| Final card change | Mean change, paired 95% interval |
|---|---:|
| #174 → #56 | −7,975 (−15,190 to −760) |
| #54 or #172 → #56 | −14,674 (−21,906 to −7,442) |
| #4 → #56 | −18,079 (−25,349 to −10,808) |
| #81 → #56 | −3,165 (−10,530 to +4,200) |
| #81 → #9 | −7,024 (−14,612 to +565) |
| #81 → #129 | −7,862 (−15,633 to −90) |
| Saved four, with early 拍手 upgraded as recorded | −18,189 (−25,159 to −11,220) |
| Saved four, only late base 拍手 | −16,373 (−23,762 to −8,985) |

**Keep #4.** It repeats the next card and grants an extra play. #81 pays on subsequent active plays and draws next turn, but uses two Focus. Omitting #81 alone cost 2,897 (−10,022 to +4,228 for omission). #56 can bring 40 more P in that slot. The saved four lose both #4 and #81. #82 overlaps the unique 鳴り止まない拍手 picked in W2, so that deck has only 24 known cards. Even without an early copy, putting #82 in #81's place lost 13,251 (−20,736 to −5,765). An alternative early pick could change this. These are card comparisons with the recorded supports held fixed.

**#46 is insurance against a specific miss.** It arrives too late for the W4 and W10 benefits. If W2 yielded no replacement and no later copy, moving #81 to #46 gained **30,280** in the final (+22,661 to +37,899). If W2 instead supplied the actual alternative 魅惑の視線, which also gives four 絶好調 turns, the same swap changed the final by **−4,868** (−12,022 to +2,286). If the recorded upgraded copy is already held, the duplicate adds nothing and costs #81. No free extra card, upgrade or second use of a unique card is assumed. We do not know whether a reserved memory changes earlier offers.

**Growth alone can mislead.** With #174 / #172 / #4 fixed, the estimated pre-final totals are 4,719 with #81 or #56, 4,712 with #46, 4,733 with #9 and 4,747 with #129. The latter adds a repeatable low-value attack. Adding #129 to the original W10 deck lost 6,110 (−8,257 to −3,962). These estimates omit random lesson effects and the value of P spent. The [Dance shortfall](agitato-criteria.md) was 432. No tested memory change closes it.

## Scope and next test

The [audit](../tools/exam/archive/agitato/agitato_memory_review.py) screened distinct eligible card changes on 64 deals and used 384 new paired seeds for the comparisons above. It used the distilled policy, fixed observed exam order, W10 at 588 / 458 / 895 with 7 Focus and 12% boost, and final with 13 Focus and 15% boost. W4 uses the 13 scanned cards, Vi SP, 30 HP, no drinks and a 250 cap. The final omits one unknown slot. Shared seeds pair deals, while changed decks still alter draws. Intervals are mean paired differences ±1.96 standard errors, without adjustment for multiple comparisons. They cover deal variation only. The baseline beat 387,596 zero times. These comparisons cannot establish SSS odds.

**Discriminating experiment.** On fresh matched whole runs, keep #174 and #4, cross #54 versus #172 with #81 versus #46, then repeat under the proposed combined strategy and the existing policy. Hold the verified six supports, level and Challenge items fixed. Recalculate starting bonuses once per arm. Record early availability and actual choice of both 魅惑 cards, W4 Perfect, W10 rank and HP, wasted unique grants, 21 R+ activation, final score and total evaluation including failures. Pair on world and opponent draws and vary legal final orders. Compare the memory effects within each policy and their difference across policies. An early offer observed before decisions can define a subgroup. Grouping solely by eventual pickup would confound the choice with the policy. If the combined policy reliably finds a substitute, #46 may sacrifice #81 for little protection.

## Five memory and early-offer combinations under search

**Keep #81 on the evidence available.** Moving シュプレヒコール+ from #54 to #172 raised the midterm score without improving the SS+ count on the recorded route. Substituting #46 for #81 sacrificed a late scoring card. Even when #46 supplied a missing 魅惑のパフォーマンス+, we saw fewer SS+ finishes if W2 had already supplied 魅惑の視線. The two cards share an important effect. No memory default changed.

After an eight-seed timing pilot, the [offline paired study](../tools/exam/archive/agitato/agitato_memory_pair.py) evaluated 96 new seeds per combination. All held #174 and #4 fixed. The first three rows used the recorded W2 pick, upgraded before W10. The final two used the actual offered alternative at its base level.

| Memory pair | W2 card | SS+ or higher | SSS or higher | Final failed | Mean evaluation | Mean W10 | Mean final |
|---|---|---:|---:|---:|---:|---:|---:|
| #54 and #81 | 魅惑のパフォーマンス | 36 | 6 | 10 | 17,226 | 74,058 | 250,073 |
| #172 and #81 | 魅惑のパフォーマンス | 36 | 8 | 13 | 17,246 | 80,983 | 251,042 |
| #172 and #46 | 魅惑のパフォーマンス | 26 | 1 | 14 | 16,754 | 79,708 | 227,346 |
| #172 and #81 | 魅惑の視線 | 30 | 5 | 13 | 16,903 | 78,616 | 230,756 |
| #172 and #46 | 魅惑の視線 | 15 | 4 | 13 | 16,690 | 78,572 | 222,176 |

- **#172 for #54, holding #81.** The W10 mean rose by 6,925 (approximate paired 95% interval +1,823 to +12,027). All five combinations took first at W10 on every seed. The final evaluation difference was +20 (−249 to +290). SS+ changed by zero percentage points (−8 to +8). W4 Perfects went from 85 to 89.
- **#46 for #81, holding #172.** When the early card was already held, the unique grant was redundant. Losing #81 lowered mean evaluation by 493 (−915 to −70), with SS+ down 10 percentage points (−22 to +1). With 魅惑の視線 at W2, the SS+ drop was 16 points (−27 to −4) and mean evaluation fell by 212 (−633 to +208). These intervals reflect deal variation only, with no correction for repeated comparisons.

### What the control isolates

The same seed fixes the initial draw priority of each named copy and the independent random streams for decisions and in-battle effects. Changed decks and actions can change later draws. Rust race search used q_v2, 16 rollouts per W4 decision and 128 per exam decision. W4 uses Vi SP, 30 HP, no drinks, 250 cap and one matched random draw per opening for #81's 35% two-turn cost reduction or #46's 50% two-turn 好調. W4 is a separate early test. It does not propagate its outcome into W10.

W10 and W18 use 45 HP, the recorded drinks, the actual turn schedules, corrected phase-specific master events and the recorded opening status bonuses. W10 uses the same estimated ×1.83 rival factor for its planning pass line across all arms. This is a sensitivity assumption because the exact trigger history is missing. The outcome comparison uses the same recorded opponents. The grade includes the verified +37 after W18 and the placement bonuses. The held-out control retains one 一発勝負 in the 18-card W10 deck. The final reconstruction omits one unknown slot.

The inventory check applies starting abilities even for memories whose cards arrive after W10. It uses the probable #81 OCR correction described above. The recorded route projects W10 stats of 588 / 458 / 895 and final stats of 1,361 / 928 / 2,422. With #172 those become 593 / 471 / 890 and 1,366 / 936 / 2,417. With both #172 and #46 the projections become 578 / 473 / 877 and 1,351 / 943 / 2,418. The final remains at 25 known cards except when the duplicate #46 grant leaves 24. A second copy of a unique card is never created.

This tests three battle snapshots, not a new 18-week route. It holds W7–16 lesson outcomes, other acquisitions, Challenge counts and later spending fixed, with growth differences applied once. Conditional abilities in those skipped lessons, temporary support upgrades, changes in offers caused by reserving a card, saved P from a different upgrade and the effects of a failed W10 remain untested. The most useful follow-up is to price an early card against the *incremental* benefit of a later grant under the actual legal alternatives. Include the displaced memory, duplicate restrictions and when the effect becomes available. The measurements do not justify a fixed preference for any named card.
