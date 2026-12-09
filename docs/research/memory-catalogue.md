# Memory catalogue: the contract between the picker scraper and the set ranker

Started 2026-12-09. Today `form_deck` picks memories by the game's ステージ総合力 and takes the top tiles.
[memory-sets.md](memory-sets.md) showed that the deck moves the score far more than the parameters do. So the
agent should rank whole sets by simulation. Two parts share the file format below.

- **The scraper** lives in `gk/agent` and drives the game. It reads every memory of an idol from the road setup's
  memory picker. It does this once and caches the result.
- **The set ranker** lives in `gk/exam` and runs offline. It builds each candidate set's deck, items and stats from
  the catalogue and a stage config. Then it ranks the sets by simulation.

## What the picker shows

These notes come from ことね on stage 24 (shots `data/shots/screens/mp-*.png`).

- Memories come in groups by P idol. The P idol is the idol card that the produce used.
- ことね has five groups. They are 世界一可愛い私 (好印象), Yellow Big Bang! (好調), がむしゃらに行こう！ (好調),
  学園生活 (好印象) and 初声 (好調).
- Each group header shows the P idol's name and its plan effect (おすすめ効果). It also shows the icons of the P
  idol's own card and item.
- A group opens (∨) to a grid of memory tiles. Each tile shows a rank badge (SS, S+), art and its ステージ総合力.
  The buttons すべて閉じる and すべて開く fold or open all groups.
- A group holds 1 memory (がむしゃら) or more, up to 9 or more (世界一可愛い私).
- A tap on a tile only highlights it. The upper panel then previews the set with that tile in the slot being picked.
- The preview shows the P idol name and Vo, Da and Vi. Each stat shows its change against the committed set
  (「1262 -152」) and its %. 体力 shows its change too.
- The preview's item rows are the stage's 固定 P items (y ~140) and the set's other P items (y ~197).
- The preview's card rows are the Main's 6 cards (y ~269) and the Subs' cards (y ~341). Some Sub cards carry a 重複
  or 制限 mark.
- メイン決定 and サブ決定 commit the choice.
- The Main's plan picks the stage's event family. A 好調 Main changed the 固定 items.
- `gk-perception` already names icon tiles from the P図鑑 catalogue. Each `tile` element has `text`, `ref
  {kind,id}` and `score`. The scores seen were 0.45–0.91.
- The upgrade mark (a red + on the icon) is not always in the matched name.

## File: `<data dir>/road/memories/<idol>.json`

```json
{
  "idol": "藤田ことね",
  "scraped": 1796790000.0,
  "stage": 24,
  "sort": "ステージ総合力, descending",
  "groups": [
    {"p_idol": "世界一可愛い私", "plan": "好印象", "card": "…", "item": "…"}
  ],
  "memories": [
    {
      "key": "世界一可愛い私#0",
      "group": "世界一可愛い私",
      "plan": "好印象",
      "rank": "SS",
      "power": 16914,
      "thumb": "memories/藤田ことね/世界一可愛い私#0.png",
      "cards": [
        {"name": "輝くキミへ", "upgraded": true, "id": 238, "score": 0.52, "restricted": false}
      ],
      "items": [{"name": "ぶた貯金箱", "upgraded": true, "id": 0, "score": 0.8}],
      "as_main": {"vo": 1414, "da": 4001, "vi": 2179, "vo_pct": 561, "da_pct": 2962, "vi_pct": 1705,
                  "stamina": 54, "fixed_items": ["…"]},
      "as_sub": {"ref_main": "世界一可愛い私#0", "vo": 152, "da": 1044, "vi": -125, "stamina": 3}
    }
  ]
}
```

- `key` stays the same across stages. It is the group plus the memory's index in that group under one fixed sort.
  `sort` records that sort.
- `power` is the ステージ総合力 on the scraped stage. It may differ on other stages.
- `thumb` is a crop of the tile art. The agent uses it with `power` to find the tile again.
- `cards` are the memory's own 6 cards, in order, as the catalogue match named them.
- `upgraded` comes from the + mark.
- `restricted` marks a 制限 tile. Such a card has スキルカードスイッチ OFF and never goes into the battle deck.
- `score` is the match score. The ranker uses it to flag weak reads.
- `items` are the P items that the memory brings as Main. The stage's 固定 items are not in this list.
- `as_main` is the preview with this memory alone as Main and the other slots empty. It holds the stats, their %
  on this stage, 体力 and the 固定 items that the memory's plan brings.
- `as_sub` is the change that this memory makes as a Sub on top of `ref_main`. There is one fixed reference Main
  per plan.
- A field that a read could not fill is `null`. Never guess a value.

## The scraper as built (2026-12-09)

