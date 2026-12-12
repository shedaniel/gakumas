# Agitato Legend run review · 12 December 2026

[Produce agent](produce-agent.md) · [Deck and draw analysis](produce-deck-review.md) · [Where the time went](produce-timing-review.md)

**葛城リーリヤ【Agitato】 finished at 15,893 (S+), just 107 short of SS.** She won the midterm by 50,625 and passed the final in third by 32,110 over fourth. The first change to test is getting the lesson goals right. The last lesson offered an 800 Perfect, but the solver planned around 630. For SSS, the larger opportunity is getting enough scoring cards into the last few hands to challenge for first.

## How close were SS and SSS?

The local game data (`produce_hajime_legend.json`, `produce-006`, revision `1d29cc81`) puts SS at **16,000**, SS+ at **18,000** and SSS at **20,000**. The [Legend calculator](../crates/gk-produce/src/rating.rs) adds four terms.

| Component | Evidence | Evaluation |
|---|---|---:|
| Midterm | 74,393, first | 2,544 |
| Final | 175,135 | 2,627 |
| Final placement | Third | 500 |
| Stats | Remainder implied by the result | 10,222 |
| **Total** | **Game result** | **15,893** |

Stats contribute `floor(2.1 × sum)` after bonuses, with each stat capped at 3,000. The result implies 4,868 total. The last schedule read **1,361 Vo / 928 Da / 2,422 Vi** (4,711), already after midterm. Third adds 40 each, leaving **37 stats unexplained**. The final breakdown was not captured. Check it on the next run.

Holding everything else equal, **51 more uncapped stats or 7,132 more final points** (182,267 total) would cover the observed gap. The final contributes 1.5% of score up to 300,000, then 1% of the next 200,000, rounded down. Above 60,000 at midterm, another 1,000 buys just one evaluation point up to 200,000. Even reaching the midterm ceiling would add only 126.

These more conservative examples start with the schedule stats, omit the unexplained 37, keep this midterm, assume no cap loss and use the stated final placement. They are targets, not forecasts.

| Goal | Pre-final stat sum | Final score | Place | Projected evaluation |
|---|---:|---:|---:|---:|
| SS via lessons | 4,800 | 175,135 | 3rd | 16,003 |
| SS via final | 4,711 | 190,000 | 3rd | 16,039 |
| SS+ | 4,711 | 300,000 | 2nd | 18,341 |
| SSS via final | 4,711 | 390,000 | 1st | 20,545 |
| SSS via combined gains | 5,200 | 375,000 | 2nd | 20,118 |

The actual top two scored **387,596 and 256,693**. An extra 81,558 would have beaten second, but that alone falls short of SS+. First over second adds 800 placement points and 80 more of each stat, worth up to **1,304** combined. Rerun the comparison with the next opponents.

## What happened

**Setup.** Slot 20 showed 小悪魔になっちゃえ♪, まるで王子様みたいな, 新たな挑戦の成功ですわ！ and おい、来てやったぞ！ at Lv40, plus ほら、一緒に持と♪ at Lv50. The Challenge items メイクアップミラー, はつぼし手鏡（紫） and 初星名刺ケース（橙） raised the lesson cap by 90 in total. The sixth support was もうすぐ本番ですね (s_card-3-0099). The rental's level and limit breaks are unknown. The W1 memory popup confirmed 存在感+ but the full memory set is uncertain. The fast search report was written after the run began.

**Why the rental matters.** The 081731 setup attempts with せら ended in duplicate-swap cancellations. Segment 082053 then confirmed the rental with 素敵なお仕事 at 17:20:56. This item has exactly one matching support in the master catalog. It also appears in the 084016 and 092213 inventories. The label PLV 90 refers to a producer. The later run that received 仲良しアルバム used different equipment.

The opening audit in segment 082537 shows 140 / 182 / 321 before 初星ホエイプロテイン, then **140 / 186 / 323** on two later reads, 45/45 HP and 110 P. This resolves the stray Da reading of 3,186. The earlier simulation used the five confirmed owned supports and their Da estimate. Keep its results as a historical control.

| Week | Decisions and evidence |
|---|---|
| 1–3 | Two classes and 活動支給, taking P points from 110 to 290. One Da reading of 3,186 exceeded the cap. |
| 4 | Vi lesson, clear. Skipped turns 4 and 8, the only two lesson skips. The tracked score fell from 108 to 9, so the resulting 35 is unreliable. Vi rose from 396 to 612 by W5. |
| 5–6 | Spent 250 of 370 P deleting 楽観的, buying 一発勝負 and upgrading 思考の基本. After class, changed a 思考の基本. Both actions were confirmed, though the copy may differ. |
| 7–9 | Tried Vi then Da. Perfect on turn 2. At 相談, 200 → 25 P for 魅惑のパフォーマンス upgrade and 静かな意志. Exited 特別指導 with little cash. |
| 10 | Three drinks in the first two turns. First, 74,393 vs 23,768. The handoff mislabeled the ten-turn midterm as a final. |
| 11 | Picked 最高傑作, modeled mean gain +2,186 vs +1,665 for 舞台の支配者. The alternative beat baseline more often (75% vs 56%). The outing restored HP from 30 to 45 after an unaffordable 80 P choice stalled at 25 P. |
| 12–13 | Vo Perfect on turn 5 with 最高傑作. 活動支給 took 105 → 285 P. Acquired 覚醒+, later played on final turn 10. |
| 14–15 | Vi clear, then class. Used 厳選初星マキアート on turn 1 and 初星ブーストエナジー on turn 5. The tracked score collapsed to 1. |
| 16 | Vi clear, tracked 645. Vi rose from 1,718 to 2,422 by W17 including other gains. A reroll attempt opened a screen classified as a setup memory picker, which the agent cancelled. It accepted バズワード from the same offers. |
| 17 | Recommended 相談 with 445 P, entered 特別指導 and exited with an empty option list. No confirmed spend before the final. |
| 18 | Used 初星スペシャル青汁, アイスコーヒー and スタミナ爆発ドリンク by turn 5. The last hand was スポットライト, 楽観的 and 眠気. Played スポットライト to finish at 175,135. Fourth scored 143,025. |

