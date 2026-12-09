# Choosing memory sets on アイドルへの道 by simulation

Research of 2026-12-08. Would the road agent pick better memories by simulating each candidate
set in the exam engine? And what would that take? The work was offline only. The game was not tapped, because a
`road-clear` run was live. Sources are the picker shots `data/shots/screens/k3`–`k6`, the setup shots `s10setup`
and `s10p2`, the road formation code of [hiro-gakumas-hero](hiro-gakumas-hero.md), and the engine runs below.

**Verdict.** Yes, it is worth building. The deck moves the engine's score far more than the parameters do.
One card out of the deck moves the mean final by −90% to +50%. Three random cards swapped move it by −90% to
+84%. Parameters move it no more than linearly, so ×0.9 on every multiplier gives ×0.90. The top memories'
ステージ総合力 differ by 2–6%, but their cards differ completely. Ranking by ステージ総合力 therefore picks on the
smaller effect. A cheap evaluator (greedy self-play) ranks deck variants like the real search (Spearman 0.89–0.90)
at about 5 s a candidate. The real work is reading each memory's contents from the picker, which is safe to tap.
Fix the hand read first, because it is worth more (see Priority).

## 1. What a memory gives a road stage

The stage setup has one Main and two Sub memories (docs/screens.md, アイドルへの道 step 4). In the picker
(`k4`–`k6`), a tap on a tile only highlights it. The upper panel then previews the set. メイン決定 and サブ決定
commit the choice. Nothing in the picker costs anything.

