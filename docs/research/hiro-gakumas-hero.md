# Research: hiro-gakumas-hero (初星助手)

Read on 2026-12-08. hiro links point at commit [`b88520e7`](https://github.com/matto49/hiro-gakumas-hero/tree/b88520e7224d66349fa5c51e7a473a4de240292a). gakumasu-diff links point at [`1d29cc81`](https://github.com/vertesan/gakumasu-diff/tree/1d29cc81e23515c1c78a525de4c7b5ef0909e92a), its `main` that day. Nothing from either repo was run. Only the YAML was parsed, in a scratch dir.

## TL;DR

- hiro is a large AGPL-3.0 desktop bot for macOS and Windows. It is very active, with 1,508 commits since 2026-11-02. It plays produce (H.I.F, 初, N.I.A), dailies and アイドルへの道.
- Its exam engine is not text-parsed. It runs on the game's **master data** from gakumasu-diff. Its code follows the client's own C#, with client method names and float32 arithmetic.
- **The most useful find is gakumasu-diff, not hiro's code.** It holds every card, P item and drink as typed effects. It also holds every アイドルへの道 stage schedule, the rival score ranges per stage, and the exam constants.
- **Q5 answered.** Our 氷渡香名江 stage 18 is the master schedule `exam_lesson_buff-0002-stage_018`. Its turn-1 event is 「以降、アクティブスキルカード使用後、スランプ2ターン」, a permanent trigger. Our saved stage was read from turn 9, so it never had that event. The stage item's 低下状態無効 stacks most likely absorbed each スランプ until a turn left none. スランプ first showed at T15.
- **Our schedule read misses turn-1 events.** None of our 16 saved 氷渡香名江 stages has one. Master data gives turn-1 events for stages 1, 4–7, 9, 10, 13 and 15–19. Stage 6 also lost its turn-2 event.
- Four stages we play lost a turn-1 event. Stage 16 lost 気まぐれ, 18 スランプ, 19 手札減少 and 10 固定体力消費3. Stage 10 also shows spurious T11/T12 events, and stage 11 a spurious T11.

## 1. What it is

| | |
|---|---|
| Purpose | A 学マス desktop assistant. It runs produce, dailies, a formation builder, a per-turn replay viewer and an LLM chat agent ([README](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/README.md)). Same author as gakumas.wiki and [gakumas-bench](https://github.com/matto49/gakumas-bench), an exam-algorithm benchmark |
| Scope | H.I.F (stable), 初 REGULAR–LEGEND, N.I.A PRO/MASTER, dailies, アイドルへの道 (usable). On the road it climbs for 3★ and judges memory sets |
| Platforms | macOS through a PlayCover fork, Windows DMM through Win32, MuMu through ADB. No Linux or Proton |
| Languages | Python for the bot and engine, Rust for the engine port and search, Go for the desktop UI |
| License | Own code is AGPL-3.0-or-later. KAA-derived files are GPL-3.0. Game art in `assets/pack/` is game IP and not under the open licence ([assets README](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/assets/pack/README.md)) |
| Maintenance | The repo was created 2026-11-02 and last pushed 2026-12-08. The exam engine moves less. Its last commit was 2026-11-29, and its master snapshot is gakumasu-diff `928da0d` (2026-11-27). That snapshot predates メタモルフォーゼ |

## 2. Game data

hiro ships no card DB of its own. [fetch_master.py](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/scripts/fetch_master.py) downloads 309 YAML tables from gakumasu-diff at a pinned commit. It then builds a SQLite catalog ([data README](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/data/README.md)). The tables that matter to us:

| Table | What it gives us |
|---|---|
| [ProduceCard](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceCard.yaml), ProduceCardCustomize, ProduceCardGrowEffect, ProduceCardSearch | Every skill card with typed costs, conditions and effects. 1,849 rows (name × upgrade). 柔らかな光の中で, 魅惑の視線, 存在感, 覚醒 and シュプレヒコール are there |
| [ProduceItem](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceItem.yaml), ProduceDrink, ProduceExamTrigger, ProduceExamEffect, ProduceExamStatusEnchant | P items, drinks, triggers and effects as typed rows. なにかが変わる予感(+) is there, with メタモルフォーゼ（支度） |
| [ProduceDescriptionExamEffect](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceDescriptionExamEffect.yaml) | Effect type to in-game name. `ExamMetamorphose` is （支度）, `ExamMetamorphoseAfter` is （披露）, `ExamGimmickSleepy` is 弱気, `ExamPanic` is 気まぐれ |
| [ExamSetting](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ExamSetting.yaml) | The exam constants (below) |
| [ProduceExamGimmickEffectGroup](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceExamGimmickEffectGroup.yaml) | **Stage events** for produce exams, contests and the tower. Each row has a start turn, a field condition, a priority, the effect id and its Japanese text |
| [Tower](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/Tower.yaml) | One アイドルへの道 per idol. `tower_001-hkne` is 氷渡香名江, shown from 2026-12-08 11:00 |
| [ProduceExamBattleNpcGroup](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceExamBattleNpcGroup.yaml) | Rivals per idol and stage. For 氷渡香名江 stage 18, 1st scores 152,237–154,237, 2nd 98,789–100,789, 3rd 45,342–47,342 |
| ProduceExamBattleConfig, ProduceExamBattleScoreConfig | Pass criteria and the parameter-to-multiplier curve. hiro's `score_bonus_permils` (src/hiro/bench_bridge/tower.py) skips the game's rounding and reads 1–4% low; the exact version is `gk.exam.stagepct` (docs/architecture.md, Memory sets, The stage %) |
| TowerLayer, TowerLayerExam | **Empty** in the public dump. So the data does not say which variant (0001 or 0002) an idol's stage uses. hiro fills that from captured bindings ([tower.py](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/src/hiro/bench_bridge/tower.py#L1-L30)) |

Tower schedules are keyed by plan family, not by idol. The families are `exam_lesson_buff` (集中), `exam_parameter_buff` (好調), `exam_review` (好印象), `exam_card_play_aggressive` (やる気), `exam_concentration` (強気) and `exam_full_power` (全力). Each has variants 0001 and 0002. Gimmick ids read `p_exam_gimmick-tower_001-<family>-<variant>-stage_<N>`.

氷渡香名江 (センス/集中) uses `exam_lesson_buff-0002`. Its stages 16–20 match our saved events exactly, apart from the missing turn-1 events. Layer P items are `pitem_tower_001-<family>-<slot>-stage_<N>`, and the slot equals the variant ([tower.py](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/src/hiro/bench_bridge/tower.py#L373-L380)). 3★ needs 1st place. Stages 26 and 27 also need a clear condition. Stage 26 needs 2 or more 低下状態 at the clear. Stage 27 needs 5 or fewer SSR cards in 除外.

**ExamSetting constants.**

| Constant | Value |
|---|---|
| 好調 | 1500‰ |
| 絶好調 | +100‰ per 好調 turn |
| 不調 | **667‰** (we use 0.668) |
| 消費体力減少 / 増加 | 500‰ / +1000‰ |
| 元気増加量減少 | 667‰ |
| Hand / hold / draw / REST | 5 / 2 / 3 / +2 体力 |
| 指針 | 強気 2000 / 2500, 温存 500 / 250, 全力 3000 |
| 気まぐれ cost candidates | 1, 2, 3, 4, 5, 6, 7, 7, 8, 8, 9, 9, 10, 11, 12, 13, 14, 15 |
| メタモルフォーゼ | （支度） for the first 500‰ of turns, buff gains +1, score −250‰. （披露） buff gains −1, score +250‰ |

**Can it replace our OCR-parsed DB?** For cards, items and stage schedules, yes, and it is better. It is typed, complete and current. gakumasu-diff updated on the day 氷渡香名江 launched. It also has the turn-1 events our read misses.

It cannot replace the in-battle reads (hand, statuses, customised numbers). It also cannot tell which variant an idol's stage uses. Find that by matching the schedule we read against both variants. At the very least, use it as a checker for our rule DB and saved stages.

**Licence.** gakumasu-diff has no licence file. The data belongs to the game publisher and comes from the client. Our own OCR of the same screens has the same status. Keep the YAML out of git and fetch it at a pinned commit, as hiro does.

hiro's code is AGPL-3.0. Reading it to learn the rules is fine, because facts are not copyrightable. Do not copy its code into our repo. Also do not copy its client-derived tables ([`enums.json`](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/enums.json), [`status_classes.json`](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/status_classes.json), [`effect_target_types.json`](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effect_target_types.json)) verbatim. Take the facts and write our own tables.

## 3. Mechanics compared with our assumptions

The engine is [gakumas_exam](https://github.com/matto49/hiro-gakumas-hero/tree/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam) (Python). A Rust port sits next to it. It follows the client closely, so it is the best open source on mechanics I know of. But it predates メタモルフォーゼ, and some of its rules are marked 待核 (unverified).

| Topic | hiro and master data | Ours | Verdict |
|---|---|---|---|
| Score formula | [CalculateAddingParameter](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L19-L78). base = max(0, ceil(集中強化 × 集中) − 集中減少 + 熱意 + value). Then base × 好調 × 不調 × (1 + Σ増加%) × max(0, 1 − Σ減少%) × 指針, ceil. Then [AddParameterFix](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L81-L89) applies ceil(turn ‰ × v) | The same three roundings | **Agrees.** Change 不調 to 0.667. hiro adds a float32 epsilon before each ceil |
| 集中強化 rounding | ceil(combined 集中 multiple × 集中) inside base ([line 69](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L69)). 集中効果1.5倍 is the same multiple | ceil(集中 × 1.2), then × 1.5 | Agrees within our data |
| 絶好調 | 好調 bonus 0.5 + 0.1 × 好調 turns, times the 好調2倍 rate ([lines 26-33](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L26-L33)) | Same | Agrees |
| スランプ | Every normal hit is 0 ([line 22](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L22), [line 93](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L92-L93)). 好印象's turn-end hit is a normal hit, so it is 0 too. Fixed パラメータ (`ExamLessonFix`) skips the スランプ check ([lines 143-145](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L143-L145)) | No score at all | Agrees for normal hits. Check fixed パラメータ in a trace |
| 気まぐれ | A turns status. After each turn-start draw, each hand card gets a fixed cost for 1 turn. The cost is a uniform pick from the 18 candidates. Turn 1's initial deal and effect draws do not trigger it ([turn draw](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1123-L1130), [panic](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1145-L1151)). It is a 低下状態 | Parsed, not simulated | **Adopt.** It is now fully specified |
| 弱気 | `ExamGimmickSleepy` adds a permanent value that stacks ([line 471](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L471)). The 元気 gain is ceil(やる気 × rate) + value, then 元気増加量減少, then minus 弱気, floored at 0 ([CalculateAddBlock](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L96-L117)) | N off after やる気, no tick | Agrees. It also comes after 元気増加量減少, and it is a 低下状態 |
| 手札減少 | Each add is a new instance, and the values sum. The turn-start draw is max(0, 3 − Σ) ([line 1122](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1122)). Effect draws are not reduced | N fewer at turn start | Agrees |
| 低下状態無効 | [IsBlockAddStatus](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/status.py#L250-L258) runs in every status add whose effect type is a debuff. It spends one stack and drops the add. **It does not check the source.** So our own card's 元気増加無効 also spends a stack | Our `DEBUFFS` list | Add 集中減少, card-use bans and the Reduce family (below). Make our own 元気増加無効 spend a stack. Recheck that it blocks 眠気, because 眠気 is a card, not a status add |
| 集中2倍 | Adds ceil(‰ × 集中 / 1000) as a fixed add, so no 集中増加量 buffs apply ([lines 496-499](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L496-L499)). It runs when the event fires at turn start | Doubles 集中 at that turn's start | Agrees. The fixed add hints that メタモルフォーゼ's ±1 does not apply to it |
| メタモルフォーゼ | Not in hiro. The master constants above are all there is | ×0.75 / ×1.25 as own factors, ±1 on gains | The constants confirm ours. The rounding of 500‰ of an odd turn count is still open |
| Status ticking | `SetPassingTurnStartAll` marks every status after the draw and the after-draw triggers ([line 1141](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1141)). Only marked statuses tick at turn end ([SpendTurn](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/status.py#L681-L705)). Turns added to a marked status tick. 熱意 is born marked. **The last turn does not tick** ([lines 1254-1258](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1254-L1258)) | Assumption 4 | Agrees. It also fixes where turn start ends, which is after the after-draw triggers |
| Turn-start order | 全力 exit or entry, card turn counters, the stage event (its condition is checked now), turn-start triggers, the draw, 気まぐれ, then after-draw triggers ([start_turn](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1070-L1143)) | Events, turn-start triggers, draw | Agrees. Add the after-draw phase. 「ターン開始後、スキルカードを引く」 (stage 9 T1, stage 18 T3) fires after the draw, so it can overflow the hand |
| Event scheduling | At most one event per turn. The lowest priority wins ([setup_gimmicks](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1153-L1174)) | Absolute turn to effects | Same for the tower, where every event has a fixed start turn |
| ターン追加 | Adds one turn ([line 356](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/effects.py#L356-L359)). The added turn takes the last turn's type ([line 115](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L115-L120)) | Assumption 15 | Agrees |
| 「ターン内にN回使用するごとに」 | Its count resets at each turn start ([line 1078](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1078-L1080)). It ignores field conditions. The battle-long 「N回使用するごとに」 counts a play only while the trigger's condition holds ([lines 732-736](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L732-L736)) | `every_use` with filter `turn` | Agrees. Check the condition gating of our battle-long `every_use` |
| 「除外にあるスキルカードを山札の一番下に移動」 | The effect `e_effect-exam_card_move-p_card_search-lost-deck_last-all-0_0` has pick range All. So **every** removed card moves to the deck bottom | Moves the most valuable one (assumption 21) | **We are wrong.** Move all of them |
| 好印象 at turn end | ceil(好印象 multiple × 好印象), then a normal hit 1 + 追加発動 times ([lines 1238-1245](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1238-L1245)). 集中, 好調, 指針 and スランプ all apply | Assumptions 7 and 18 | Agrees |
| Spent triggers | At turn end, a trigger whose count is used up is removed, unless a P item placed it ([lines 1247-1250](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/exam.py#L1247-L1250)) | — | A detail |

The debuff types that 低下状態無効 blocks, from hiro's effect-type table ([status.py](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam/status.py#L22-L29)):

- スランプ, 気まぐれ, 不調, 弱気, 手札減少
- 元気増加無効, 元気増加量減少, パラメータ上昇量減少
- 消費体力増加, 消費体力追加, 体力回復禁止
- 集中減少, card-use bans (「…スキルカード使用不可」)
- 指針 locks and 指針 reset
- The reductions of 好調, 集中, 好印象, やる気 and 全力値

## 4. Solver

**Search.** [search.rs](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam_rs/src/search.rs) samples determinised worlds. Each world reshuffles the deck below any known top cards and reseeds the rng ([sample_world](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L60-L77)). It also swaps unseen turn types among themselves and keeps each type's count. We use an average multiplier there instead.

Each world runs GNRPA, a nested rollout policy adaptation (Cazenave 2020) ([gnrpa](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L310)). The policy is a softmax over action codes, which are turn, play index, card and upgrade. Each level adapts it toward its best line. The defaults are 2 levels, 60 iterations and an end-turn bias of −1. Worlds vote on the first move ([search](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L383)). There is no learned value function, and playouts run to the end.

**Objective** ([Objective](https://github.com/matto49/hiro-gakumas-hero/blob/b88520e7224d66349fa5c51e7a473a4de240292a/vendor/gakumas-player/gakumas_exam_rs/src/search.rs#L79-L150)). The value is stars × 10¹⁰ + score. Stars come from the place against the rivals. A tie counts as a loss, and each rival counts at its `scoreMax`. Stages 26 and 27 add their clear conditions.

**Fallbacks.** UINet, an ONNX policy net from GKMSUINet, and community rules. An optional external engine can recover the rng seed from the screen and so know future draws. It is off by default, and games that use it are marked.

**Reported results.** These are on gakumas.wiki's fixed problem sets, as a share of an omniscient best-known score (README §评测). On アイドルへの道 the built-in solver gets 56.9% and UINet 34.6%. On H.I.F the built-in solver gets 37.1%. It is their own benchmark, so treat the numbers as a rough guide.

**What to take.** Take the rival-based target, the turn-type shuffling for unseen turns, and maybe a small bias toward immediate score. Our `evaluate(target=)` already supports a target. GNRPA against our racing at equal time is untested. Our bench shows rollout count matters most, so GNRPA is only worth a try in a fast engine.

## 5. The stage 18 スランプ

The full `exam_lesson_buff-0002-stage_018` schedule from ProduceExamGimmickEffectGroup:

| T | Condition | Effect |
|---|---|---|
| 1 | None (a debuff) | 以降、アクティブスキルカード使用後、スランプ2ターン. Its trigger fires after each active card, with no limit |
| 3 | 集中 ≥ 6 | 以降、ターン開始後、スキルカードを引く |
| 6 | Last card mental | スキルカード使用数追加+1 |
| 9 | Last card mental | スキルカード使用数追加+1 |
| 12 | 集中 ≥ 27 | 集中2倍 |
| 15 | スコア ≥ 30000 | パラメータ上昇量増加300%（4ターン） |

Each active card adds 2 turns of スランプ, and the turns stack. Each 低下状態無効 stack cancels one add. The stage item gives 2 stacks per 2 plays in a turn. So スランプ appears the first time an active card is played with no stack left. The deck has many actives, so stacks drain once turns have only one play.

The search has to model this. While スランプ lasts, scoring plays are worth nothing. Mental cards and 2-play turns are worth more.

## What to adopt (priority order)

1. **Fix the missing turn-1 events.** Read the schedule before turn 1 starts. Or take the events from ProduceExamGimmickEffectGroup, using `tower_001-exam_lesson_buff-0002-stage_<N>` for 氷渡香名江. Pick the variant whose events match the read. Then back-fill the saved stages, recompile, and rerun [fidelity.py](../../tools/exam/fidelity.py) and [bench.py](../../tools/exam/bench.py).
2. **Check our rule DB against gakumasu-diff.** Fetch pinned YAML at setup time, not into git. Write a tool that compares each card's typed effects and each stage's events with [cards.json](../../server/gk/exam/rules/cards.json), [items.json](../../server/gk/exam/rules/items.json) and the saved stages. Later, compile rules straight from the master effects instead of P図鑑 OCR.
3. **Fix four engine rules.**
   - 除外→山札の一番下 moves all removed cards.
   - 不調 is ×0.667.
   - 低下状態無効 blocks by effect type whatever the source, including our own 元気増加無効. Its list gains 集中減少, card-use bans and the Reduce family.
   - 「ターン開始後」 triggers run after the draw.
4. **Simulate 気まぐれ.** After each turn-start draw from turn 2 on, give each hand card a cost for that turn. Draw it uniformly from the 18 candidates. It is a 低下状態. Sample the costs in search worlds. On the live mirror, read them from the hand.
5. **Use the rivals as the search target.** Load ProduceExamBattleNpcGroup for the idol and stage. Pass 1st place's `scoreMax + 1` as `target` for 3★. That makes P(reach) the objective, as in hiro. Stages 26 and 27 also need their clear conditions.
6. **Shuffle unseen turn types.** In each world, deal the known per-type turn counts over the `?` turns instead of using the average multiplier.
7. **Watch the traces for three open questions.** Does スランプ block fixed パラメータ? hiro says no. Does メタモルフォーゼ's ±1 apply to 集中2倍? hiro's fixed add suggests no. How does 500‰ of an odd turn count round?
8. **Leave GNRPA and UINet for now.** Racing is tuned and measured. The hand read costs far more than the solver does (stage 19 study).
