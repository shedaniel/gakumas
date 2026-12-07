# Screen map

What each game screen looks like and how to move between them, from walking the game by hand with
`tools/agent/screens.py` (shots and perception's reading under `data/shots/screens/<name>.png|json`).
Coordinates are pixels on the 540×960 game. Procedures act on recognised elements, not these
coordinates; they are here to find things again.

## Bottom bar

Home has a curved bar: コミュ (72,835), アイドル (165,865), ホーム (270,880), コンテスト (378,865),
ガシャ (465,835). Tab screens have no home icon; the ホーム tab leaves them.

- **コミュ**: story buttons over a 3D room (no readable layout yet).
- **アイドル**: プロデュース編成・スキルカード, サポートカード, メモリー.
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
