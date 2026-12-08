# Research: the rule DB against master data

Run on 2026-12-08 with [mastercheck.py](../../tools/exam/mastercheck.py) (docs/setup.md, Exam master data). It compares [cards.json](../../server/gk/exam/rules/cards.json) and [items.json](../../server/gk/exam/rules/items.json), compiled from the P図鑑 OCR, with gakumasu-diff [`1d29cc81`](https://github.com/vertesan/gakumasu-diff/tree/1d29cc81e23515c1c78a525de4c7b5ef0909e92a). The master text of each card and item goes through the same parser. So a difference is either OCR damage in the DB or the parser reading clean text another way.

The OCR DB stays the source. The fixes below are parser changes and hand-written overrides, each with its master text in `_why`.

## TL;DR

- **Cards.** Before the fixes, 52 of 912 cards differed in what the engine runs. After them, 2 differ, both about how far a 「（4回まで）」 reaches.
- **Two parser bugs, both clear.**
  - A stray 「0」 made 「眠気を山札のランダムな位置に 0 生成」 generate no 眠気. This hit 6 cards.
  - A line ending in 「・」 was not joined to the next. So 「…の元気値増加+5・」 + 「パラメータ上昇回数増加+2」 gave the 2nd part to every card instead of the named one. This hit 4 cards.
- **One wrong override.** 天使の微笑み(+) had the condition on 元気. Master puts it on the 好印象 score.
- **Order matters, and OCR broke it.** In 10 cards, OCR put a stance change after the score it should multiply. オープニングアクト+ is 強気 then パラメータ+14, so the score is doubled. The DB had it the other way round.
- **Seven cards had 体力 cost 0.** The P図鑑 icon read was empty for them. All seven cost 9.
- **P items.** 12 of the DB's fully parsed items still differ. All are OCR reorders, mostly 「固定体力消費N」 moved out of its condition. Items have no overrides yet, so they are listed below, not fixed.

## Cards: what was fixed

| Kind | Cards | Fix |
|---|---|---|
| 「0」 read in 「…位置に 0 生成」 | 気まぐれハート(+), フルスロットル, リスキーチャンス+, 一発勝負+ (and the + / base pairs) | parser: a count of 0 is 1 (`effects.py`, gen_sleepy) |
| 「・」 continuation | わたしの人生を込めて(+), 日が差す方へ(+) | parser: `_join_fragments` joins a raw line ending in ・ to the next |
| 「…の場合」 without its comma | 火花散るナイトキラー(+) (items) | parser: `normalise` puts the 、 back after 以上/以下/未満 |
| Lines cut or reordered | 弱気じゃいられない!+, 待ち望んだ瞬間(+), 泥臭くあれ!, グーチョキパーデポン(+) (成長 line cut) | override from master text |
| Wrong override | 天使の微笑み(+) | override from master text |
| Rule order | オープニングアクト+, 光り輝く道しるべ, 夏風の通り道, 寄り添う気持ち(+), 日が差す方へ, 結果としての今(+), 踊り狂え！(+) | override from master text |
| 体力 cost 0 (icon not read) | トキメキ+, 受け止める光(+), 虹色ドリーマー(+), 頂点へ(+) | override `cost` 9 |

## Cards: still different

- **トレンドリーダー(+).** The text is 「成長：自身使用後、全力の場合、自身のパラメータ値増加+5・全力値コスト値増加+1（4回まで）」. Our override limits only the cost increase to 4. The parser reading the clean text limits both. The game's meaning is not known. The override stays.
- **Names (41).** Most are OCR names, such as 発勝負 for 一発勝負, 全カサポート for 全力サポート and ハッピー』 for ハッピー♪. They are not renamed, because the battle reads names with the same OCR and matches them against this catalogue.
- **No master card found (13).** These OCR names are too far from any master name. They are 步 (歩), 気分転换, 新進気銳, 心·技·体, 草笛八一モ二一, メリクリで~す』, ラッキー』 + and 出発進行ですわ~』(+). パラメータ+13 is not a name.
- **Rarity (4).** もう怖くないから, 天真爛漫+ and 輝くキミへ are SSR in master but R in the DB. 眠気 is N in master and `trouble` in the DB. The engine does not use rarity.

## P items: still different (not fixed)

The DB entry parses fully, but its rules differ from the master text's.

| Item | DB (OCR) | Master |
|---|---|---|
| あたしだけの一番星+ | 固定体力消費1 first | last |
| ぱちぱち線香花火 | 固定体力消費1 outside 好印象≥6 | inside the condition, last |
| ぴったしコレクション | パラメータ+4 outside 好調≥3 | inside |
| アニメイト装備+ | 元気+3 outside 好調 | inside, last |
| 夜空を従える花 | 元気+3 first | last |
| 太陽まで届ける歌声(+) | 「集中+1」 glued to the card name, so it never fires | 勢い任せ使用後、集中+1 |
| 選びとった熱+ | えいえいお一 (OCR'd name) | えいえいおー |
| 地球とランデブー!(+) | the 手札に移動 line glued to the card name | both read wrong; see the parser gaps below |

Fixing these needs item overrides (`compile_catalogue` applies overrides to cards only) or compiling items from master text.

## Parser gaps on clean master text

These are items whose master text still has `unknown` parts. Most are produce-only (獲得時, おでかけ, 授業・営業終了時, ファン投票数), which an exam never runs. These are the ones an exam or stage can run:

- 「直接効果で体力が減少した時、…」. This is stage 16's P item, and it stays `partial`.
- 「アクティブスキルカード使用時、山札のトラブルカード2枚を除外に移動」. This is stage 17's P item.
- 「<card>を保留に移動」, 「<card>を手札に移動」 (named card moves), 「全力値低下N」, 「強化状態コスト増加Nターン」.
- 「次に使用するメンタルスキルカードの効果をもう1回発動（1回・1ターン）」. Only the アクティブ form parses.
- 「ランダムな山札か捨札の温存効果のスキルカードを手札に移動」. It runs into the next line as a card name.

## Stage schedules

All 15 numbered saved stages match `exam_lesson_buff-0002` (docs/architecture.md, Master data, for what the back-fill changed). The OCR events that disagreed:

- Stage 7 T12 was cut (「消費体力減少三」 for 5ターン). Its T14 was garbled, and master's T14 was never read.
- Stage 8 T12 was cut.
- Stage 10 T11 and T12 were copies of T13.
- Stage 11 T11 was a copy of T12.
- Stage 12 T17 was garbled.
- Stage 14 T18's halves were swapped.
- Stage 17 T10 was an icon.
- Stage 18 T2 was really T3.
