# Produce Agent (定期公演『初』 レジェンド)

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Actions](../docs/architecture.md#actions), [docs/roadmap.md § M4](../docs/roadmap.md#m4--autonomous-定期公演初-レジェンド-produce-runs-in-flight).*

While アイドルへの道 tests pure battle play, **プロデュース (Produce)** is the full campaign: 18 weeks of scheduling lessons, managing stamina, building a 20–30 card deck, buying or deleting cards in 相談, holding and drinking P drinks, and clearing 中間 (Week 10) and 最終 exams—all while spending real AP.

The M4 produce agent targets **定期公演『初』 レジェンド (LEGEND)** exclusively (18 weeks, Vo/Da/Vi stat cap 3000, レジェンドレッスン / 特別指導; Regular, Pro, and Master are skipped).

## State-machine controller (`produce.py` + `gk-produce::screen`)

Pure produce screen classification and OCR-box parsing live in **`crates/gk-produce/src/screen.rs`** (zero Python dependencies, exposed via `gk_py`), while `server/gk/agent/produce.py` is a thin desktop tap-planning and control-loop shell exposed as two console procedures:

- **`produce-scout` (read-only, zero taps):** Inspects whatever produce screen is currently visible—classifying it in Rust across all 18 canonical screen states, running the Rust safety guard, parsing weekly stats/stamina/P-points or card/drink/consult/event/result views, and printing `produce_pick`'s recommendation.
- **`produce-play` (guarded loop, `dry_run=1` by default):** Steps through a `初` レジェンド run (accepting optional `idol` and `plan` overrides: `センス` / `ロジック` / `アノマリー`). In dry-run mode it logs every planned decision and tap without clicking; with `dry_run=0`, it executes guarded taps with action-aware settle pacing (`0.35s` dialogue advance, `0.38s` lightweight taps/1st-tap previews, `0.80s` heavier transitions), skips safe in-produce HUD transition animations via guarded upper-center taps (`(0.50, 0.28)`, capped at 6 consecutive taps and never firing on loading/network/post-produce/danger/dialog/data-update frames), and writes structured `.json` snapshots and `.jsonl` step streams to `data/produce/runs/` for the `#/produce` console view. `actions.py` `home` also recovers cleanly from `データ更新` server pushes via `タイトルへ`.

`gk-produce::screen` classifies all **18 produce screen states** (`danger`, `lobby`, `scenario_select`, `setup_wizard`, `setup_modal`, `popup_reward`, `week_schedule`, `card_pick`, `drink_pick`, `consult`, `upgrade_pick`, `delete_pick`, `change_pick`, `event_choice`, `lesson_or_exam`, `exam_ranking`, `result`, `unknown`) and fuzzy-matches offered cards, P drinks, and P items against the compiled master databases (`cards.json`, `drinks.json`, `items.json`) using a shared Rust `ScreenCatalog`.

When a lesson or exam begins, `produce.py` hands control directly to `road.play_battle`—passing the current P-drink slots, lesson targets (`is_lesson`, `clear_score`, `perfect_score` via Rust `parse_battle_hud`), structured masterdata (`battle_spec`), and the safety guard. For lessons, clearly read HUD `CLEARまで`/`PERFECTまで` values take precedence while any missed threshold or turn count falls back to exact masterdata (`produce_master.lesson_spec`). For Week 10 midterm and Week 18 final exams, `produce_master.exam_spec` supplies exact turn counts, Vo/Da/Vi criterion weights, piecewise score curves, and rival rank targets. During battle, if the Rust solver chooses a P drink, the loop taps the bottom-left drink slot, confirms `使う` through the guard, and applies the drink without advancing the turn. When the lesson or exam finishes (including early exits on `PERFECT`), remaining stamina, drinks, deck cards, and P items sync straight back into `ProduceState`.

Live **定期公演『初』 レジェンド** progress: **Run #1 completed end-to-end** (Weeks 1–18, ending/memory generation & reveal, clean return to Home with 0 guardrail violations), Agitato signature P-item `天性の才能` is compiled in `rules/items.json`, and live battle P-drink execution plus post-battle deck/items/drinks sync are verified.

## OCR names snap to masterdata (`gk-produce::resolve` / `gk/exam/resolve.py`)

OCR misreads names (`王子様隠しかほちや` for `王子様隠しかぼちゃ`) and sometimes reads an item's description line as if it were a name (`名前に「基本」を含むスドを除`). Those strings used to land in the P-item list, failed to match anything in the engine, and showed as `未対応`. Now every name the agent reads is treated as a search query against the game's master data: it always snaps to the closest real card, P item, P drink or idol, using the name, the description text, and filters for plan, rarity and `+`. The agent keeps the canonical name and id plus a confidence score. When the confidence is low, the agent reads the P-item tab once more. If the read is still bad, the agent logs it and snaps it anyway. Description lines and duplicates are dropped, and battle P items use the master description instead of the OCR text. Items that only act on the produce map (such as `王子様隠しかぼちゃ` and `仲良しアルバム`) stay in the produce state but are left out of battles, so they are no longer counted as `未対応`. The safety guard still reads the raw screen text. Details: [docs/architecture.md § OCR names resolve to masterdata](../docs/architecture.md#ocr-names-resolve-to-masterdata).

## Static masterdata integration (`gk-produce` / `produce_master.py`)

Live **定期公演『初』 レジェンド** runs query compiled static tables from `$GK_DATA/master/produce_hajime_legend.json` via the shared portable Rust crate **`crates/gk-produce`** (`master.rs`, exposed through the thin `server/gk/exam/produce_master.py` facade, falling back gracefully when the file is absent):

- **Idol plan & stat bias:** When an idol name is provided (or detected on the setup wizard's idol screen), `produce.py` and `produce_pick.py` automatically resolve the idol's plan (`センス`/`ロジック`/`アノマリー`), specialty, and Vo/Da/Vi target weights instead of assuming `センス` with uniform weights.
- **Event choices (`おでかけ` / `授業`):** `gk-produce` (`event_choice_effects`, `score_event_choice`, `rank_event_choices`) matches choice text and visible preview tooltips against structured masterdata, favoring stamina recovery when HP is low, free stat gains aligned with the idol's bias and 3000-cap headroom when healthy, and open P-drink/card rewards while avoiding heavy HP loss or trouble cards.
- **Consult (`相談`), `特別指導`, & weekly schedule:** Missing OCR prices in 相談 fall back to exact `consult_cost` tables (upgrade/delete scaling and card/drink rarity prices), while live `相談` tracks selected items (`交換する` → `交換確認` → `交換`), skips `交換済`/dimmed slots and detail modals (`スキルカード詳細` → `閉じる`), handles in-produce `強化`/`削除`/`チェンジ` card pickers (protecting unique SSR signatures and skipping trouble cards) and `特別指導` (evaluating `customs.master_customs()` + `rank_customs` against `upgrade_el`, picking positive-delta affordable options on the 3-option picker, confirming `カスタマイズ確認`, persisting applied customizations in `ProduceState.custom_cards`, and skipping dim/maxed slots up to 2 per visit), and exits cleanly via `終了` → `相談終了確認`/`特別指導終了確認` (`決定`/`終了する`). `recommend_week_action` uses `week_schedule` and the 3000 stat cap to track weeks until W10 midterm / W18 final and avoid wasting lessons on capped stats.

## Coupled-deal Rust decision scoring (`gk-produce` / `produce_pick.py`)

Every week in Produce asks deck-building questions: *Which of these 3 cards (or skip) makes my deck strongest? Which card should I upgrade or delete? Which P drink is worth holding? Should I take a Vo/Da/Vi lesson, 相談, おでかけ, or 休む?*

All of this domain logic lives in **`crates/gk-produce`** (`pick.rs`, with zero Python dependencies so desktop PyO3 and future Android companion advisors share one core) behind the thin `server/gk/exam/produce_pick.py` facade:

- **`eval_deck`, `rank_card_picks`, `rank_upgrades`, `rank_deletions`, `rank_drink_picks`:** Evaluates every candidate deck or P-drink change in a single multi-threaded Rust call on **coupled deals** with `q_v2.npz` (`DistillModel`) support and zero per-candidate Python round-trips. Shared cards keep their relative draw order across every reshuffle, collapsing variance across adds, removes, upgrades, and drink swaps.
- **Fast enough for live play:** A 32-deal decision on a 20-card deck completes in **~24–54 ms** in Rust (including P-drink-aware rollouts, cutting drink-pick latency by >40% over the old per-deal Python loop), returning ranked scores and marginal deltas that are logged directly into the produce trace.
- **`recommend_week_action`:** Scores weekly schedule choices (Vo/Da/Vi/Legend lessons, おいこみ, 授業, 相談, 活動支給, おでかけ, 休む) in Rust against remaining weeks, upcoming W10 midterm / W18 final exams, idol stat weights, and the 3000 stat cap. Stamina is priced, not floored: `marginal_hp_eval` estimates how much 評価値 one more HP is worth at this week (HP is scarce after the Midterm, where nothing heals it for free, and worthless in the Final), so resting or going out is worth the HP it restores and a lesson pays for the HP it costs. It also pushes lagging stats: the live run that failed its Final had Vo 938 / Da 532 / Vi 1941 against criteria of Vo 1062 / Da 1360 / Vi 1827.
- **Battle utility:** Each lesson and exam handed to the battle loop carries a `BattleUtility` that tells the search what the end of the battle is worth: in lessons, surviving HP (at the week's `marginal_hp_eval`) and unused P drinks (they carry over to the exams); in the exams, the real Legend 評価値 curve with its pass line. The exams do not price leftover HP or drinks, because doing so made the Midterm play too timidly.

## Offline produce emulator (`produce_sim`)

`crates/gk-produce` also contains a full 18-week Legend produce emulator (`sim.rs`, command `produce_sim`). It plays whole runs offline (schedule, lessons, events, 相談, 特別指導, card and drink picks through the same decision code the live agent uses, and battles played by the Rust search), scores them with the exact Legend 評価値 (`rating.rs`), and runs ~6–8 runs a second. `--compare-hp-opt` plays the same seeds with the old schedule and with the HP-aware one and reports the paired difference; `--preset agitato-live` approximates a real support/memory loadout.

On 2026-12-12 (50 runs, 葛城リーリヤ【Agitato】) the HP-aware schedule raised the mean 評価値 from 7828 to 8867 (bare loadout) and from 8341 to 9321 (agitato-live). Mean stats moved from roughly Vo 200 / Da 450 / Vi 2300 to roughly Vo 1000 / Da 1050 / Vi 1290, and the Midterm pass rate went from about 80 % to 88 %. The Final is still passed in under 10 % of runs, so SS+ is still far off. Full tables and ablations: [docs/architecture.md § Produce emulator results](../docs/architecture.md#produce-emulator-results).

### Loadout search (support cards + memories)

Support cards and memories are chosen by the emulator, not by rules of thumb. `produce_sim --search-loadout` reads the player's scraped inventory (`<data dir>/inventory/supports.json` and `memories.json`), keeps only the cards and memories that fit the idol's plan (センス for 葛城リーリヤ【Agitato】) or are plan-neutral, and builds each formation from masterdata: every support card's skills at its real level (starting stats, parameter bonus, SP lesson rates, the stat gains on lessons, 授業, おでかけ, 相談 and card events, its support events with their cards and P-items), and each memory's skill card (upgraded or customised) and abilities. It then fills the 5 own support slots and 4 memory slots by racing candidates on the same simulated runs and keeps a swap only when it measurably helps. The result is a JSON report for preset slot 20 with the expected 評価値 and the gain over the old preset, plus a table of how often the produce offers each card by itself: a memory slot is worth spending on a card the produce rarely offers. On a test inventory the chosen formation scored about +1100 評価値 over the old `agitato-live` guess. Details: [docs/architecture.md § Produce loadouts](../docs/architecture.md#produce-loadouts).

## Hard safety guardrails (`gk-produce` / `produce_guard.py`)

Because Produce spends real AP and sits one misclick away from irreversible account actions, **every** screen and tap passes through the shared Rust guardrail engine in **`crates/gk-produce/src/guard.rs`** (exposed via `gk_py` behind the thin `server/gk/agent/produce_guard.py` facade so desktop automation and future Android companion advisors share one rule set):

| Always blocked (`GuardBlocked` → immediate abort) | Explicitly permitted |
|---|---|
| Paid currency / jewel (ジュエル / 石) spends | Verified in-produce **相談** / **特別指導** actions using **Pポイント** (including `交換確認`, `相談終了確認`, and in-produce `強化`/`削除` card pickers) |
| AP回復 / APドリンク / stamina-refill dialogs | Normal produce navigation, card/drink picks, lessons, exams, and `プロデュース再開` |
| Real-money / shop purchases & パス購入 | Bare Home screen passive chrome (while taps touching `ショップ`/`ガシャ`/`ガチャ`/`パス`/`ジュエル`/`購入` remain hard-blocked) |
| ガシャ pulls | — |
| メモリー削除 / 変換 & サポート変換 | — |
| おまかせ編成 overwrites & 獲得量上昇アイテム ticks | — |
| Blind confirms (`はい` / `OK` / `決定`) on unexpected or caution popups | — |

If `check_tap` or `classify_danger` triggers, it raises `GuardBlocked` with the matched text, danger category, and reason, records a structured entry in the run's **Guard Audit** log, and cleanly aborts the procedure before any tap is sent to the game.
