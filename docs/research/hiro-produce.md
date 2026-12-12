# Research: hiro-gakumas-hero, produce layer (初 LEGEND)

Read on 2026-12-12. hiro links point at commit [`b9cadb10`](https://github.com/matto49/hiro-gakumas-hero/tree/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3) (2026-12-10). The repo was shallow-cloned read-only into `/media/t3-worktrees/gakumas/_ext/hiro`. Nothing from it was run, installed or built. hiro is AGPL-3.0, so this note records facts and ideas only and copies no code. Our side is `main` at `738ad04`. The earlier note on its exam engine is [hiro-gakumas-hero.md](hiro-gakumas-hero.md).

## TL;DR

- **hiro's 初 produce layer is weaker than ours.** Week actions, card picks, deletes and 特別指導 come from community rule tables (game8, wikiwiki, いおん videos). It has no 初 produce emulator. Its 初 `Sim` only keeps the books and plays no cards. It has no LEGEND-specific logic and no LEGEND 評価値 formula, and it publishes no LEGEND results. Its strong parts are the exam engine, the master-data facts and the formation pipeline.
- **The most valuable facts are in its exam glue, not in its produce brain.**
  1. **The rival boost from Challenge P-items stacks per trigger.** It is Σ value × fire count, applied in float32 to the rival range. Our emulator uses a flat ×1.31. With three SSR Challenge items the real boost can reach **+125 %** (×2.25). hiro's captures include exactly 1250‰.
  2. **Exam turn types follow the 審査基準 weights** (`ProduceExamBattleConfig` vocal/dance/visual), not our stats or multipliers. A fixed formula sets the count of each type. The first `turns − 3` turns come in random order. The last three run from the lowest weight to the highest. Our `default_turns` orders the types by our stat-dependent multipliers with a 42/33/25 split.
  3. **Support cards upgrade drawn cards in lessons and exams.** Each support has a ‰ chance, limited to its lesson type. Our engine does not model this.
- The formation builder ranks support cards and memories by **top-100 in-game leaderboard usage**. hiro serves that data from its own gakumas.wiki API. It adds an **SP-card count as a hard constraint** (2 main, 1 sub). It never simulates.
- The card policy for 好調/集中 decks has four parts:
  - prefer 「レッスン中1回」 (exhaust) cards
  - keep about three reusable loop parts (存在感, シュプレヒコール, 脚光)
  - skip cards built on the other センス buff
  - delete トラブル first, then reusable cards without 再動, then conflict cards, then 基本 cards.

  存在感's 好調消費−1 customisation is a "must".

## 1. Week decisions (初, all difficulties incl. LEGEND)

The code is [`brain/hajime_nia.py` `_hajime`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L182-L252). The rules, with their source quotes, are in [`defaults/hajime_nia_rules.json`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/defaults/hajime_nia_rules.json). The playbook is [`docs/hajime-playbook.md`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-playbook.md#L26-L47). LEGEND has no branch of its own. It runs the same rules as REGULAR and PRO, because the MASTER-only rules check `difficulty == "master"`.

The rules apply in this order, and the first match wins:

1. **追い込み** (not in LEGEND). Take the attribute with the highest 審査基準 weight ([L185-L190](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L185-L190)). The weights come from `ProduceExamBattleConfig`, normalised to sum 1 ([`exam_criteria`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L62-L79)).
2. **Tired.** This means 15 or more stamina lost, or stamina at half max or lower ([L191-L202](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L191-L202)). A lesson or 授業 week then gives way to おでかけ if P ≥ 100 or rest is blocked. Otherwise it gives way to 休む.
3. **Lesson week.** If stamina is under 8 (`LOW_STAMINA`), rest. Otherwise take a lesson ([`_lesson`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L134-L144), [`_uncapped`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L98-L106)):
   - **SP before normal**, then the main attribute
   - skip any attribute already at the cap (3000 for LEGEND).

   The main attribute comes from the formation plan. Without a plan it is the current highest stat. For 篠澤広 in 初 the user set **Vo**, because 89 % of the top-100 LEGEND leaderboard has Vo highest ([playbook L88](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-playbook.md#L88)).
4. **授業.** Pick the option for the main attribute. Never take 「トラブル追加」 (it adds 眠気) unless nothing else is affordable ([`choose_study`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L393-L409)).
5. **No lesson or 授業.** The order is 活動支給, 差し入れ, 相談, おでかけ, 休む, then 相談 again as a last resort ([L230-L252](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L230-L252)). The first 相談 needs P at or above the cheapest delete price (default 100). おでかけ is skipped when less than 5 stamina is lost ("near full").
6. **おでかけ tier.** When tired, take the most expensive affordable tier. Otherwise take the cheapest ([`choose_outing`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L358-L383)). The community values are 100P for 40 %, 50P for 20 % and 0P for 30 %.
7. **休む.** Never at full stamina. MASTER also bars rest before week 6 and avoids おでかけ ([`_rest_ok`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/hajime_nia.py#L147-L158)). Rest restores floor(max × 700‰). Before an exam it is also 700‰ in 初, and 500‰ in N.I.A ([mechanics §2](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L31-L43)).
8. **特別指導.** There is no 初 rule. LEGEND weeks 9 and 17 offer nothing else, so it is taken by default.
9. **User templates.** A JSON schedule template can override any week ([docs/schedule-templates.md](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/schedule-templates.md)). It is keyed by mode, plan, character or idol card, with conditions such as `stamina_lt` and `p_gte`. The built-in template has no 初 entries.

**Stamina policy.** Keep taking a lesson or 授業 every week. Restore stamina first with things that cost no week ([playbook L41](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-playbook.md#L41)):

- PERFECT (+2 stamina per remaining turn)
- support and memory heals
- 元気 and heal cards.

There is no HP pricing and no lookahead. **No fixed route tables** exist for 初 LEGEND or per idol. Only 初 MASTER (three patterns) and one REGULAR run are tabulated, in [`data/schedules/hajime_nia.json`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/data/schedules/hajime_nia.json).

**Per-run schedule read.** The server sends the whole schedule when a produce starts. The message is `UserProduceProgressSchedule`, with step types, `AddStepLevel` and `RefreshStamina` per week ([mechanics §10.2](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L255-L258)). The bot reads it from the in-game list. A tap on 「中間まで N週」 at (112, 92) opens that list. This is behind `HIRO_SCHEDULE_PROBE=1` ([`produce/schedule_probe.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/produce/schedule_probe.py), [`vision/schedule_list.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/vision/schedule_list.py)). The client sets the lesson level to `baseStepLevel + AddStepLevel` from the schedule, not by "the Nth lesson".

## 2. Stat targeting and exam multipliers

hiro does **not** target stats against the final's criteria during a produce. The only links are "追い込み takes the highest-weight attribute" and the per-mode main attribute. It has no stat-balance objective and no model of the marginal value of a stat.

It does know the following facts from master data and the client.

**Turn colours.** These come from [`gakumas_exam/newgame.py` `turn_counts` and `generate_turn_types`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_exam/newgame.py#L47-L69). hiro uses them for 初 and N.I.A exams in [`exam_env`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L103-L115). The code ports the client's `ExamParameterModel.CalcTurnParameterType`, and hiro says it checked the port against native. Let p0 ≥ p1 ≥ p2 be the `ProduceExamBattleConfig` vocal/dance/visual weights (the 審査基準 values), and let n = turns − 3. Then, in float32:

| Type | Turns |
|---|---|
| Top weight | `ceil(n·p0/Σp)` |
| Second | `round(rest·p1/(p1+p2))` |
| Third | the remainder |

Those n turns are shuffled at random. The **last three turns are fixed**, from the lowest weight to the highest. 葛城リーリヤ【Agitato】 uses `vida-03`. Its final criteria are Vo 1062 / Da 1360 / Vi 1827, and its midterm criteria are Vo 323 / Da 414 / Vi 556. That gives these counts, whatever our stats are:

| Exam | Turns | Vi | Da | Vo |
|---|---|---|---|---|
| Midterm | 10 | 5 | 3 | 2 |
| Final | 12 | 5 | 4 | 3 |

**Parameter → multiplier.** The multiplier is the `ProduceExamBattleScoreConfig` curve, interpolated per stat. For tower and H.I.F, hiro also subtracts a shortfall for stats below their criterion (`Σ 0.25 − v/crit·0.15`), adds 1000 and rounds up to 10 ([`bench_bridge/tower.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/bench_bridge/tower.py#L196-L230)). Our exact road version is `gk.exam.stagepct`. **For 初 LEGEND the live HUD matches the raw curve, with no shortfall and no +1000.** The 2026-12-11 run had Vo 938 / Da 532 / Vi 1941 on the `vida-03` final. The HUD read 5.7 / 3.7 / 12.4. The raw curve gives 5.69 / 3.67 / 12.39. With the shortfall it would be about 4.9 / 3.5 / 9.6. So do not port the shortfall to 初. Our `ExamSpec::score_mults` is right.

> **Correction (2026-12-12):** the "HUD read 5.7 / 3.7 / 12.4" above was our emulator's own `last_battle_spec.mults`, not a HUD read. The real HUD reads (battle traces) fit `ceil(1.5 × stage % with the shortfall)` for both midterms and the final; the raw curve misses by 14–37 %. See docs/architecture.md, Exam multiplier formula. Ignore the "do not port" advice here and in the fix table.

**Curve shape (our extract, LEGEND).** Every column rises at the same slope up to its own criterion and then flattens.

| Exam | ‰ per point below the criterion | ‰ per point above |
|---|---|---|
| Final | 6.00 | 4.04 |
| Midterm | 13.33 | 8.98 |

The turn counts are fixed, so the marginal exam value of a stat point is proportional to turns × slope. For Agitato's final:

| Stat | below criterion | above criterion |
|---|---|---|
| Vi (5 turns, crit 1827) | 30 | 20.2 |
| Da (4 turns, crit 1360) | 24 | 16.2 |
| Vo (3 turns, crit 1062) | 18 | 12.1 |

So the exam-optimal fill order is Vi to 1827, Da to 1360, Vi beyond 1827, then Vo to 1062. This follows from master data alone, and hiro does not use it. The last turn is always the top-weight type (Vi). That is the strongest turn for most decks, which tilts things further toward Vi. The 2.1 評価値 per stat point is the same for every stat.

## 3. Exam pass logic and rivals

**Pass.** A pass is the place in `ProduceStepAuditionDifficulty.rankThreshold`, which is 3 in every 初 difficulty ([mechanics §1](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L16-L24)).

**Target.** [`objective`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L456-L472) uses the rivals read on screen when there are any. Without them it takes each rival's master `scoreMax`, scaled. The search [`Objective`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L79-L144) scores stars × 10¹⁰ + score:

- the place counts every rival whose score is at or above ours, so a tie is a loss
- a place worse than `pass_rank` scores 0 stars
- 1st, 2nd and 3rd score 3, 2 and 1 stars.

In 初 it plays for the best place first and then for raw score. The REGULAR midterm also caps the score at `forceEndScore` (900) ([`stage_objective`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L475-L495)).

**Rival boost.** The server computes `UserProduceProgress.AuditionNpcEnhancePermil` ([comment](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L376-L386), [`scale_npc_range`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L396-L404), [`npc_enhance_permil`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L429-L446)).

- `permil = Σ (AuditionNpcEnhance value − AuditionNpcWeaken value) × fire count`, over the P items held. An item that has not fired counts 0.
- The rival range is then scaled in float32:
  - `f = 1 + permil/1000`
  - `newMin = round(f·scoreMin)`
  - `newRange = round(f·(scoreMax − scoreMin))`

  Both rounds are half-to-even, as in C# `Math.Round`. The client then makes the per-turn rival scores (`GetScoreList`) from the new min and range.
- hiro says this matched 7 GKMS packet captures, with permils of 100, 1010, **1250** and −800. That 1250 is exactly the maximum of our three SSR Challenge items, as listed here.
  - メイクアップミラー, 8 % × 5 fires
  - はつぼし手鏡（紫）, 15 % × 3 fires
  - 初星名刺ケース（橙）, 8 % × 5 fires.

  The item texts say 「ライバルのスコアが8%増加（プロデュース中5回）」, so each fire adds its %.
- hiro does not track fire counts. Its live advisor counts each Challenge item **once** and flags the result as a known under-estimate ([`bench_bridge/advisor.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/bench_bridge/advisor.py#L1016-L1043)).
- N.I.A PRO easy mode gives `pitem_00-3-330-0` (N.I.Aキー), worth −800‰ ([mechanics §10.4](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L267-L270)).

**Retries.** Each exam allows at most 3, free or by ticket only (`ProduceSetting.continueCount` = 3).

## 4. Lessons

**LEGEND lessons.** The master ids are `p_step_lesson-produce_006-<family>-<normal|sp>-0N`, with the same values for every family ([mechanics L99](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L99)). Every lesson has 8 turns. The clear and perfect lines below match our master extract (`<data dir>/master/produce_hajime_legend.json`) exactly.

| Tier | Normal clear / perfect | SP clear / perfect |
|---|---|---|
| 1 | 60 / 120 | 85 / 160 |
| 2 | 90 / 160 | 120 / 210 |
| 3 | 155 / 240 | 190 / 310 |
| 4 | 245 / 380 | 280 / 460 |
| 5 | 395 / 630 | 455 / 710 |

The turn count is `limitTurn + exam_extra_turn`. The perfect line is `resultTargetValueLimit + LessonLimitUpScore` ([`_lesson_loadout`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L269-L295)). hiro says this matched 30 recorded lessons turn by turn.

**Stat gain.** The gain is base + floor(base × (growth‰ − 1000)/1000), where base is the lesson score capped at the perfect line ([`grow`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_produce/hajime_nia.py#L265-L267)). It was checked on one live REGULAR SP lesson. A second lesson gained 64 more than the formula. The guess is a support 「SPレッスン終了時」 ability, which hiro does not model ([mechanics §4.2](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L105-L113)).

**Lesson objective.** Reach the clear line first (1 tier), then score up to the perfect cap ([`Objective::stars`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L123-L130)). There is no stamina term. According to the community, PERFECT ends the lesson and gives +2 stamina per remaining turn.

**Support-card upgrades in lessons and exams.** See [`Exam.support_upgrade`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_exam/exam.py#L370-L392), [`upgrade_permil`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_exam/loadout.py#L70-L81) and [`exam_env._support`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/search/exam_env.py#L129-L151).

- When cards enter the hand, every (card, support) pair rolls `integer(0, 1000) < permil`. The rolls go in acquisition order, then support order.
- A support that succeeds is spent for the rest of that turn.
- Only supports whose `produceCardUpgradeLessonParameterType` is 0 or the current turn's type take part.
- The `upgradeProduceCardSearchId` filter selects which cards qualify.
- `permil = floor(SupportCard.produceCardUpgradePermil × (1000 + Σ unlocked SupportCardProduceCardUpgradeProbabilityUp)/1000)`. The base is 37 for SSR and 28 for SR.

The upgrade lasts for that battle only. hiro says the port was checked against the client.

## 5. Card acquisition and deck building

The code is [`_select_card_hajime_nia`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/deciders.py#L1236-L1373), [`flows.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/flows.py), [`cull_tier`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/deciders.py#L4801-L4866) and [`_hajime_nia_consult`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/deciders.py#L2571-L2648).

**Pick tiers.** For idols other than 篠澤広, each offered card gets a tier:

- 0 for a conflict card or a トラブル card
- 1 for a reusable card that is not a needed loop part
- 2 for a good card.

Tier-2 cards are ranked by these keys, in order:

1. community-strong (weight ≥ 80)
2. loop part still missing
3. gives the idol's buff
4. rarity
5. table weight
6. upgraded.

**Conflicts.** A card is a conflict when its main scoring or use condition rests on the other buff of the same plan (好調 ↔ 集中, やる気 ↔ 好印象). The bot finds such cards in the master text with regexes ([`buff_main`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/flows.py#L86-L104)). The patterns include 「wのN%分パラメータ上昇」, 「wがN以上の場合、使用可」, 「以降…w+」 and 「w増加量増加」.

**Loop parts.** For 好調 and 集中 they are 存在感, シュプレヒコール and 脚光, from game8 NIA-M ([`LOOP_PARTS`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/flows.py#L20-L41)). The guiding rule is "only about three kinds of reusable (non-レッスン中1回) cards in the deck". N.I.A calls it `nia.card_loop_three`, and 初 uses `hajime.card_slim`. **There is no numeric deck-size target.** The rules keep the deck small.

**Weak offers.** When no offered card is good, hiro rerolls and then excludes, within a per-page budget ([`_pick_budget`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/deciders.py#L1164-L1210)). The budget is at most 1 of each per page, with one kept in reserve. With neither left, it takes the card that pollutes least.

**Deletes.** 相談 in 初 is delete only. The first delete costs 100P and the second 125P, and each visit allows one. The delete order is:

1. トラブル (眠気)
2. reusable cards without 再動 that are not core
3. conflict cards
4. 「…の基本」 cards
5. the rest, by value
6. spare copies of core cards.

A card has 再動 when its master playEffects include `exam_playable_value_add` or `exam_extra_turn`. 相談 buys no drinks, no cards and no upgrades in 初.

**特別指導 (customise).** hiro uses a community priority table with "must fill to N levels" flags, then asks an LLM about leftover P ([`special_guidance`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/deciders.py#L1696-L1818)). The センス table comes from the memory table (いおん09) ([`SENSE_SPOTLIGHT`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/state/memory_priority.py#L327-L450)):

| Card | Customisation |
|---|---|
| 存在感 | 好調消費−1, a **must** ("the loop won't turn without it") |
| 脚光 | 集中+, or 好調消費−1 |
| シュプレヒコール | 集中消費−1, or 手札強化 |
| 国民的アイドル | 元気 |
| テレビ出演 | worth having only with the 再動 customisation |

**Drinks.** The drink logic centres on H.I.F ([`brain/drinks.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/drinks.py#L1-L20)). Rule tiers rank each drink class. A paired-seed simulation can override a rule only when it wins by more than 2 SE. Only H.I.F simulates. 初 uses the rules alone.

## 6. Support cards and memories (formation builder)

See [docs/formation-plan.md](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/formation-plan.md), [`support_rank.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/support_rank.py), [`support_select.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/support_select.py) and [`memory_priority.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/state/memory_priority.py).

**Inventory first.** hiro scans every owned support card and memory and saves them to JSON. A support card entry has the id, level and limit break. A memory entry has the card, upgrade, timing, stats and ability texts, and the part of the memory list it sits in. Plans are built offline and then written to slots 18–20.

**Plan filter.** The filter is hard. A card whose plan does not match blocks the produce from starting, so such cards are removed. フリー counts as matching.

**Support ranking (default).** The score is the share of top-100 in-game leaderboard players for that idol card and mode who use the card. The data comes from hiro's gakumas.wiki guide pack (`https://hiro.matto.top/gkbench/api/guides/`). Without data for the idol card, it uses the average over idols of the same plan. The score is weighted by reachable level ÷ max level. So a card that can reach only Lv30 of 60 counts half. The top 5 go into the plan. The rental is picked live, by the plan's value with the rental added.

**SP hard constraint.** The plan must hold at least 2 SP cards of the main attribute and 1 of the sub. An SP card has 「xx レッスンSP発生率上昇」. A card with all-attribute SP counts for both. hiro counts cards, not SP-rate percentages. Leaderboard front-runners often run low SP rates, so hiro copies their ranking order but not their SP counts.

**Fallback valuation** (`HIRO_PLAN_METHOD=value`). A card's value is each ability's effect × its trigger count on this route, plus event stats, cards and P. The trigger counts come from their own H.I.F logs ([`ROUTE`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/brain/support_select.py#L53-L77)). They cover lessons, 授業, 活動支給, おでかけ, 相談, exams, customisations and card gains. Cards that pollute the deck lose points. SP rate is valued for the whole formation. The layout is 4-2-0 or 4-1-1 by attribute. hiro states plainly that it has no produce simulator, so these scores only compare formations.

**Memories.** hiro ranks memories by leaderboard usage share.

- A card in the ranking (≥ 5 %) scores 50 + share × 100.
- If our copy is not upgraded, the score is multiplied by 1 − 0.3 × the front-runners' upgrade rate.
- A copy acquired after the midterm loses 4 points.
- Memory quality (customisation, timing, upgrade, abilities, stat bonuses) counts ¼.

Without ranking data it uses a per-plan community priority table. The センス weights are 存在感 95, 脚光 94, シュプレヒコール 88 (start), 国民的アイドル 86, 仕切り直し 84 and アイドル宣言 82. Then come 精神統一 78, テレビ出演 70 and 一発勝負 60. The column balance is A:B = 2:2.

**Memory abilities.** The いおん videos value about 1 point per stat. A fixed bonus is worth its value. A % bonus is worth the real growth increment × %, after cap overflow. Dedicated memories should carry "% bonuses on the two main attributes and a fixed bonus on the sub".

hiro uses **no simulation** to choose anything in the formation.

## 7. Challenge P-items

hiro does not choose Challenge P-items. It reads `produce.challenge_items` only to scale rivals, and it counts one fire for each. Its one community fact concerns N.I.A MASTER. There, the Challenge items' audition bonus total should be 35–40 % (rule `nia.challenge_bonus`). The useful fact for us is the per-fire rival scaling in §3.

## 8. Emulator and benchmarks

**初 `Sim`.** [`gakumas_produce/hajime_nia.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/vendor/gakumas-player/gakumas_produce/hajime_nia.py) keeps week-by-week books of stamina, P, stats and rest count from master rules. The caller must supply every random or play-dependent value, such as the lesson score, stamina spent, 授業 gains and events. It plays no cards, makes no policy decisions and runs no Monte Carlo. Its evaluation is the REGULAR/PRO/MASTER formula:

- floor(stat sum × 2.3)
- a rank bonus of 1700, 900 or 500
- final-score slopes of 0.30, 0.15, 0.08, 0.04, 0.02 and 0.01.

**It has no LEGEND midterm term and no ×2.1.** Our [rating.rs](../../crates/gk-produce/src/rating.rs) is more complete.

**Live results.** These are from one account, with 篠澤広 ([mechanics §3.1](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/docs/hajime-nia-mechanics.md#L56)).

| Difficulty | Grade | 評価値 |
|---|---|---|
| REGULAR | B+ | 9,973 |
| REGULAR | A | 10,428 |
| PRO (final rank 2) | B+ | 8,790 |
| MASTER | A+ | 12,903 |

LEGEND was played end to end on DMM on 2026-11-28, as seen in the test fixtures. No grade was recorded.

**Exam-only benchmark** ([README](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/README.md#L145-L155)). On the 初 exams of gakumas.wiki's `template` set, hiro scores 73.4 % of the omniscient best-known score (mean 36,439, n = 94). UINet scores 51.6 %. There is no rank distribution and no 評価値 for LEGEND.

## 9. Screen reading (brief)

- Page classification and text use whole-frame OCR (`vision.ocr.screen_texts`). That is Apple Vision on macOS and RapidOCR with PP-OCRv3 ja/en elsewhere.
- **Skill cards are identified by image, not by text** ([`vision/card_db.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/vision/card_db.py#L1-L20)). Each card's art gives 500 SIFT descriptors, stored in a faiss IVFFlat index (nlist 1024, nprobe 16). Each descriptor in a screenshot votes for its nearest art. A match needs at least 3 votes. Character-variant art is merged.
- Deck grid cells are found from the A/M/T category-letter template ([`vision/deck.py`](https://github.com/matto49/hiro-gakumas-hero/blob/b9cadb10e049eaee61c8b8ac3296e43f99c6a6b3/src/hiro/vision/deck.py#L1-L20)). An upgrade shows as a count of red-yellow 「+」 pixels, and a customisation as a green badge.
- Memory slots are matched by Lab distance against templates rendered from the client's own icon prefab (rarity frame, plan mask).
- Attributes are read by icon hue. Pink is Vo, blue is Da, and orange or yellow is Vi. The lesson HUD and schedule icons are also read by colour.
- Everything resolves to master-data ids such as `p_card-…`.

## Gap list (ours vs hiro and master facts), ranked by likely impact on pass rate and 評価値

"Ours" means [sim.rs](../../crates/gk-produce/src/sim.rs), [pick.rs](../../crates/gk-produce/src/pick.rs), [master.rs](../../crates/gk-produce/src/master.rs), [rating.rs](../../crates/gk-produce/src/rating.rs) and [produce.py](../../server/gk/agent/produce.py).

| # | Gap | Ours now | What to do | Impact |
|---|---|---|---|---|
| 1 | **Rival boost from Challenge P-items** | `ChallengeLoadout.rival_score_mult` is a flat 1.31 for 3 SSRs. It scales a sampled rival score at both exams (`sim.rs` L935, L2729, L2766) | Track each item's fire count over the run, from its trigger and its 「（プロデュース中N回）」 cap. The triggers are 授業 end, a card gained with deck ≥ 17, and every 3 cards. At each exam set permil = Σ value × fires so far, and scale the master range by hiro's float32 rule. The final can reach +125 %. The midterm boost is lower and depends on the 授業 and card gains before W10. Re-run `produce_sim` with and without the items, because the items may not pay for ×1.5–2.25 rivals when a failed midterm ends the run. Feed the scaled range to the live stage target too | **Highest for pass rate.** Our midterm and final pass rates are too high, and the Challenge recommender is tuned on wrong rivals |
| 2 | **Exam turn types** | `pick::default_turns` sorts the types by our stat-dependent multipliers, with a 42/33/25 split and a fixed interleave. Both the lesson and exam sims use it (`sim.rs` L2235, L2719) | Use the criteria weights (`BattleConfigRecord.criteria` or `weights`) and the client counts from §2. Shuffle the first `turns − 3` turns per deal, and fix the last three from low to high. Agitato then gets Vi 5 / Da 3 / Vo 2 at the midterm and Vi 5 / Da 4 / Vo 3 at the final. Lessons are all one type, so they do not change | **High.** Our turns follow our own stats, which skews the stat-balance tuning (docs/architecture.md, Produce emulator results, "What is still wrong") |
| 3 | **Stat-balance objective** | `stat_marginal_value` uses the criteria weights with ad-hoc balance and lag factors | Replace it with the closed form from §2. The exam value of a stat point is turns × curve slope, plus 2.1 評価値 per point. The slope is 6.00‰ below that stat's criterion and 4.04‰ above at the final, and 13.33‰ and 8.98‰ at the midterm. For Agitato this gives Vi to 1827, Da to 1360, then Vi, then Vo to 1062. hiro has none of this. It follows from master data alone | **High for 評価値 and final pass** |
| 4 | **Support cards as lump sums** | `SupportLoadout` gives lump initial stats, para %, SP % and up to 3 memory cards. It has no per-ability triggers, no event stats and no in-battle card upgrades. This is part of why the emulator ends at about 3300–3400 against about 4600 for humans | (a) Model each owned support's abilities as effect × trigger count on the LEGEND schedule, plus its events. The triggers include lesson and SP lesson end, 授業, 活動支給, おでかけ, 相談, card gains and upgrades, and exam end. This is hiro's ROUTE idea, driven by our emulator instead of a log tally. (b) Add the in-battle card-upgrade roll from §4 to `gk-exam`'s lesson and exam draws. (c) Make the SP-card count (2 or more main, 1 or more sub) a hard constraint in the loadout search | **High for 評価値** (stat sum × 2.1). Medium for the lesson PERFECT rate |
| 5 | **Card-pick reroll** (done live 2026-12-12, `gk-produce::reroll`; sim A/B still open) | `screen.rs` parses `reroll_el` (「再抽選」 or 「引き直す」); `produce.py` now taps it by expected value. `sim.rs` has no reroll | Reroll when no candidate has a positive Δ, or none passes a threshold, and keep one reroll in reserve. Model the reroll in the sim | Medium |
| 6 | **Deck discipline for 好調** | A rollout Δ per pick, plus `apply_mental_diminishing_returns` | Add the community priors from §5 as features or tie-breaks. Prefer 「レッスン中1回」 cards. Cap reusable cards outside the loop parts (存在感, シュプレヒコール, 脚光). Reject 集中-main cards for a 好調 idol, found by regex on the master text. Use hiro's delete order. This helps most where rollouts are noisy (few deals) | Medium |
| 7 | **Customisation must-haves** | `rank_customs` by rollouts | Check that rollouts rate 存在感 好調消費−1 highly. If they do not, force it, since the community says the loop will not turn without it | Low to medium |
| 8 | **Loadout from leaderboard data** | Heuristic presets. The user asked for engine-scored memories | Keep the engine as the judge. Use top-100 usage only as a prior for the candidate list. Get it by scraping the in-game produce ranking ourselves, or from hiro's guide pack after a permission and licence check. Add the hard plan filter that `docs/handoff.md` already plans | Medium (ranking quality) |
| 9 | **Per-run schedule** | The fixed LEGEND master schedule | Read the in-game schedule list once per run (tap the 「中間まで N週」 box) to confirm the week types and lesson levels. The server sets `AddStepLevel` per run | Low, since LEGEND looks fixed. The check is cheap |
| 10 | **Card identity by image** | OCR text snapped to master data | hiro identifies cards by their art (SIFT + faiss) and never OCRs card names. Consider this as a second channel for the deck, offer and 相談 grids if OCR mistakes keep costing recovery time | Medium for reliability and speed. None for policy |

Some things we already do better than hiro, so leave them as they are:

- the LEGEND 評価値 formula (midterm term, ×2.1, rank stat bonuses)
- the HP-priced week schedule (`BattleUtility`, `v_hp`)
- the PERFECT end-HP lesson search
- rollout-based ranking for picks, upgrades, deletes and customisations
- the full 18-week emulator itself.
