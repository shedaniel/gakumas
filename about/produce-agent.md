# Produce Agent (定期公演『初』 レジェンド)

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Actions](../docs/architecture.md#actions), [docs/roadmap.md § M4](../docs/roadmap.md#m4--autonomous-定期公演初-レジェンド-produce-runs-in-flight).*

While アイドルへの道 tests pure battle play, **プロデュース (Produce)** is the full campaign: 18 weeks of scheduling lessons, managing stamina, building a 20–30 card deck, buying or deleting cards in 相談, holding and drinking P drinks, and clearing 中間 (Week 10) and 最終 exams—all while spending real AP.

The M4 produce agent targets **定期公演『初』 レジェンド (LEGEND)** exclusively (18 weeks, Vo/Da/Vi stat cap 3000, レジェンドレッスン / 特別指導; Regular, Pro, and Master are skipped).

## State-machine controller (`produce.py`)

`server/gk/agent/produce.py` implements the screen classifier, HUD/offer parsers, and produce loop exposed as two console procedures:

- **`produce-scout` (read-only, zero taps):** Inspects whatever produce screen is currently visible—identifying the screen type, running the safety guard, parsing weekly stats/stamina/P-points or card/drink offers, and printing `produce_pick`'s recommendation.
- **`produce-play` (guarded loop, `dry_run=1` by default):** Steps through a `初` レジェンド run (accepting optional `idol` and `plan` overrides: `センス` / `ロジック` / `アノマリー`). In dry-run mode it logs every planned decision and tap without clicking; with `dry_run=0`, it executes guarded taps and writes structured `.json` snapshots and `.jsonl` step streams to `data/produce/runs/` for the `#/produce` console view.

The controller classifies 12 produce screen states (`danger`, `lesson_or_exam`, `result`, `upgrade_pick`, `delete_pick`, `consult`, `card_pick`, `drink_pick`, `week_schedule`, `scenario_select`, `lobby`, `event_choice`) and fuzzy-matches every offered card and P drink against the compiled master databases (`cards.json`, `drinks.json`).

When a lesson or exam begins, `produce.py` hands control directly to `road.play_battle`—passing the current P-drink slots, lesson targets (`is_lesson`, `clear_score`, `perfect_score`), structured masterdata (`battle_spec`), and the safety guard. For lessons, clearly read HUD `CLEARまで`/`PERFECTまで` values take precedence while any missed threshold or turn count falls back to exact masterdata (`produce_master.lesson_spec`). For Week 10 midterm and Week 18 final exams, `produce_master.exam_spec` supplies exact turn counts, Vo/Da/Vi criterion weights, piecewise score curves, and rival rank targets. During battle, if the Rust solver chooses a P drink, the loop taps the bottom-left drink slot, confirms `使う` through the guard, and applies the drink without advancing the turn. When the lesson or exam finishes (including early exits on `PERFECT`), remaining stamina and drinks sync straight back into `ProduceState`.

## Static masterdata integration (`gk-produce` / `produce_master.py`)

Live **定期公演『初』 レジェンド** runs query compiled static tables from `$GK_DATA/master/produce_hajime_legend.json` via the shared portable Rust crate **`crates/gk-produce`** (`master.rs`, exposed through the thin `server/gk/exam/produce_master.py` facade, falling back gracefully when the file is absent):

- **Idol plan & stat bias:** When an idol name is provided (or detected on the setup wizard's idol screen), `produce.py` and `produce_pick.py` automatically resolve the idol's plan (`センス`/`ロジック`/`アノマリー`), specialty, and Vo/Da/Vi target weights instead of assuming `センス` with uniform weights.
- **Event choices (`おでかけ` / `授業`):** `gk-produce` (`event_choice_effects`, `score_event_choice`, `rank_event_choices`) matches choice text and visible preview tooltips against structured masterdata, favoring stamina recovery when HP is low, free stat gains aligned with the idol's bias and 3000-cap headroom when healthy, and open P-drink/card rewards while avoiding heavy HP loss or trouble cards.
- **Consult (`相談`) & weekly schedule:** Missing OCR prices in 相談 fall back to exact `consult_cost` tables (upgrade/delete scaling and card/drink rarity prices), while live `相談` tracks selected items (`交換する` → `交換確認` → `交換`), skips `交換済`/dimmed slots and detail modals (`スキルカード詳細` → `閉じる`), handles in-produce `強化`/`削除` card pickers and `特別指導`, and exits cleanly via `終了` → `相談終了確認` (`決定`). `recommend_week_action` uses `week_schedule` and the 3000 stat cap to track weeks until W10 midterm / W18 final and avoid wasting lessons on capped stats. Live calibration has been verified end-to-end through Week 10 中間試験 (1st place, 19,601 Pt).

## Coupled-deal Rust decision scoring (`gk-produce` / `produce_pick.py`)

Every week in Produce asks deck-building questions: *Which of these 3 cards (or skip) makes my deck strongest? Which card should I upgrade or delete? Which P drink is worth holding? Should I take a Vo/Da/Vi lesson, 相談, おでかけ, or 休む?*

All of this domain logic lives in **`crates/gk-produce`** (`pick.rs`, with zero Python dependencies so desktop PyO3 and future Android companion advisors share one core) behind the thin `server/gk/exam/produce_pick.py` facade:

- **`eval_deck`, `rank_card_picks`, `rank_upgrades`, `rank_deletions`, `rank_drink_picks`:** Evaluates every candidate deck or P-drink change in a single multi-threaded Rust call on **coupled deals** with `q_v2.npz` (`DistillModel`) support and zero per-candidate Python round-trips. Shared cards keep their relative draw order across every reshuffle, collapsing variance across adds, removes, upgrades, and drink swaps.
- **Fast enough for live play:** A 32-deal decision on a 20-card deck completes in **~24–54 ms** in Rust (including P-drink-aware rollouts, cutting drink-pick latency by >40% over the old per-deal Python loop), returning ranked scores and marginal deltas that are logged directly into the produce trace.
- **`recommend_week_action`:** Scores weekly schedule choices (Vo/Da/Vi/Legend lessons, おいこみ, 授業, 相談, 活動支給, おでかけ, 休む) in Rust against remaining weeks, stamina reserves, upcoming W10 midterm / W18 final exams, idol stat weights, and the 3000 stat cap.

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
