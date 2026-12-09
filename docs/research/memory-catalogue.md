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
docs/architecture.md, Memory sets. The command is in docs/setup.md, row アイドルへの道 memory sets. The tests use
two fixtures in this format, both in `server/tests/exam/fixtures/`:

- `memories-fixture.json` is hand-made.
- `memories-real-subset.json` holds 8 memories of the real ことね catalogue of 2026-12-09, plus `_check`: the
  stage 26 battle read of 世界一可愛い私#0 + #1, #2, #4 (stats, %, 山札).

How the ranker reads each field:

- `cards[]`: `name` and `upgraded` resolve to the rule DB card, and the `id` is the fallback (through the P図鑑 when
  the zukan is on the box). OCR variants are folded (♪/』, 一/ー, 三/ミ, 八/ハ, 二/ニ).
- 制限: a card listed in `restricted`, or in `as_sub.restricted`, stays out of the deck. A `restricted: null`
  card goes in and gets a note. A match `score` under 0.5 gets a note.
- 重複: the ranker computes it from the rule DB's 重複不可 flag and keeps one copy, the most upgraded.
  `as_sub.duplicate` agrees: every mark in the real catalogue fits this rule (`test_dedupe_matches_the_games_marks`).
  So the Sub order does not change the deck.
- Basic cards: the 2 cards of the Main's plan are added (`BASICS`).
- `items`: the Main's items only. The stage's 固定 items come from master data for the Main's plan family.
  `as_main.fixed_items` is not used.
- `as_main` and `as_sub`: a set's stats and 体力 are the Main's `as_main` plus each Sub's `as_sub`. The sum
  matches the battle read exactly.
  - A null `as_main` stat or 体力 means the memory cannot be Main. A missing `as_sub` means it cannot be Sub.
    Both are listed in the result.
  - The stage % comes from the agent's read when given, else a catalogue read (the Main alone, or the Main + a
    Sub whose `ref_main` is that Main), else a robust fit of every `as_main` and `as_sub` (stat, %) sample.
  - Each set says how far its stats lie past the samples. Past 10% its % is `unresolved`.
- `power`: picks the reference set, the one the game's ステージ総合力 order would form. A power far off a robust
  line of power on Vo + Da + Vi is ignored as an OCR error: 716506, 52921, 17017 and 194 in the real catalogue.
- `answers.sub_groups`: the groups a Main's plan may take Subs from. Names compare with OCR variants, small kana
  and spaces folded, and a name that matches no group is warned about. Without it, the Main's plan only, unless
  `--cross-plan`.
- `subs_by_stage`: the Sub slots. `--subs` overrides, and 0 is a valid answer.

## Ranker needs

1. **The % of whole sets.** The % is not a function of the stats: Vi 1962 reads 1082% with one Sub on 世界一可愛い私#1
   and 929% with another. A full 3-Sub set lies 35–46% past every sample on Vo and Da, and the fit misses the stage
   26 battle read by −2%, −18% and −11%. The live agent must read the preview % of the ranker's `finalists` and
   call `rerank` (CLI `--rerank … --measured …`) before it commits. More whole-set previews in the catalogue
   (Main + 2 or 3 Subs) would shrink the gap.
2. **Customised card numbers.** Please add `cards[].custom`: the effect lines, as the setup page 2 card text or
   the battle list shows them. The ranker compiles them when present.
3. **The stage of the %.** The % is read on the scraped `stage`. Ranking another stage marks every read and
   fitted % `…@stage N` and unresolved.
4. **Basic cards.** The table is keyed by the Main's plan. The scouts cannot tell whether it is keyed by the plan
   or by the idol, and nothing covers 強気 or 全力. An optional top-level `basics: {plan: [name, name]}`
   overrides it.
5. **The stage 26 deck check (resolved).** The scout's pile read left out the 2-card opening hand (a 手札減少1
   item; 本番前夜 starts in hand): 16 in 山札 + 2 = 18 = the ranker's deck. Its 虹色ドリーマー+ is the base card
   misnamed, because the rule DB spells the base 虹色ドリーマ一 (kanji 一). The catalogue was right.
6. **審査基準.** The turn-type counts come from the idol's scout, else 45/33/22 with a warning.
