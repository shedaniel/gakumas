# How far each idol gets on アイドルへの道 (estimate, 2026-12-09)

This study estimates, for each idol the user has on アイドルへの道, the highest stage our exam solver passes.
It uses the user's own memories, and stage 24 is the cap. A pass is rank 3 or better. Stage 24 is a max-score
stage, so for it we report the expected score. Two commands reproduce it from the data dir. They are in
docs/setup.md, rows "アイドルへの道 deck scout" and "アイドルへの道 reach estimate".

## Results

All runs use the default solver (race) at 0.5 s a decision, with 8 seeds a stage. Each stage passes when the
score reaches the bar, which is master rival place 3's scoreMax. "Cleared now" is the highest stage the game lists.
The run files are data/road/estimate/2026-12-09-all.json and 2026-12-09-kanae.json in the data dir.

| Idol | Cleared now | First stage with 0/8 passes | p ≥ 0.5 on every stage up to | Stage 24 mean (bar 40,278) | Caveats |
|---|---|---|---|---|---|
| 藤田ことね | 25 | none ≤ 24 | 24 (only 24 played) | 161,880 | — |
| 氷渡香名江 | 24 | none ≤ 24 (21: p 0.12) | 20 | 191,509 | stage text partial on 16, 17, 23 |
| 葛城リーリヤ | 18 | none ≤ 24 | 24 (21: p 0.88) | 132,288 | deck read 17 of 21 |
| 姫崎莉波 | 3 | 16 | 15 | 47,458 (p 0.88) | 19 hit by the スランプ gap; own item これでばっちり partial |
| 有村麻央 | 7 | 16 | 15 | not reached | 17 p 0.25, 20 p 0.5 |
| 月村手毬 | 9 | 16 | 12 | not reached | 13 p 0.38, 15 p 0.38; 19 hit by the スランプ gap |
| 倉本千奈 | 9 | 16 | 12 | not reached | 13–15 p 0.12–0.38 |
| 花海佑芽 | 12 | 15 | none (11 p 0.25, 13 p 0.75) | not reached | sim is below the real clear of 12 |
| 秦谷美鈴 | 10 | 14 | 13 | not reached | — |
| 花海咲季 | 10 | 11 | 9 (10 p 0.38) | not reached | deck read 14 of 16 |
| 篠澤広 | 4 | 7 | 3 | not reached | 4 p 0.25, 5 p 0.5 |
| 十王星南 | 10 | 10 | none (9 p 0.38) | not reached | sim far below the real clear of 10: unreliable |
| 雨夜燕, 紫雲清夏 | locked | — | — | — | True End not reached |

**How to read it.** Retrying is free, so a stage with p 0.25 usually falls in a few tries. The first stage with
0 of 8 passes is therefore the practical wall. The highest stage the agent should reach is the one before it.

- 藤田ことね, 氷渡香名江 and 葛城リーリヤ reach stage 24.
- For ことね and 香名江 that is already true in the game.
- リーリヤ (cleared 18) should clear 19–24 with few retries. Her stage 21 p is 0.88, at a mean of 378k against a 352k bar.
- 香名江's stage 21 is her hardest at p 0.12. In the game it took two tries and passed 3rd.
- 姫崎莉波, 有村麻央, 月村手毬 and 倉本千奈 should reach 15.
- 姫崎莉波 needs no retries up to 15. 千奈 and 手毬 need some from 13.
- Stage 16 stops all four. It has 10 turns on layout B (18 on layout A) and a stage item our parser reads only in part.
- 秦谷美鈴 should reach 13. 花海佑芽 should reach 14, with retries on 11–14.
- 花海咲季 stops at 10 and 篠澤広 at 6, and both need retries before that.
- 十王星南's estimate is wrong. The sim fails stage 10 (mean 8k against a 40k bar), and she has cleared it in the game.

Stage 24 is easy once reached. Its bar is 40,278, far below stages 21–23 (352k, 141k, 113k). The stage 24 means
are the expected scores. 香名江's real stage 24 score, 167,708, falls inside the sim's spread (p10 107k, mean 192k).

Stage 21's bar is 351,905 for every idol and family, the highest bar on the tower. It is the main wall for anyone who gets that far.

## Calibration: 氷渡香名江

The real column below lists road-clear's results, from the gk-actions journal (think 2 s). The sim plays 香名江's
stage 25 deck on every stage. On stages 14–18 she really had weaker memories than that.

| Stage | Real final(s) | Real rank | Sim mean | Sim P(pass) | Bar |
|---|---|---|---|---|---|
| 14 | 105,435 | 1 | 112,214 | 1.00 | 15,724 |
| 15 | 504,369 | 1 | 416,974 | 1.00 | 88,384 |
| 16 | 158,122 | 1 | 95,919 | 1.00 | 72,535 |
| 17 | 320,191 | 1 | 181,348 | 1.00 | 61,000 |
| 18 | 56,099 / 209,294 / 252,903 | 3 / 1 / 1 | 366,147 | 1.00 | 47,342 |
| 19 | 388,462 | 1 | 479,213 | 1.00 | 83,261 |
| 20 | fail, 346,752, 238,538, 250,961, 234,655 | –, 2, 3, 3, 3 | 359,763 | 1.00 | 72,254 |
| 21 | fail, 389,672 | –, 3 | 298,894 | 0.12 | 351,905 |
| 22 | 267,279 | 2 | 180,532 | 0.75 | 141,362 |
| 23 | 166,553 | 2 | 215,231 | 0.88 | 113,290 |
| 24 | 167,708 | 2 | 191,509 | 1.00 | 40,278 |