## What to test next, in order

1. **Recover the real week and lesson targets on resume.** W12 and W14 reached the solver as clear 45 and 12 with no Perfect goal. W16 used normal 395/630 just after confirming SP 710 → 800. The SP clear was 455. If 645 was accurate, [the simulator's overflow split](../crates/gk-produce/src/sim.rs) gives 63 extra per stat above clear vs 115 at Perfect. That leaves **52 per stat** before growth, enough for SS if recovered. An 800 finish was never demonstrated.
2. **Verify purchases and rerolls before optimizing the deck.** At W16 the model valued reroll at −203 versus −18,905 for the best offer. Those are noisy simulation deltas. The actionable failure was accepting the original offer after cancellation. Check the offer set and reroll count. At W17 record eligible cards, prices and rejection reasons before exiting. Replay spending versus holding 445 P. Compare removing a repeatable weak card with upgrading a finisher on identical draws.
3. **Price skips and drinks against the rest of the run.** W7 spent 3 HP for immediate Perfect from 90 to 207. Skip projected a mean 247 over future draws, which cannot establish a safe Perfect. Compare probability of Perfect and ending HP including early-finish recovery. Spend a lesson drink when its expected benefit exceeds its exam value after accounting for replacement before the exam. The inventory refilled to three by the final. The two W14 uses could still have changed drink quality. Later policy changes need fresh evidence.
4. **Test Da against Vi on matched seeds.** Da was 432 below its final criterion of 1,360, while Vo and Vi exceeded theirs by 299 and 595. Compare total stats, SP rates, exam scores and SS/SSS frequency before sacrificing the stronger Vi growth.

## Evidence and interruptions

One start at 17:26:35 JST, four resumes and 523 controller steps. Stops occurred at W4 classification, midterm schedule opening, W11 outing and W12 download. The result appeared at 18:52:50. The controller stopped on repeated photo advances at 18:53:18. A saved frame at 18:54:13 showed ひと呼吸+ on the memory selection screen. Final acceptance is unverified.

The local evidence is the 12 December `data/produce/runs/` archives starting 082537, 084016, 085909, 091931 and 092213 UTC, the `gk-actions` journal, and `data/road/traces/` Produce files ending 1797064890, 1797066028 and 1797067443. Match by time, turn resets and schedule. A single lesson file includes the final, and some resumes restarted at week 1 with 100/100/100 stats.

## Checking the recording against the simulator

The [offline audit](../tools/exam/produce_fidelity.py) passes the last schedule and both rankings into the Rust grader. Third place adds 40 to each stat. The estimated total is **15,816**, 77 below the observed 15,893. The missing post-final stat breakdown prevents an exact check. No adjustment was fitted.

The week 17 picker previously projected Dance from 928 to 1,360. That pushed the Vo / Da / Vi multipliers to 12.98 / 14.48 / 23.01. Using the actual schedule gives **11.30 / 9.24 / 19.85**, matching the archived final. The picker now uses current stats, estimated exam recovery, and exam weights while the schedule is unknown. Week-by-week growth remains part of the full simulator.

The post-midterm reward popup confirmed ガラスはつみ（橙）. With at least 21 R-or-better cards it gives five Focus and excludes cards whose names contain 基本. The stage saved 17 cards and the isolated Rust item test gave zero Focus. Adding names inferred from later hands gives 25 cards, including 24 R or better, and five Focus. Neither list contained a 基本 card. That leaves the number actually excluded unknown. The N card 眠気 still appeared in the final.

The midterm mirror finished at 71,198 versus the ranking’s 74,393. The final matched 175,135 after nine differences between successive predicted and refreshed scores. The largest was 1,430 to 14,301 on turn 4. The resumed rival model capped first at 306,254 and the actual winner scored 387,596. These gaps keep the strict check open.

The original final schedule had 3 Vo, 4 Da and 5 Vi turns. The saved copy ended up with 3, 3 and 6. Both turn 11 actions showed 924%, unique to Da. The second action's colour read said Vi and overwrote the schedule. Live play and trace replay now retain the scheduled type when its unique multiplier agrees with the HUD. The [audit](../tools/exam/produce_fidelity.py) reports the discrepancy without changing the recording.