| Part | From the Main | From each Sub | Readable from |
|---|---|---|---|
| Vo / Da / Vi and the stage multipliers (%) | its parameters | floor(its parameters / 5), exactly (`k6`: +309 / +164 / +499; all 195 `as_sub` stats agree) | picker preview and setup page 1, by OCR. The value and the % sit side by side |
| 体力 | its stamina | a few points (`k6`: +6) | the same |
| Skill cards | its 6 cards | its 6 cards, except tiles marked 重複 or 制限 | picker preview (rows under the idol) and setup page 2/2 (rows Main, Sub 1, Sub 2), as icons |
| P items | its items (2 slots beside the stage's 固定 item) | none | icons in the preview. Texts are in 詳細 (Pアイテム詳細) on the setup |
| Basic cards | the idol's 2 basic cards, not shown on the page (hiro `with_initial_cards`) | | the battle's 所持スキルカード |

A 重複 tile is a second copy of a 重複不可 card. A 制限 tile is a card with スキルカードスイッチ OFF. Neither goes
into the battle deck. On 氷渡香名江, one Main item is the idol's own メタモルフォーゼ item.

The multiplier is not a fixed function of the parameter. In `k5` → `k6`, Vi rose from 2510 to 3009 and its %
stayed at 2815. In the same step, Vo rose from 1449 to 1758 and its % rose from 1303 to 1465. So the agent must
read the % of the actual set. Computing it would need master data (hiro's `score_bonus_permils`), and the agent
must not rely on master data.

**Correction (2026-12-09).** The % is now computed from master data, which the user approved that day
(docs/architecture.md, Memory sets, The stage %). Each type's % comes from the stage's curve at that stat. One
factor cuts all three types for every stat under its 審査基準 criterion. A Sub adds exactly floor(stat / 5).
hiro's formula has the right shape but no rounding inside, so it reads 1–4% low. With the rounding, every read
fits exactly. That is 130 catalogue previews, 4 set previews, a battle read and 16 setup reads. Both `k5` and
`k6` above fit as well, on one config (`319_214_533-985_657_1642`, a low stage whose number we do not know). Vi
2510 and 3009 both lie past the curve's last point (1942), so the Vi % stays flat. Vo 1449 and 1758 lie on the
curve. The Sub deltas +309 / +164 / +499 are floor(1547 / 5), floor(824 / 5) and floor(2497 / 5) of
メタモルフォーゼ#1's stats.

**ステージ総合力** is the number on each picker tile. For 氷渡香名江 the tiles read 17019, 16734, 15975, 15960,
11619 and 11028. The picker sorts by it. It is the game's own rating, and we do not know its formula. It does not
see the stage's events or how the deck fits them. `form_deck` takes the top tile as Main and the next two as
Subs. After every second miss it moves the offset by 2 over six fixed positions (`MEMORY_TILES`).

**What the picker shows.** The stage idol's memories appear as a 3×2 grid under the idol's header. 氷渡香名江
has 6, with the 集中 plan icon. The list has a scrollbar and a すべて閉じる button, so other groups may sit
below. We have not checked whether the road accepts other idols' memories.

For each tile, the preview shows the parameters, the %, the stamina, the P item icons and 6 card tiles of about
60 px. OCR reads the numbers. The icon detector and a catalogue match name the cards. On frames it never saw,
the detector found all 10 memory-list icons at 0.97 (architecture.md, Icon detector). A red + marks an upgraded
card. A customised memory card (here シュプレヒコール+, with changed numbers) looks like the stock card. Its numbers
show only in the battle's list-mode text (road.py `customised`), or in the card text from a tap on setup page 2.

## 2. Offline experiment: how much the deck moves the score

The tool is [tools/exam/memory_spread.py](../../tools/exam/memory_spread.py). It plays saved stage configs
(`data/road/stages`) with variants on paired seeds, so a variant and the saved deck draw from the same
`build(config, seed)`. It prints each variant's mean against the saved deck.

| Variant | What it stands for |
|---|---|
| `-<card>` | that card out of the deck: its marginal value |
| `-item<i>` | a P item out. The Main gives every item but the last; the last is the stage's own |
| `mult×f` | every multiplier ×f: a weaker or stronger set's parameters |
| `swap<k>#j` | k random cards replaced by random upgraded センス / フリー cards not in the deck: another memory's cards |

The swaps stand in for other memories. They use random catalogue cards, and they can remove the basic cards,
which a real memory change cannot. They show how far the score spreads across decks. They do not show what the
idol's real memories would score.

**Greedy runs.** `--solver greedy` plays every decision with the search's rollout policy. The run used 200 seeds
on stages 10–20 and the stage files as of 21:43. It played 68,600 games in 6.5 min on 4 cores of a loaded box.
The ratio is the variant's mean / the base mean. The swap columns give worst / median / best of 10 random decks.

| Stage | base mean | P(1st) | ×0.9 | best single drop | worst single drop | `-item0` (idol item) | swap3 | swap6 |
|---|---|---|---|---|---|---|---|---|
| 10 | 86,863 | 0.97 | – | 表情の基本 1.15 | シュプレヒコール+ 0.65 | 0.70 | 0.31 / 0.83 / 1.84 | 0.24 / 0.62 / 0.95 |
| 11 | 109,754 | 1.00 | – | 表情の基本 1.17 | シュプレヒコール+ 0.40 | 0.69 | 0.18 / 0.76 / 1.14 | 0.24 / 0.45 / 0.78 |
| 12 | 70,627 | 0.98 | – | 表情の基本 1.27 | シュプレヒコール+ 0.30 | 0.71 | 0.26 / 0.76 / 1.61 | 0.14 / 0.65 / 1.34 |
| 14 | 80,036 | 0.88 | 0.90 | 表情の基本 1.31 | シュプレヒコール+ 0.29 | 0.69 | 0.51 / 0.73 / 1.08 | 0.13 / 0.51 / 1.18 |
| 16 | 51,088 | 0.04 | 0.90 | 表情の基本 1.21 | シュプレヒコール+ 0.47 | 0.59 | 0.48 / 0.72 / 0.99 | 0.07 / 0.59 / 1.60 |
| 17 | 111,840 | 0.47 | 0.90 | 魅惑の視線 1.04 | シュプレヒコール+ 0.51 | 0.53 | 0.42 / 0.80 / 0.94 | 0.05 / 0.84 / 1.38 |
| 18 | 242,788 | 0.80 | 0.89 | 表情の基本 1.16 | シュプレヒコール+ 0.10 | 0.53 | 0.08 / 0.30 / 1.31 | 0.04 / 0.11 / 0.76 |
| 19 | 260,572 | 0.64 | 0.89 | 立ち位置チェック+ 1.23 | シュプレヒコール+ 0.30 | 0.56 | 0.09 / 0.98 / 1.41 | 0.06 / 0.46 / 1.24 |
| 20 | 81,157 | 0.00 | 0.90 | 表情の基本 1.34 | シュプレヒコール+ 0.38 | 0.72 | 0.24 / 0.51 / 1.14 | 0.11 / 0.56 / 0.97 |

P(1st) is the share of games above the 1st rival's max (`rivals` in the stage file at the time). Greedy plays
far worse than the search. On stage 19 it scores 261k where `race` scores 499k. So read P(1st) as relative.

What the runs say:

- **Parameters are linear and small.** ×0.9 on the multipliers gives ×0.89–0.90 on every stage. P(1st) moves
  little, from 0.64 to 0.42 on stage 19 and from 0.47 to 0.40 on stage 17. The top four memories differ by 6% in ステージ総合力
  (17019 → 15960), which is worth about 6% of score at most.
- **The deck matters a lot, and stage by stage.** One card, the customised シュプレヒコール+, carries 50–90% of
  the score. On stage 18 the stage's own item (低下状態無効) cancels the スランプ event, and without it the score
  falls to 0.
- **Weak cards cost score just by being drawn.** On 7 of 9 stages, removing 表情の基本, 立ち位置チェック+ or
  コール&レスポンス+ raises the mean by 7–34%. A set with fewer filler cards or more 重複 can beat a set with
  a higher ステージ総合力.
- **The idol's P item** (メタモルフォーゼ, from the Main) is worth 28–47%. A Main without it must make that up.
- **Spread across decks.** Random 3-card swaps range from ×0.1 to ×1.8, with a median near ×0.75. On 8 of 9
  stages some swap beats the saved deck. Real memories differ by 6 to 18 cards, so the choice among them can
  plausibly be worth tens of percent, far beyond the parameter effect.

**Does greedy rank like the real player?** Stages 17 and 19 (stage files as of 21:48) were played with 17 variants
each. Greedy played them with 200 seeds, and `race` with 64 rollouts a decision and 8 seeds. The race
run took 1,695 s on 4 cores. The rank correlation of the variant means is 0.90 on stage 17 and 0.89 on stage 19.

| Variant | 17 greedy | 17 race | 19 greedy | 19 race |
|---|---|---|---|---|
| -立ち位置チェック+ | 1.06 | 1.17 | 1.07 | 1.50 |
| -表情の基本 | 1.11 | 1.15 | 1.13 | 1.12 |
| best swap | 1.28 (swap6#0) | 1.31 (swap6#1) | 1.30 (swap6#3) | 1.11 (swap6#3) |
| mult×0.9 | 0.90 | 0.90 | 0.90 | 0.90 |
| -item0 | 0.65 | 0.79 | 0.71 | 0.67 |
| -覚醒 | 0.59 | 0.64 | 0.65 | 0.68 |
| -シュプレヒコール+ | 0.42 | 0.56 | 0.33 | 0.31 |

Both solvers agree on the large effects and on which decks are bad. Near the top they can disagree. On stage 17,
swap6#1 scores 0.98 under greedy and 1.31 under race. With 8 seeds, race's SE is about 10%, so a top-end
disagreement of that size is partly noise. Use greedy to prune and `race` to settle the last 2–3 sets.

## 3. Cost

**Simulation.** A greedy game takes 10–30 ms on this box at load average 30–45. With 200 paired seeds, the SE of
a difference is 2–3% of the mean. That is enough to separate the 10%+ gaps that matter. One candidate costs
4–6 s on one core.

With 6 memories there are 6 Mains × C(5,2) = 10 Sub pairs, so 60 sets. On 4 cores that takes about 75 s. Pruning
first helps. A Main without the idol item, or a set whose cards are a subset of another set's cards at lower
multipliers, need not be played.

`race` with 64 rollouts a decision takes 8–50 s a game on the loaded box. Use it only for the top 2–3 sets, with
a few seeds.

**Reading.** Read each memory once per idol and cache it. Memories change only when the player produces or
converts. The steps for one picker tile:

1. Tap the tile. It is only highlighted.
2. OCR the panel's parameters, %, stamina and the Sub deltas.
3. Name the card and item tiles with the detector and the catalogue.

That takes about 3–4 s a tile with the Mac OCR, so roughly 30 s for 6 memories.

To preview a whole set's multipliers, tap the Main, then メイン決定, then a Sub tile. The panel shows the set's %
(`k6`). The % depends on the stage and is not linear (§1), so do this only for the 2–3 finalists. The setup's
page 2/2 and 詳細 confirm the committed deck and item texts. `play_battle` reads those again anyway.

**Taps.** All of these are safe:

- the picker tiles, メイン決定 and サブ決定
- リセット and its 決定
- the setup's › and ‹
- 詳細 and its round ×

Never tap 選抜試験 or メモリー変換 on the メモリー list (`mem.png`), or anything outside the road setup. The road
setup itself costs nothing.

**Open questions.**

- Can the road use other idols' memories? Scroll the picker and look.
- What is the exact Sub parameter share? Compare the OCR'd deltas with the Sub's own preview.
- What is a customised memory card's text before the battle? Tap its tile on setup page 2. Until then, use the
  text last seen in a battle, which `customised` already saves in the stage config.

## 4. Recommended design

1. **Memory catalogue.** Add it to road.py and cache it in `<data dir>/road/memories/<idol>.json`. Key each picker
   tile by its ステージ総合力 number and rank badge, because tile positions shift when the sort or the set changes.
   Store per memory:
   - its parameters, % and stamina as a Main, and its deltas as a Sub
   - its card names, with upgrades, and the 重複不可 flags from the catalogue
   - its item names, and the item texts from 詳細 once committed

   Refresh the cache when the tile numbers change.
2. **Set builder.** Add it to `gk/exam`, offline. For a stage config and a set, it builds:
   - the deck, as Main cards + Sub cards, minus 重複 copies and 制限 cards, plus the idol's 2 basics. Use the
     customised text where known.
   - the items, as the Main's items and the stage item
   - the multipliers, read from the preview where possible. Otherwise estimate them as the Main's % plus the Sub
     deltas, scaled by the % per point seen. Estimate the stamina the same way.
3. **Ranking.** Use greedy self-play with 200 paired seeds. The objective is the road objective, which ranks by P(rank wanted or
   better) first, then by the mean (architecture.md, アイドルへの道 battles). For the top 2–3 sets, read their real %
   from the preview. If they are within 2 SE, settle them with `race` at a small budget.
4. **Retry.** On a miss, keep the best set, because a miss at P(1st) 0.5 is mostly draw luck. Move to the next set
   only when its estimate is within noise, or after k misses. This replaces the fixed offset rotation, which walks
   into weaker sets blindly.
5. **Check.** Add a real-memory mode to memory_spread.py. It plays the cached memories' sets on saved stages and
   compares the result with what `form_deck` would pick.

**Priority.** The stage 19 study (architecture.md, Fidelity) found that the hand read costs about −110k of 528k.
The agent sees 2–3 of the 4–5 hand cards. That −20% hits every battle, with any set. Fix it first, because the set
evaluation also assumes the search sees the hand.

The memory picker comes next. Its gain depends on how different the idol's memories' cards are, and only the
catalogue (step 1) will show that. Step 1 alone is a cheap first deliverable that decides whether steps 2–4 pay.

**Aside on スキルカードスイッチ.** The engine says switching filler cards off (制限) would raise the score on most
stages. That setting lives in the player's formation (アイドル → プロデュース編成・スキルカード). It also affects the
player's produces, so it is the user's call, not the agent's.

## Reproduce

```
GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/memory_spread.py \
    --stages '氷渡香名江-1[0-9],氷渡香名江-20' --seeds 200 --swaps 10 --jobs 4 --out greedy.json
# race cross-check, slow (about 30 min on 4 cores):
#   --stages '氷渡香名江-17,氷渡香名江-19' --solver race --rollouts 64 --seeds 8 --swaps 5 \
#   --only="-表情の基本,-シュプレヒコール+,-覚醒,-立ち位置チェック+,-item0,mult×0.9,swap3,swap6"
```

The live agent rewrites the stage files. At 21:48 on 2026-12-08, every 氷渡香名江 file was saved again without
`master`, `rivals` or `target`. Copy `data/road/stages` first and pass `--data` when you compare runs.
