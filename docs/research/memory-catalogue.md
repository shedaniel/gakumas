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

## Open questions for the scraper

Record the answers here.

- Can a Sub come from another plan's group, such as a 好調 memory under a 好印象 Main? Is it flagged プラン不一致?
- How many Sub slots does each stage have? Stage 24 shows Sub 1–3.
- Does a Sub ever bring P items?
- Does the set decide the 重複 tiles (a second copy of a 重複不可 card)? If so, the ranker must remove duplicates.

## The set ranker

`server/gk/exam/memsets.py` and the CLI `tools/exam/memsets.py`. The full method and cost are in
docs/architecture.md, Memory sets. The command is in docs/setup.md, row アイドルへの道 memory sets. A hand
fixture in this format is `server/tests/exam/fixtures/memories-fixture.json`. It is not a real read: two of its
memories come from the shots `mp-main` and `mp-gam-tile`, and the rest are made up.

How the ranker reads each field:

- `cards[]`: `name` and `upgraded` resolve to the rule DB card. The `id` is the fallback, through the P図鑑 when
  the zukan is on the box. OCR variants are folded (♪/』, 一/ー, 三/ミ). A `restricted` card stays out of the
  deck. A `restricted: null` card goes in and gets a note. A `score` under 0.5 gets a note.
- 重複: the ranker computes it from the rule DB's 重複不可 flag. The Main's copy wins. Among the Subs the
  upgraded copy wins, because the Sub order is ours to pick.
- Basic cards: the 2 cards of the Main's plan are added (`BASICS`).
- `items`: the Main's items only. The stage's 固定 items come from master data for the Main's plan family.
  `as_main.fixed_items` is not used: the tower items are not in the P図鑑, so perception names them after the
  nearest icon (mp-main reads はばたくブローチ twice).
- `as_main` and `as_sub`: a set's stats are the Main's `as_main` plus each Sub's `as_sub`, 体力 included. The
  stage % is a monotone fit, per plan and stat, of every (stat, %) sample. Sets past the samples are marked
  `extrapolated`.
- `power`: picks the baseline, the set the game's ステージ総合力 order would form. Each result row shows its deck
  against that set.
- `plan`: picks the Sub pool (the Main's plan only, unless `--cross-plan`) and the stage family.

## Ranker needs

The ranker runs without these, but each one is a guess or a gap until the scraper fills it:

1. **The % of a set, not only of a lone Main.** Every set's stats lie above every `as_main` sample, because
   the Subs add to them, so every set's % is extrapolated. Please add `vo_pct`, `da_pct` and `vi_pct` to `as_sub`,
   as the preview shows them with `ref_main` + this Sub. The ranker already reads them as samples at
   ref_main's stat + the delta. Better still, add a few whole-set previews, such as the committed set on the setup
   page.
2. **Customised card numbers.** A customised memory card looks like the stock card on the picker. The
   ranker plays the stock numbers, and on 氷渡香名江 one customised card carried 50–90% of the score
   (memory-sets.md §2). Please add `cards[].custom`, the effect lines as the setup page 2 card text or the battle
   list shows them. The ranker compiles them when present. Two different customisations of one card name in a set
   cannot both be kept; the ranker keeps the Main's and notes it.
3. **Sub slots per stage.** Please add `subs_by_stage`, `{"24": 3, …}`, for the stages seen. Without it the CLI
   takes `--subs`, default 3.
4. **The stage of the %.** The % is read on the scraped `stage`. Ranking another stage with it is flagged. Does
   the % change by stage? If it does, the catalogue needs `as_main` per stage, or the ranker should rank only the
   scraped stage.
5. **Basic cards.** The table is read from the scouts and keyed by the Main's plan. The scouts cannot tell
   whether it is keyed by the plan or by the idol, since each idol played one plan. Nothing covers 強気 or 全力.
   An optional top-level `basics: {plan: [name, name]}` overrides the table.
6. **Cross-plan Subs and 重複.** See the open questions above. Until they are answered, `--cross-plan` is off by
   default, and 重複 follows the rule above. If the game marks 重複 by slot order and not by upgrade, the
   ranker must order the Subs instead of picking the upgraded copy.
7. **審査基準.** The turn-type counts come from the idol's scout (road/scout), else 45/33/22 with a warning.
   The setup's 審査基準 button would give them per stage.
