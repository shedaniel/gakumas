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
2. **Top** (`road-1`): IDOLROAD header, プロローグ / 報酬一覧 / 総合ランキング, 合計★獲得数報酬 (a
   claim at N/340), then a card per idol: its current STAGE number and stars N/81. Locked idols say
   "True End 達成で解放".
3. **Idol map** (`road-saki`): stages along a path, each with 3 stars and two rewards (50 jewels each,
   one needs 3 stars). The left column shows stars, achievement rank-up progress (報酬受取), the next
   costume reward, ステージ別ランキング, Pランキング. The current stage has 挑戦する.
4. **Stage setup** (`road-s11`): turns (e.g. 12), 応援/トラブル events, Pアイテム, 審査基準 (the
   Vo/Da/Vi weighting bar), a fixed idol card with its stats and stamina, and the deck: Main memory +
   two Sub memories (おまかせ fills them, リセット clears; おすすめ効果 hints the plan, e.g. 好印象).
   ⓘ by the stars: ★ 3rd or better, ★★ 2nd or better, ★★★ 1st.
5. **Play** (`road-play-*`): an exam-style stage. Top: turns left and that turn's parameter (e.g.
   ビジュアル 1899%), six competitors ranked live with scores, stamina and 元気. Left: active effects.
   Bottom: the hand (2–5 cards, centred, so positions shift with hand size). Tap a card once: its text,
   SELECT, a cost preview and, for scoring cards, the points it would add; tap it again to play.
   SKIP (498,586) passes the turn for +2 stamina. 「もう一枚使用できます」 means another card this turn.
   A 「スキルカード使用確認」 popup warns when a card would do nothing (好印象 0, no target), with
   キャンセル / 決定 and 次回以降表示しない.
6. **Result**: 合格/不合格 and the final ranking with each competitor's Vo/Da/Vi split; 再挑戦 or
   一覧に戻る (back to the idol map).

First try (2026-12-08, Saki stage 11, preset memories, naive play): 不合格, 6th, 2,9xx against 28,384
for 1st. Clearing needs memories that fit the stage and real card choices: the playground for the
card-playing agent.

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
4. **開始確認**: the whole formation, event bonus, costumes, and 獲得量上昇アイテム ticked **使う** by
   default (starting spends them), then **プロデュース開始** with the stamina cost (100 → 85). Not
   pressed yet: a produce is long and spends stamina and items, so it waits for the produce agent.
