# Screen map

What each game screen looks like and how to move between them, from walking the game by hand with
`tools/agent/screens.py` (shots and perception's reading under `data/shots/screens/<name>.png|json`).
Coordinates are pixels on the 540×960 game. Procedures act on recognised elements, not these
coordinates; they are here to find things again.

## Bottom bar

Home has a curved bar: コミュ (72,835), アイドル (165,865), ホーム (270,880), コンテスト (378,865),
ガシャ (465,835). Tab screens have no home icon; the ホーム tab leaves them.

- **コミュ**: 初星コミュ (166,600), アイドルコミュ (374,607), サポートコミュ (166,695), イベントコミュ
  (374,696) over a 3D room. Story scenes have SKIP (165,900) → スキップ確認 → 決定.
- **アイドル**: Pアイドル育成 (the big button), and three buttons that open bubble menus rather than
  screens: プロデュース編成・スキルカード (182,620: 編成 / スキルカードスイッチ …), メモリー (106,700:
  memory sets per scenario, e.g. HIF 選抜試験), サポートカード (258,698: the owned card list with
  詳細を見る and **サポート変換 (conversion: never tap)**).
- **コンテスト**: attempts N/5 top, Pランキング, アイドルへの道 (110,663), コンテスト (380,668; rate Pt
  and rank). The contest flow is in architecture.md (Contest).
- **ガシャ**: banners with 1回引く / 10回引く (jewels). Never tapped.

## Daily reset (05:00)

日付変更 popup (タイトルへ only) → title (tap anywhere below the logo) → ログインボーナス (tap; NEXT
marker on the next day's reward; several taps) → home. `home()` handles all of it.

## アイドルへの道

A free practice mode: no stamina or items. Contest tab → アイドルへの道.

1. First visit plays a short story (SKIP at 165,900 → スキップ確認 → 決定).
2. **Top** (`road-1`, `scout-top*`): IDOLROAD header, プロローグ / 報酬一覧 / 総合ランキング, 合計★獲得数報酬 (a
   claim at N/340), then a card per idol, three a row (header STAGE N at x 102 / 271 / 439, the name ~158 px
   below, the stars 「N/81」 ~205 px below): N is the **highest stage cleared** (the map opens on N+1; 3 stars a
   stage, so N/81 ≤ 3N), 「STAGE -」 when locked. Locked idols say "True End 達成で解放" or show a lock. The list
   scrolls (wheel at 270,600) and keeps its scroll when left and reopened. On 2026-12-09: 14 cards, 雨夜燕 and
   紫雲清夏 locked.
3. **Idol map** (`road-saki`): stages along a path, each with 3 stars and two rewards (50 jewels each,
   one needs 3 stars). The left column shows stars, achievement rank-up progress (報酬受取), the next
   costume reward, ステージ別ランキング, Pランキング. The current stage has 挑戦する.
4. **Stage setup** (`road-s11`, `s10setup`): turns (e.g. 18), 応援/トラブル event icons, Pアイテム (the
   stage's own item), 審査基準 (the Vo/Da/Vi weighting bar), a fixed idol card with its stats, each
   stat's multiplier (Vo 346% / Da 1129% / Vi 1905% for Saki) and stamina, and the deck: Main memory +
   two Sub memories (おまかせ fills them, リセット clears; おすすめ効果 hints the plan, e.g. 好印象). A Sub must be
   of the Main's plan: with a Main whose plan has no other memory (月村手毬's アイヴイ, 好印象), メイン決定 leaves the
   picker open with 「このステージに編成可能な「月村 手毬」のメモリーが複数枚ないため、メイン設定のみの編成になります」 above
   OK (270, 813) and no Sub slot; OK closes it onto the setup with the Main alone. The picker's 「すべて閉じる」
   collapses its groups and closes nothing.
   ⓘ by the stars: ★ 3rd or better, ★★ 2nd or better, ★★★ 1st (the map's stage node has the same ⓘ
   beside its stars). 応援/トラブル shows one icon per event (blue 応援, red トラブル; two at (306,57) and
   (362,57) on stages 1, 10 and 11); the road agent taps each to read the stage's events by turn, turn 1's
   included, since the battle never lists turn 1's. An icon opens **応援/トラブル詳細** (`road-setup-16-1`): the
   orange title bar, 「ステージN」, a card per event turn (「Nターン目」, the event's icon and its condition and
   effect, turn 1's first), scrolling, and 「× 閉じる」 at the bottom centre (270, 845). It can take over a second
   to open, and left open it covers 挑戦する and eats its tap (2026-12-10). Its frames go to
   `data/logs/road-setup-<stage>-<i>.png`. A 「+1」 icon (stage 16: (362, 57)) has a white cross in its diamond. Before memories are set the header shows ? for turns and events
   (「メインメモリーのおすすめ効果に応じてターン数、応援/トラブル、Pアイテムが決まります」). Page 2/2 (› at 343,504) lists the
   deck as card tiles in rows (idol card + Main, then each Sub); a tap shows a card's text. Tiles
   marked 制限 are switched off (スイッチ設定がOFF) and 重複 are second copies of 重複不可 cards: neither
   is in the battle deck (18 tiles → 14 cards here, plus 2 the stage adds). 詳細 (461,149) is
   Pアイテム詳細: the stage item and the memories' items with their texts.
5. **Battle** (`b1`, `q*`, `t4b`): exam-style. Top left: the dial with turns left (tap: the schedule)
   and this turn's parameter and multiplier. Top: six competitors ranked live, each with its score at the
   column's foot (y≈110); ours is the column framed in white, with the biggest digits, and a white line
   divides 1st–3rd from 4th–6th. The rivals' scores climb each turn toward their final. Right of it: the stamina bar with 体力 (heart) and 元気
   (the shield). Left column: the next event (tap it, or the dial, for the schedule), then a status
   icon per active status (tap any for the status list). Bottom: the hand, each card with its name on a
   label strip (y≈836; 1–5 cards, centred, so positions shift with hand size) and, for scoring cards,
   the points it would give now in the turn's colour. Tap a card once: its text, SELECT, the cost
   preview on the bars; tap it again to play. SKIP (498,586) rests for +2 体力. A 「スキルカード使用確認」
   popup warns when part of a card would do nothing (決定 plays it anyway; 次回以降表示しない is ticked).
   Bottom right: 345,900 the battle log, 416,900 所持スキルカード, 489,900 the menu.
   - **Menu** (`scout-menu`): クリア条件 (270,731), ヘルプ (91,829), リタイア (219,829), 再挑戦 (398,829).
     **Retire** (`scout-retire`): リタイア asks 「リタイアしてステージ一覧に戻りますか？ ※リタイアすると進行中のデータは
     破棄されます」 with キャンセル / OK (375,870). OK drops the battle (free, nothing kept) and lands on the idol's
     map with the same stage selected. `retire_battle` does this (the `road-scout` action).
   - **Retry** (`再挑戦確認`): 再挑戦 on the result asks 「ステージを再挑戦しますか？」 with two options,
     編成して再挑戦 (to the stage setup) and 同じ編成で再挑戦 (straight to the battle), then OK / キャンセル.
     `confirm_retry` picks 編成して on every second miss (the memories change there), else 同じ編成で.
   - **Resume** (`アイドルへの道再開`): after the game exits mid-battle, opening アイドルへの道 shows
     「挑戦中のステージ情報があります。ステージを再開しますか？」 with リタイア (drops the battle), キャンセル
     and 再開する. `open_idol` taps 再開する and the battle continues where it was cut off. The dialog names no idol, so each battle start writes `data/road/current.json` (`{idol}`); a run for another idol taps リタイア (then OK) instead, since resuming would play that idol's battle under this run. A battle cut off on its last turn can come back as its results (次へ … 一覧に戻る); `open_idol` taps through them to the map.
   - **Schedule** (`bev*`): 「現在Nターン目」, 「3位以上で合格」, the three multipliers, then each later turn
     as 「Nターン後」 with its parameter and any 応援/トラブル event and its condition (「好印象が60以上の
     場合、好印象2倍」, 「スコアが6900未満の場合、不調4ターン」). Scrolls; closes with the round ×.
     The current turn's event (turn 1's at the start) is not listed. The road agent tries the stage setup's
     応援/トラブル icons for it (step 4 above; docs/architecture.md, Setup events); master data only checks it.
     Every later turn has a row, in order. OCR often drops the lone 「1」 of 「1ターン後」 (which once left
     turn 2's type unknown, saved as `?`) or reads a 2 as 1, so `sequence_heads` numbers each page's headers
     as row index + the offset most read numbers agree on.
     A row whose header OCR misses lets the row above run on and take its event; the same event at k and
     k+1 is kept at k+1 only (stage 19: 不調 at 「15ターン後」 also read under 14).
   - **Status list** (`buffs`): every status by name with its value — 好印象 shows its stacks as
     「33ターン」 and says it scores its stacks at turn end and drops by 1 at turn start;
     パラメータ上昇量減少 「20% | 1ターン」; 発動予約 (an item's pending part); 応援 (a permanent extra draw).
   - **所持スキルカード** (`bpile`, `bgrid`, `pitems`): 手札 / 山札 / 捨札 / 除外 with counts. Grid mode or
     list mode (the toggle at 486,724), list mode showing each card's in-battle text, which can differ from
     P図鑑 for a customised memory card (手拍子+ 270% where P図鑑 says 200%). The Pアイテム tab lists the
     items with their texts. 閉じる at 270,870.
   - **Battle log** (`log*`): per turn, every change with its source: 「スキルカード「…」 好印象 0 → 9」,
     「持続効果「好印象」 スコア 0 → 153」, item and 応援 draws.
6. **Result**: the final ranking (each competitor's Pt and Vo/Da/Vi split; ours has ログ). It opens on a full-screen 不合格 (or
   pass) title card; the ranking rows then slide in one by one, with 再挑戦 and 一覧に戻る under them (stage 25 of
   氷渡香名江: six rows, 1st 491,263 and 2nd 350,818 on both tries of 2026-12-10, 3rd 210,563). A pass shows
   「N位」 and 次へ, then CLEAR with the stage's stars; a fail shows 不合格. Then 再挑戦 or 一覧に戻る
   (back to the idol map). Retrying costs nothing.

The `road-play` action plays a battle on screen to its end (docs/architecture.md, アイドルへの道 battles).
Saki stage 10 (18 turns, preset memories): a naive first try ended 6th; `road-play` with the stage's events
and items in the engine cleared it 2nd with 49,454 Pt (3rd needs 33,772; the engine predicted 49.4k).

## Home entries

Left: 親愛度 (52,340; idol picker sheet with each idol's affection N/37, 閉じる), 活動費 (52,425),
お仕事 (52,505; flow in architecture.md), イベント (63,690; the 開催中イベント overlay listing events
with dates, closed by the round × at the bottom). Right: プレゼント (488,340), ミッション (488,425),
アチーブ (488,515; per-idol achievement ranks, アイドル / プロデュース / その他), パス (475,592;
ミッションパス with **パス購入 (a purchase: never tap)**), ショップ (475,690; purchases: never go
inside). Top: PLv badge (60,60; next PLv and its unlocks), the banner carousel (430,135; e.g. a
パネルミッション sheet). Bottom: ≡ menu (489,911): プロフィール, フレンド, 名刺, サークル, 持ち物,
ショップ, P図鑑, パネルミッション, 一括DL, データ連携, お問い合わせ, キャッシュクリア, タイトル, その他.

Event pages restyle the nav pill (white on colour); `home()` taps its home spot by position.

## プロデュース

Home → プロデュース (270,750) → the scenario carousel (‹ 30,447 / › 510,447):

| Scenario | Difficulties (stamina) |
|---|---|
| 定期公演『初』 HAJIME | レギュラー (94,679; 15), プロ (270,679; 20), マスター (446,679; 20) |
| NIA (NEXT IDOL AUDITION) | プロ (169,679; 20), マスター (371,679; 20) |
| HIF | 選抜試験 (136,679; 20), 本戦 (404,679; 20, 推奨PLv70) |

Also there: 研修 (training, N/25), 編成, スキルカードスイッチ, P評価ランク実績, アチーブ, ランキング.

Picking a difficulty opens a 4-step setup (progress chips top left; True End条件 top right):

Steps 1–3 also show the **チャレンジPアイテム** panel under the stats (「通常・SPレッスン上限 合計 +N」, slots 1 2 3); step 4 shows it read-only (「未設定」). Its picker lists items by effect lines only; the name shows in the detail panel once a row is tapped (docs/architecture.md, Slot 20 writer).

1. **アイドル選択**: a carousel of produce idol cards (each with plan, unique card, stats Vo/Da/Vi
   with growth %, stamina, おすすめ効果), filters プラン / 特訓段階 / sort, 一覧, Pアイドル設定.
   次へ (270,818).
2. **サポート選択**: 5 support cards from a saved set (N/20, ‹ › to switch sets) plus a
   **レンタルのみ** slot that must be filled before 次へ works: it opens a list of friends' cards with
   their effects (キャンセル / 決定). おまかせ asks to auto-build and warns the current set is not
   saved: never use it (it overwrites the player's formation).
3. **メモリー選択**: 4 memories from a saved set (named, e.g. 好印象), flagged プラン不一致 when they
   do not fit the idol's plan. 次へ asks 「レンタル可能」 when memory rentals remain today (3/3):
   キャンセル or 次へ (continue without).
4. **開始確認** shows the formation, event bonus, costumes and 獲得量上昇アイテム.
   The user confirmed that the gray checks beside **使う** indicate OFF. The earlier
   assumption that these ticks indicated active items was incorrect. See the
   [visual checks](display.md#setup-boost-ambiguity) before **プロデュース開始**.

- Loading screens (NOW LOADING…) can show a comic panel in a white frame that reads as a dialog; `home()` checks for LOADING before trying to close a dialog.