The sim mean is between 0.6 and 1.4 times the real final. Real retries spread just as widely, for example 56k to 253k on stage 18.
Pass and fail agree. Every stage the sim passes at p ≥ 0.75 was passed in the game. Stage 21, the one the sim finds
hard, took two real tries and passed 3rd, only 38k over the bar.

A second check is each idol's already-cleared stages. The sim passes them for 莉波, 麻央, 手毬, 千奈 and 美鈴. It
gives 咲季's stage 10 p 0.38, 佑芽's 11–12 p 0.25 and 0.12, 広's 4 p 0.25, and 星南's 10 p 0. So for those four
the sim is pessimistic, and 星南's figure is not usable.

A first calibration run took 香名江's stage ≤ 20 schedules from her stage 25 scout (lesson_buff-0001). That gave
stage 16 ten turns and stage 20 twenty, where the game has 18 and 11. Her saved stages say lesson_buff-0002. The
tool now takes the variant from the idol's saved stages first.

## Method

**Scout.** The road-scout action opens each unlocked idol's current stage, which is the cleared stage + 1
(docs/architecture.md, アイドルへの道 battles). It forms memories as road-clear would when the slots are empty. Then it
starts the battle and reads it without playing. The read covers the deck with in-battle texts, the P items, the
schedule and 体力. Then it retires. Retiring is free, and one idol takes about 2 minutes.

**Configs.** The estimate tool (tools/exam/road_estimate.py) builds one stage config per stage. It follows the
gakumas-bench conversion (docs/architecture.md, gakumas-bench). This is the offline-study use of master data. The
road agent never reads master data.

- The deck, customised cards, multipliers and 体力 are the scouted ones on every stage. The multipliers depend on
  the idol card and memories, not the stage. 香名江's saved stages 18–20 all read 1273 / 698 / 3483%.
- The idol's own P items are the scouted items whose name the rule DB knows, with the DB's text. The tower's
  初星… items are left out. Each stage then adds its own master P items and events, compiled by our parser.
- The family is the one the scouted stage matched. The main memory's おすすめ効果 picks it. On stages ≤ 20 the variant is
  the one the idol's saved stages matched, else the scouted one. Past stage 20 only variant 0001 exists.
- Turn counts depend on the schedule layout and the stage, not on the idol. Stages ≤ 20 have two layouts, and
  21–27 have one. The counts come from gakumas-bench battle config ids and our saved stages. A stage with no source
  takes the other layout's count and is flagged.
- Turn types follow gakumas-bench's best-known runs. Each problem's type multiset is the same on all 32 seeds. The
  last three turns are lowest, middle and highest multiplier. The first T − 3 turns are the rest, shuffled. The
  multiset follows the idol's 審査基準 pattern, recognised from the scouted turns. Each seed draws its own order.
- The bar is master rival place 3's scoreMax. The rivals are the other five, so beating place 3 means rank 3 or better.

**Play.** Each game uses the play function of the solver bench (tools/exam/bench.py). The solver sees a reshuffled
copy of the draw pile. Stages run upward from the cleared stage − 1. An idol stops after 3 stages in a row with no
pass and a mean under 60% of the bar. Its later stages count as failed.

**Budget.** The road agent thinks 2 s a play. At 0.5 s the whole run took 30 minutes on 4 processes. At 2 s it
would take about 2 hours. The gakumas-bench study found 4 s no better than 1 s. The calibration above shows 0.5 s
tracking the 2 s live results within their spread. The run shared the box with another session's bench, with a
load of 17–28 on 12 cores. So a 0.5 s decision got less than a full core, and the estimate leans pessimistic.

## Caveats

- **The スランプ gap on stage 19, layout B.** The turn 1 event 「以降、直接効果で…が増加後、スランプ」 fires in our
  engine on every gain, not only direct ones (docs/architecture.md, gakumas-bench, item 3). The sim then sits in
  スランプ. Means of 0.9k–7.5k on 手毬, 莉波 and 千奈's stage 19 come from this, not from the game.
- **Partial stage text.** Stages 16, 17 and 23 have master text our parser reads only in part. Stage 23's debuff
  item drops out, which flatters us. Some idols' own items are partial too, for example 姫崎莉波's これでばっちり.
- **Deck reads.** 花海咲季 reads 14 of 16 cards and 葛城リーリヤ 17 of 21, on two scouts each. The missing names
  never match the card DB, so the sim plays without those cards.
- **Pile copies.** Before the parse_piles fix in this change, an empty 除外 pile took a copy of 山札's last cards.
  That hit 篠澤広, 倉本千奈, 十王星南, 秦谷美鈴 and 氷渡香名江. The tool trims those copies from older scouts.
- **One deck for all stages.** The memories are the ones on the scouted stage. A real run would re-form them
  for each stage and after misses.
- **Guessed turn counts.** A few low layout-B stages are guessed, and the table's run file flags them.
- **Per attempt.** P(pass) is for one attempt and does not count retries.
- **The bar is the worst case.** A real rival lands between its scoreMin and scoreMax, so a real pass is a little easier.
