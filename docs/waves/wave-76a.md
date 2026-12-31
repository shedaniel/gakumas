# Wave 76A — Safe news dismissal and memory identity

**Goal.** Unblock Home on the saved お知らせ scene and prevent inventory rescans from changing a formation silently.

**Commit.** The commit containing this report, `Fix news dismissal and memory identity matching`.

## Changes

Home accepts only the separate bottom 閉じる escape on a verified お知らせ dialog. The detector classified one ガシャ category tag as a primary button. The saved scene still triggers the gacha guard. A mocked Home replay of `/tmp/speedrun_paused62_scene.json` recorded one action on 閉じる. Both saved images showed the same panel. Prices, jewel cues, extra dialogs, conflicting controls and unverified escapes stop recovery.

Slot 20 and terminal replay require a unique inventory identity. Card name, upgrade, grant timing, card ID, inferred idol ID and ability IDs constrain the match when supplied. An index cannot resolve an ambiguity. The writer records the selected identity from its inventory snapshot. Legacy index-only entries still require a legal memory and produce card. They cannot detect a same-plan substitution after a rescan.

## Offline verification

The four existing reports were backed up outside the automatic loadout directory. All five passed the [offline check](../setup.md#loadout-search--produce-play-for-non-agitato--logic-idols) before installation and again from `/media/gakumas/data/produce/`. Each passed both slot writer dry runs, `plan_problems == []`, `terminal.setup_for` and a one-deal Rust `produce_terminal` evaluation with the heuristic policy. Indices below identify the 213-row scan used for verification.

| File | Idol | Plan | Resolved memories in order |
|---|---|---|---|
| `loadout_hakusen.json` | 葛城リーリヤ【白線】 | ロジック | 61 輝くキミへ+, 64 私がスター, 139 オトメゴコロ+, 147 仕切り直し+ |
| `loadout_metamorphose.json` | 氷渡香名江【メタモルフォーゼ】 | センス | 16 シュプレヒコール+, 45 天真爛漫, 47 国民的アイドル+, 148 アイドル宣言 |
| `loadout_agitato.json` | 葛城リーリヤ【Agitato】 | センス | 35 至高のエンタメ+, 36 魅惑のパフォーマンス+, 141 シュプレヒコール+, 47 国民的アイドル+ |
| `loadout_kotone_garakuta.json` | 藤田ことね【ガラクタロード】 | ロジック | 64 私がスター, 94 届いて！+, 132 ワクワクが止まらない+, 147 仕切り直し+ |
| `loadout_kotone_sekaiichi.json` | 藤田ことね【世界一可愛い私】 | ロジック | Same four as 白線, with its owned supports and rental |

For 139 and 141, the old portrait IDs disagreed with the signature cards アルバイター and 新進気鋭. The phase, card and abilities matched. For 148, one ability ID changed between scans while all five displayed effects matched. Those corrections were made explicitly in the reports. Runtime matching still refuses the stale identities.

ガラクタロード retains やっと見つけたぞ！. Among the owned copies of 届いて！+, 94 gives やる気 chances at both auditions and bonuses to Dance and Visual. The supplied +708 ± 340 comparison motivated the requested card set. This check did not repeat that experiment or establish an optimal copy.

The requested identity, ProduceGuard and AccountGuard tests passed (134). The separate historical supervised Dance trial still refuses the changed inventory checksums. No game, service or action queue was used.

## Next steps

Recheck the five files after future scans. Verify rental availability through the guarded controller during an authorized run.