`road-memories` (docs/architecture.md, アイドルへの道 battles) wrote the first catalogues: 藤田ことね (27 memories
in 5 groups, stage 26), 氷渡香名江 (6 in 1, stage 25) and 葛城リーリヤ (32 in 5, stage 25). A memory takes about
1.5 s as Main; an idol with its Sub passes takes 2–4.5 min.

What differs from the format above, and why:

- `rank` is always `null`. The badges (SSS, SS+, S+, S, A+, B+, B, C+, C, F) are stylised glyphs over the art.
  OCR reads the letter at best and never the + or the third S, and nearest-neighbour matching of the crops got
  15–18 of 27 right. The thumb shows the badge.
- `as_sub` also holds the set's % (`vo_pct`, `da_pct`, `vi_pct`: the preview with `ref_main` + this Sub), the Sub
  row's tags by card index (`duplicate`, `restricted`) and `brings_items` (the item names the Sub added to the
  preview; always `[]` so far).
- `cards[].runner_up` is the second-best name and its score. `cards[].custom` holds the in-battle effect lines of
  a customised card, but only for memories that `road-memories-check` played (the picker draws a customised card
  like the stock one).
- `as_main.fixed_items` names are `null` below a match of 0.65. The stage's 固定 items are road-only items that P図鑑
  lacks (the battle calls them 初星ライト(紫), 初星オブジェ(銀) …).
- Top level: `subs_by_stage` (`{"26": 3}`), `answers.sub_groups` (the groups the Sub list shows under each plan),
  `read_seconds`, and after a check `checks` and `basics` (`{plan: [the idol's 2 basic cards]}`).
- Group names come from the preview's title by majority and can keep an OCR slip (がむしやらに行こう!, つ踏み出した先に
  for 一つ踏み出した先に). The key only has to stay the same, and it does on a re-read.
- The tiles' within-group order is ステージ総合力, descending, and so is the group order (each group by its best).

**Card names checked in battle** (`road-memories-check`: the memory alone as Main, 所持スキルカード read, retire). Of
9 memories (ことね 4, 香名江 2, リーリヤ 3, including the weakest scores of each idol), 47 of 49 cards that go into the
deck matched by name and upgrade. The 2 others are the same card, スタンドプレ一 (base), on 2 idols. There the
battle reader is wrong, not the scrape: the in-battle text reads 集中+5, which is the base card's (the + card gives
集中+7). The catalogue names the base card with a kanji 一 for ー, so the battle's name match prefers
「スタンドプレー+」 and then treats it as a customised + card. So the scraper keeps the catalogue match (no battle
fallback). The weakest scores (0.38–0.43) were all 制限 cards, which a dimmed overlay covers. They never reach the
deck.

**Basic cards** seen in those battles: 好印象 盛り上げの基本 + 目線の基本, 好調 ステージングの基本 + 振る舞いの基本,
集中 表情の基本 + リアクションの基本, 強気 イメージの基本 + ブランディングの基本.

**The % depends on the stage.** The same set (ことね 世界一可愛い私#0 with #1–#3 as Subs, Vo/Da/Vi 1414/4001/2179)
showed 561/2962/1705% on stage 24 and 588/3774/1341% on stage 26.

## Open questions for the scraper

Record the answers here.

- Can a Sub come from another plan's group, such as a 好調 memory under a 好印象 Main? Is it flagged プラン不一致?
  **No.** Once a Main is committed, the Sub list shows only the groups of the Main's plan (ことね under a 好印象
  Main: 世界一可愛い私 and 学園生活; the 好調 groups are gone). Nothing is flagged, because nothing else can be
  picked. Same-plan groups of other P idols are allowed (学園生活 under 世界一可愛い私).
- How many Sub slots does each stage have? Stage 24 shows Sub 1–3. **3 on stages 24, 25 and 26** (`subs_by_stage`).
  Early stages have fewer (road-clear notes).
- Does a Sub ever bring P items? **No.** On every Sub read of the three idols, the item row stayed the Main's
  (`brings_items` is `[]`).
- Does the set decide the 重複 tiles (a second copy of a 重複不可 card)? **Yes.** The tag sits on the Sub's copy, and
  the Main's copy stays. Under a Main of the same P idol, every Sub's first card (the P idol's own card) is 重複, and
  so is any other 重複不可 card the Main already holds. A Sub of another P idol (学園生活 under 世界一可愛い私) has
  none. The ranker must drop the Sub's copy and keep the Main's. Between two Subs only the full sets on the setup were seen, not which Sub's copy gets the tag; dropping the later Sub's copy is the guess. 制限 tags are the card's own
  (スキルカードスイッチ OFF) and show the same on any set.
