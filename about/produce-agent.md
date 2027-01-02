# Produce Agent (定期公演『初』 レジェンド)

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Actions](../docs/architecture.md#actions), [docs/roadmap.md § M4](../docs/roadmap.md#m4--autonomous-定期公演初-レジェンド-produce-runs-in-flight).*

While アイドルへの道 tests pure battle play, **プロデュース (Produce)** is the full campaign: 18 weeks of scheduling lessons, managing stamina, building a 20–30 card deck, buying or deleting cards in 相談, holding and drinking P drinks, and clearing 中間 (Week 10) and 最終 exams—all while spending real AP.

The M4 produce agent targets **定期公演『初』 レジェンド (LEGEND)** exclusively (18 weeks, Vo/Da/Vi stat cap 3000, レジェンドレッスン / 特別指導; Regular, Pro, and Master are skipped).

The [stop watcher](../tools/agent/watch_produce_stop.py) reports the last screen, week and reason when a controller stops. It can also report failures before the first save. It is read-only. A quiet alert means progress has paused long enough to check the controller. It does not establish that the run failed.

Read the [Agitato Legend run review](produce-retrospective.md) for the 15,893 result, [late deck analysis](produce-deck-review.md), [timing breakdown](produce-timing-review.md) and [a comparison with two SSS+ players](hajime-legend-comparison.md).

The agent aims to compare the moves available now and find stronger plays, including ones people miss. High-scoring human runs give us ideas to test. Some choices still follow fixed rules, such as which challenge items to equip. The [decision policy](../docs/decision-policy.md) explains where those rules matter and how to test alternatives on the same starting conditions.

## When a decision stalls

When borrowing a friend's support, the controller can scroll past a page of duplicates and refresh the list if it stops moving. It checks the color of プラン適正 before enabling it. A white tick appears even when the filter is off. Substitutes still require explicit permission. See [Wave 76D](../docs/waves/wave-76d.md).

After confirming the rental, the controller can [reread the support screen up to four times](../docs/waves/wave-76i.md). It waits if 次へ is dim. If the label is missing, it can read the orange button separately. It stops if it still cannot verify the button.

A reward can appear under a temporary item message. When the card titles match the confirmed pick and the deck gained one copy, the controller dismisses the card without adding it again. On resume, a drink reveal that conflicts with the recorded receive action stops the run for review.

The controller can reread an uncertain screen and check it against what it already knows. For some decisions it can take a conservative option, such as leaving a shop without buying. It records each such choice and allows up to six across a campaign, including resumes. If it still cannot verify a target, it stops and saves a local replay when possible. A guard refusal still stops input. See the [recovery guide](../docs/setup.md#verify-produce-recovery-offline) for offline checks.
## Comparing the two Kotone cards

In the [Wave 76B simulation](../docs/waves/wave-76b.md), 世界一可愛い私 with 白線's
memories and rental やっと見つけたぞ！ averaged 16,249 points and passed 54 of
64 Finals. The updated ガラクタロード setup passed 40. The rental change
alone had a smaller, less certain effect than the choice of Kotone card.

## Farming a memory card

In normal play, you can [give missing cards a bonus](../docs/setup.md#optional-memory-targets-and-kotone-replay)
when comparing the two generated memories. A bonus for an upgraded card applies
only to that version. Remove targets after a hit if the inventory scan is stale.
In the run summary, `rerolled` tells you whether the agent generated a second
memory. Check `picked` to see which one it kept. `before` means the original
memory and `after` means the second one.

The experimental farm mode lets you name cards you want to see on Memory A.
A plain name accepts either version. Add `+` to seek the upgrade. A base copy
then remains a step toward the goal, and the agent favors a legal upgrade.
When the weekly forecast suggests the exams are safe, it favors missing targets,
skips optional off-target cards and can leave the shop early. If the forecast is
uncertain, it compares the available choices. It keeps Memory A and allows only
a verified free final retry. A target in the pool does not guarantee a hit.

Normal play remains the default. See the [policy example](../docs/architecture.md#memory-farm-mode)
and [offline checks](../docs/setup.md#offline-memory-farm-checks). Live run duration and
memory hit rate remain unmeasured.

## Recent steps

The desktop controller now reads the deck in overlapping six-notch steps. It can finish as soon as the card total and each pile agree. If evidence is incomplete, it can still rewind and retry. The [offline timing report](../docs/setup.md#measure-produce-controller-latency-offline) breaks down loading, dialogue skips, reward screens and other decisions across completed runs.

Live → Produce groups repeated screen checks into one Wait row with the step range, number of reads and local times. For an older log, “Between Schedule and Reward” identifies the two screens seen around a gap. The screen during the gap remains uncertain. Actions marked Plan may still be pending. Open the saved Produce timeline for every individual read.

### Reading final evaluation estimates

**The 95% confidence interval measures uncertainty in the simulated average.** An individual run can finish well outside it. The 10th and 90th percentiles show where the middle 80% of the sampled outcomes fell.

The [Produce chart](gateway-and-console.md) marks the grade of the mean and every grade its interval reaches. For example, a mean of 17,950 is SS. An interval of 17,900–18,000 reaches SS+ exactly. These labels describe final 評価値 and give no probability of earning a grade.

After Week 10, supported card, training, drink and shop comparisons combine the actual midterm score and placement with projected stats, a simulated final and its placement. Missing midterm results and too few deals leave the estimate blank. Weekly schedule priorities use their own scale.

**An offline experiment ranks choices by expected final evaluation.** It counts placement awards and the room left before each stat reaches its cap. In [five archived menus](../docs/setup.md#compare-post-midterm-evaluation-ranking), we repeated each choice 16 times and tested the two methods on fresh draws. The first week 13 shop shortlist gained 48 evaluation points on average, with a 95% interval from 6 to 90. The second gained 14 ± 44 and the week 15 reward gained 25 ± 76. At week 16 and the first week 17 training menu both methods always chose alike.

These comparisons use the available balance, a reconstructed drink inventory for the rewards and one copy of the week 15 card. They cover one campaign, and only the first estimate excludes zero before accounting for multiple comparisons. They leave later spending and new rewards open. Live choices remain unchanged.

**The weekly forecast graph tracks live-ops final 評価値 across the run.** Open Produce on the Live page if the sidebar is collapsed; the same graph appears in saved Produce. Since Wave 69A, there is no separate web-only background predictor—Weeks 1–17 read directly from the winning `produce_terminal` decision (using its already-simulated `grades` for the middle-80% `p10`–`p90` shaded band) and Week 18 reads from `produce_final_retry`. Gaps mean a week had no scored decision; the final blue diamond is the observed grade. Legacy pre-Wave-69A runs fall back to their saved weekly series when no live-ops records exist.

## State-machine controller (`produce.py` + `gk-produce::screen`)

An interrupted exam can resume from its latest checkpoint. The controller verifies which exam is active from the turn schedule and rechecks the current hand, HP and score before play. It can wait through brief animation changes that obscure the turn counter. If a crowded hand hides an upgrade, the agent checks the title on the card preview and compares the options again before playing. An upgrade seen only during battle stays out of the permanent deck. A partial hand prevents using a drink. If the read stays incomplete, the controller can reassess the other actions without spending that drink.

In lessons and exams the controller watches the face of the SKIP button to decide when to read the hand again. If a shield value looks like it lost a digit, the controller checks two enlarged views of the shield on a new frame. A real decrease or an unresolved disagreement still triggers a status check. See the [offline replay](../docs/waves/wave-75h.md).

In a Produce exam, three or more shield digits can extend beyond the badge. The agent checks the full number and compares the displayed turn count on both sides of the status check. Bonus turns can have their own countdown. If the numbers disagree, the agent watches for a stable hand before deciding again. [Wave 76N](../docs/waves/wave-76n.md) documents the final exam that exposed both issues.

On a bonus turn, the agent checks the exam title and score multipliers against the saved run and replays the recorded actions to confirm the longer schedule. It can recover a misread shield when replay without earlier shield readings matches the fresh displays. If the evidence disagrees, the run stays paused.

An interrupted lesson can resume from the latest matching stopped run. The agent carries over the week and lesson choice, checks the SP symbol and computes the total target from the lesson rules and equipped Challenge items. It reads the hand and remaining drinks again before choosing a play. It can reuse the starting deck when the current hand, turn, HP, shield and score agree with the saved battle. If a selected card blends into the background, the controller checks its name and SELECT label together.

**Week 17 has room for one visit.** The desktop now distinguishes the shop from special training. It estimates how affordable upgrades, deletions or customizations would affect the final exam using the tracked deck and inventory. It also checks rest when available. The shop shelf stays unknown. In the [offline check](../docs/setup.md#desktop-week-17-offline), 80 P favored training. A deck with no upgraded cards favored the shop at 100 P. Raising the service price to 125 P erased that advantage. With 445 P and the 17 saved cards, training led on two independent sets of 64 deals. The preferred customizations changed. The archive missed at least eight cards and only a later capture lists the drinks. These examples cannot establish the best historical move. Automatic choice between venues remains opt-in. A close result, missing title or conflicting selection leaves the schedule untouched. Once confirmed, the same week cannot trigger a second visit in that session.

On the recorded Week 17 menu, the 128-deal comparison favored adding パラメータ+6 to 楽観的+ for 70P. The estimated gains were 6,839 final exam points for the added effect, 2,287 for another turn of 好調 and 1,010 for another point of 集中. The controller checks the selected copy and displayed prices again before requesting payment review. These estimates depend on the tracked deck and simulator.

The payment guard recognizes the complete 70P 楽観的+ receipt with the added six-point effect. The card choice still comes from the calculation. Consent to spend cannot be inferred from the orange button, price or character alone. Unrecognized receipt layouts and conflicting balances pause the controller.

When a weekly choice glows, its title can disappear from OCR. The agent confirms the choice from its visible schedule label or the framed picture above SELECT. If the picture is ambiguous it waits for another read. The 授業 explanation stays part of the schedule even when the title and SELECT both disappear.

The controller checks for danger and recognizes receipts before it asks a [screen planner](../server/gk/agent/handlers/) what to do. Separate planners handle event choices, weekly schedules and reward popups. They can recommend a tap or ask the controller to wait. The controller still verifies any tap against the current screen.

Pure produce screen classification and OCR-box parsing live in **`crates/gk-produce/src/screen.rs`** (zero Python dependencies, exposed via `gk_py`), while `server/gk/agent/produce.py` is a thin desktop tap-planning and control-loop shell exposed as two console procedures:

- **`produce-scout` (read-only, zero taps):** Inspects whatever produce screen is currently visible—classifying it in Rust across all 18 canonical screen states, running the Rust safety guard, parsing weekly stats/stamina/P-points or card/drink/consult/event/result views, and printing `produce_pick`'s recommendation.
- **`produce-play` (guarded loop, `dry_run=1` by default):** Steps through a `初` レジェンド run (accepting optional `idol`, `plan` overrides `センス` / `ロジック` / `アノマリー`, and `memory` mode `reroll` [default] / `finish` / `pause`). In dry-run mode it logs every planned decision and tap without clicking; with `dry_run=0`, it executes guarded taps with fast action-aware settle pacing (`0.15s` dialogue advance, `0.18s` lightweight taps/1st-tap previews, `0.45s` heavier transitions; pre-tap ring delay configurable via `GK_TAP_RING_DELAY`, default `0.05s`), skips safe in-produce HUD transition animations via guarded upper-center taps (`(0.50, 0.28)`, capped at 6 consecutive taps and never firing on loading/network/post-produce/danger/dialog/data-update frames), tracks normalized screen-content fingerprints across sequential `TAPで次へ` / `次へ` post-result cards so distinct summary cards never trigger false 1-step loop exits, and writes compact atomic `.json` snapshots and `.jsonl` step streams to `data/produce/runs/` for the `#/produce` console view. Sampled produce evidence encodes `JPEG q=95` by default (`GK_PRODUCE_EVIDENCE_FORMAT=auto|jpeg|png`; `full` mode stays lossless `PNG-c0` under `auto`) with line-buffered `events.jsonl`. When a run reaches the post-produce memory flow, `memory=reroll` (default) auto-chains `produce-memory` (`再生成` + automated comparison + verified return to Home), `memory=finish` keeps Memory A back to Home without rerolling, and `memory=pause` stops immediately with `status="memory_pending"` instead of burning retries. `actions.py` `home` also recovers cleanly from `データ更新` server pushes via `タイトルへ`.
- **`produce-memory` (`mode=reroll|choose|auto|finish`, `pick=current|auto|before|after`):** Guarded post-produce memory finish (`server/gk/agent/memory_finish.py`). Uses anchor-derived geometry (no fixed vertical bands) to pick a photo cell from detected `自動撮影` grid anchors, recovers cleanly across `日付変更` resets via `home()` + `プロデュース中`, saves Memory A (`/tmp/memory_a.{jpg,json}` + scrolled abilities + `ステージ` tab), checks the `再生成` modal strictly against `ジュエル` / real-money / AP / `メモリー破棄` / deletion before spending a `メモリー再生成チケット` / `マニー` / `無料` allowance (in auto-chain mode, safely skipping reroll and keeping Memory A back to Home if `再生成` is dimmed, `0` remaining, or would spend `ジュエル`), captures Memory B including its `ステージ` tab on the `獲得するメモリーを選択してください` carousel without tapping `決定`, evaluates Memory A vs Memory B deterministically (**Produce EV first**: produce skill card rarity/upgrade/phase, `初期Pポイント+`, stat/SP bonuses, battle triggers, and rainbow/gold/silver ability tiers; **Idol Road `ステージ` tiebreaker** when Produce EV is within `±120` noise: upgraded `+`, customized, and rare non-`inferred` stage skill cards plus stage stats/power), then confirms the winner and verifies plain `プロデュース` on Home.

`gk-produce::screen` classifies all **18 produce screen states** (`danger`, `lobby`, `scenario_select`, `setup_wizard`, `setup_modal`, `popup_reward`, `week_schedule`, `card_pick`, `drink_pick`, `consult`, `upgrade_pick`, `delete_pick`, `change_pick`, `event_choice`, `lesson_or_exam`, `exam_ranking`, `result`, `unknown`) and fuzzy-matches offered cards, P drinks, and P items against the compiled master databases (`cards.json`, `drinks.json`, `items.json`) using a shared Rust `ScreenCatalog`.

The agent waits through lesson downloads without tapping. If a loading screen or an unfamiliar scene persists, the console shows which wait limit was reached and the last screen text the agent read.

The agent checks the lesson intro for the normal or SP target and the PERFECT limit increase. If it misses that display, it uses the lesson calendar and the Challenge items it saw equipped. After a download interrupts a confirmed lesson, a matching restart can recover that choice. The agent reads the SKIP button on screen before ending a turn.

Live Battle and saved Produce decisions show the estimated exam value of each drink and how likely a later reward is to replace it. Before using one, the agent checks the turn, hand, inventory and name on the confirmation screen again. A missing bottle or name prompts a new decision. If the drink requires [choosing from draw or discard](agitato-activation.md#offline-and-live-targeting), the agent stops before touching the bottle until the picker has been verified.

When a lesson or exam begins, `produce.py` hands control directly to `road.play_battle`—passing the current P-drink slots, lesson targets (`is_lesson`, `clear_score`, `perfect_score` via Rust `parse_battle_hud`), structured masterdata (`battle_spec`), and the safety guard. For lessons, clearly read HUD `CLEARまで`/`PERFECTまで` values take precedence while any missed threshold or turn count falls back to exact masterdata (`produce_master.lesson_spec`). For Week 10 midterm and Week 18 final exams, `produce_master.exam_spec` supplies exact turn counts, Vo/Da/Vi criterion weights, piecewise score curves, and rival rank targets. For a supported P drink, the loop locates the bottle on the current screen, confirms `使う` through the guard and applies the drink without advancing the turn. When the lesson or exam finishes (including early exits on `PERFECT`), remaining stamina, drinks, deck cards, and P items sync straight back into `ProduceState`.

Live **定期公演『初』 レジェンド** progress (Runs #1–#43 across 14 idols, `0` guardrail violations; full table in [docs/runs/README.md](../docs/runs/README.md)):
- **All-Time Overall Record (`葛城リーリヤ【Agitato】`, `センス 好調`, Run #22):** **`SSS+` — `評価値 23,070`** (first `SSS+` ever; Midterm 1st `99,312 Pt`, Final 1st `617,667 Pt` on Attempt 1 with `0` retries, post-Final stats `5,469`) on the `0017 + 0093` LB4 `loadout_agitato.json`.
- **Per-Idol Records:** **`SSS` — `評価値 21,450`** on `氷渡香名江【メタモルフォーゼ】` (`センス 集中`, Run #29, Midterm 1st `52,785 Pt`, Final 1st `457,267 Pt`), **`SS+` — `評価値 19,064`** on `藤田ことね【ガラクタロード】` (`ロジック やる気`, Run #41, Midterm 1st `57,883 Pt`, Final 2nd `366,711 Pt`, `0` retries), **`SS+` / `18,960`** on `葛城リーリヤ【白線】` (`ロジック 好印象`, Run #12, Arm H2 `loadout_hakusen.json`; plus **`5,208` post-Final stat PB** and **`72.5m` active** in Run #42), **`SS` / `17,640`** on `藤田ことね【世界一可愛い私】` (`ロジック 好印象`, Run #40 — first **1-segment `100%` active** run in `1h 12m` IRL / `Battle 23.3m`), and **`SS` / `16,977`** on `花海佑芽【The Rolling Riceball】` (`ロジック やる気`, Run #15).
- **Speed records & Waves 64–77 controller/search upgrades:**
  - **Speed records:** **`59.1m` active** (Runs #36–#37, `memory=finish`), **`71.7m` active / `1h 12m` IRL (1 seg, `100%` active)** and **`Battle 23.3m`** in Run #40, **`72.5m` active** on `白線` (Run #42), and **`Think 16.4m–16.8m`** on full-reroll runs.
  - **Faster Think with zero regret:** Early-campaign `semifast`/`fast` adaptive budgets (Wave 64A-2), schedule-driven pre-exam no-op rest & deterministic single-solve W17 `特別指導` (Wave 64C), and **lossless terminal option deduplication** in `terminal.py` (Wave 69B — deduplicating identical drink multisets, duplicate card offers, and label-only event duplicates while failing closed on active `DrinkGet` triggers, cutting deduplicated states by `-36.7%` options / `1.17×` faster with `+0.0000` Eval delta).
  - **Live-ops battle & HUD hardening (Waves 64–67):** Core-ROI `pixel_stable` battle settle and faster `read_hud`/`read_piles`/`read_statuses` polling (Waves 64A-4, 66A-1), `rental_picker` 3× refresh + inertia-retry + `step2_support` verification gate (Waves 65A–66B, 67G), merged-stat & clipped-stamina `week_schedule` HUD recovery (Waves 67F, 67H, 67J, 67L, 67R), `特別指導` receipt/OCR hardening (Waves 64F, 65D, 65E, 67M, 67S), `final_retry` currency-context guard (Wave 67N), and guarded post-final landscape MV skip (Wave 67T).

## Replaying interruptions

The [offline checks](../docs/setup.md#replay-produce-scene-sequences-offline) replay saved screens and record which controls the agent would actually use. The Week 13 reward check still opens the box once and closes the detail panel once when the screen fades and the close label arrives late. A full drink inventory can still stall after four unreadable choices. A separate Week 13 replay checks that a stray © before the item name still leads to the same reward and that a new purchase prompt blocks further action. At the final ranking, a fresh copy of the same result can trigger a second **次へ** before the retry prompt arrives. The replay flags that extra action. A changed prompt asking for jewels stops the controller. These checks cover selected moments from saved runs and send no game input.

## What 未対応 means in a battle

The badge lists card lines and stage rules the battle engine could not interpret. A Challenge item can have a map trigger and an exam bonus. For Agitato, はつぼし手鏡（紫） gives one Focus per class up to three. 初星名刺ケース（橙） gives one Focus and 3% more score per three new cards up to five times. Lessons get neither exam bonus. On an exam replay the agent starts with the earned amounts. A live status reading replaces the estimate, so a resume cannot add it again.

On December 12 the midterm started at 7 Focus and 12%, the final at 13 Focus and 15%. Both matched the live model despite the warnings. The agent had lost campaign counts on restart and mistaken the midterm for a final. It now checks the schedule before loading exam events and recovers recent matching counts on a direct return. A saved exam without acquisition history can still show the warning. The Lab catalogue also lacks run-specific counts.

## OCR names snap to masterdata (`gk-produce::resolve` / `gk/exam/resolve.py`)

OCR misreads names (`王子様隠しかほちや` for `王子様隠しかぼちゃ`) and sometimes reads an item's description line as if it were a name (`名前に「基本」を含むスドを除`). Those strings used to land in the P-item list, failed to match anything in the engine, and showed as `未対応`. Now every name the agent reads is treated as a search query against the game's master data: it always snaps to the closest real card, P item, P drink or idol, using the name, the description text, and filters for plan, rarity and `+`. The agent keeps the canonical name and id plus a confidence score. When the confidence is low, the agent reads the P-item tab once more. If the read is still bad, the agent logs it and snaps it anyway. Description lines and duplicates are dropped, and battle P items use the master description instead of the OCR text. Items that only act on the produce map (such as `王子様隠しかぼちゃ` and `仲良しアルバム`) stay in the produce state but are left out of battles, so they are no longer counted as `未対応`. Each card, item and drink has one spelling everywhere in the produce state: the master name (with its full-width `！`, `？`, `＆`), so the deck, the 強化 / 削除 pickers and the battle all agree; old OCR spellings in the rule DB (`POW!`, `步`) are marked as aliases of the master name they stand for. The plan only narrows a match when it is known from the idol, and even then it only breaks near-ties: a strong name match from another plan wins. Items that also act at the start of an exam (`N.I.Aパンフ`, `強化バンド`) stay in the battle. The safety guard still reads the raw screen text. Details: [docs/architecture.md § OCR names resolve to masterdata](../docs/architecture.md#ocr-names-resolve-to-masterdata).

## Static masterdata integration (`gk-produce` / `produce_master.py`)

Live **定期公演『初』 レジェンド** runs query compiled static tables from `$GK_DATA/master/produce_hajime_legend.json` via the shared portable Rust crate **`crates/gk-produce`** (`master.rs`, exposed through the thin `server/gk/exam/produce_master.py` facade, falling back gracefully when the file is absent):

- **Idol plan & stat bias:** When an idol name is provided (or detected on the setup wizard's idol screen), `produce.py` and `produce_pick.py` automatically resolve the idol's plan (`センス`/`ロジック`/`アノマリー`), specialty, and Vo/Da/Vi target weights instead of assuming `センス` with uniform weights.
- **Event choices (おでかけ and 授業).** The same dialogue can offer different rewards on different runs. On supported menus the agent previews enabled answers, compares their effects and checks the selected answer again before committing. An unreadable effect stays unscored and can pause the run. The [Decisions panel](gateway-and-console.md#reading-a-produce-decision) shows priorities that account for useful stat growth, card type, stamina, P points and the risk of adding 眠気. The [week 15 example](../docs/display.md#week-15-class-dialogue) distinguishes the observed reward from two inferred alternatives.
- **Consult (`相談`), `特別指導`, & weekly schedule:** Missing OCR prices in 相談 fall back to exact `consult_cost` tables (upgrade/delete scaling and card/drink rarity prices), while live `相談` tracks selected items (`交換する` → `交換確認` → `交換`), skips `交換済`/dimmed slots and detail modals (`スキルカード詳細` → `閉じる`), handles in-produce `強化`/`削除`/`チェンジ` card pickers (protecting unique SSR signatures and skipping trouble cards) and `特別指導` (evaluating `customs.master_customs()` + `rank_customs` against `upgrade_el`, picking positive-delta affordable options on the 3-option picker, confirming `カスタマイズ確認`, persisting applied customizations in `ProduceState.custom_cards`, and skipping dim/maxed slots up to 2 per visit), and exits cleanly via `終了` → `相談終了確認`/`特別指導終了確認` (`決定`/`終了する`). `recommend_week_action` uses `week_schedule` and the 3000 stat cap to track weeks until W10 midterm / W18 final and avoid wasting lessons on capped stats.

The weekly planner checks sudden stat jumps before choosing an activity. OCR can add an extra digit next to a stat icon on several consecutive frames. The agent rereads the number above its stat cap at several scales and waits if the evidence is still ambiguous. A verified reward and matching total can establish a large gain immediately. See [Wave 76K](../docs/waves/wave-76k.md).

During 特別指導, the confirmation panel can briefly overlap the card picker. The agent waits for it to settle, then checks the card, effects, price and remaining points on two fresh views before it can approve a payment. [Wave 76F](../docs/waves/wave-76f.md) shows the recorded example.

## Coupled-deal Rust decision scoring (`gk-produce` / `produce_pick.py`)

Every week in Produce asks deck-building questions: *Which of these 3 cards (or skip) makes my deck strongest? Which card should I upgrade or delete? Which P drink is worth holding? Should I take a Vo/Da/Vi lesson, 相談, おでかけ, or 休む?*

All of this domain logic lives in **`crates/gk-produce`** (`pick.rs`, with zero Python dependencies so desktop PyO3 and future Android companion advisors share one core) behind the thin `server/gk/exam/produce_pick.py` facade:

- **`eval_deck`, `rank_card_picks`, `rank_upgrades`, `rank_deletions`, `rank_drink_picks`:** Evaluates every candidate deck or P-drink change in a single multi-threaded Rust call on **coupled deals** using pure heuristic rollouts by default (with optional opt-in `DistillModel` support) and zero per-candidate Python round-trips. Shared cards keep their relative draw order across every reshuffle, collapsing variance across adds, removes, upgrades, and drink swaps.
- **Fast enough for live play:** A 32-deal decision on a 20-card deck completes in **~24–54 ms** in Rust (including P-drink-aware rollouts, cutting drink-pick latency by >40% over the old per-deal Python loop), returning ranked scores and marginal deltas that are logged directly into the produce trace.
- **`recommend_week_action`:** Scores weekly schedule choices (Vo/Da/Vi/Legend lessons, おいこみ, 授業, 相談, 活動支給, おでかけ, 休む) in Rust against remaining weeks, upcoming W10 midterm / W18 final exams, idol stat weights, and the 3000 stat cap. Stamina is priced, not floored: `marginal_hp_eval` estimates how much 評価値 one more HP is worth at this week (HP is scarce after the Midterm, where nothing heals it for free, and worthless in the Final), so resting or going out is worth the HP it restores and a lesson pays for the HP it costs. Which stat a lesson trains is chosen by the expected final 評価値: every stat point is worth 2.1 評価値 directly, plus what it adds to the exam scores through the game's multiplier formula (each exam's turn counts and 審査基準 criteria, with the penalty on every multiplier while a stat is under its criterion), the chance of passing and placing against the rivals, and which later lessons can still raise each stat. In the emulator this trains the top criterion stat (Vi for 葛城リーリヤ【Agitato】) hardest and carries the others past their criteria only where the remaining lessons can get them there.
- **Pass line with the rival boost:** The Challenge P-items make the exam rivals stronger each time they trigger (8 %, 15 % or 8 % each, up to +125 %). The agent counts the triggers it can see (cards taken, 授業 weeks), keeps the count in the run file, and raises the midterm pass line and the rival targets by the same factor the emulator uses (both share one piece of Rust code), so it no longer plays to a line that is too low.
- **Retries (`再挑戦`):** Final Exam retries are strictly guarded (`POLICY[RETRY-03]`): up to **one** verified non-jewel retry per produce (free daily retry `本日あと1回無料` or one existing `再挑戦チケット`) is approved whenever paired replacement forecasts are expectedly better (`lower_gain > 0` across all scenarios), regardless of whether the current score is below `SS+`, `SS+` (`18,000–19,999`), or `SSS` (`>= 20,000`), with no `SS+`/`SSS` retention floor veto. Unverified or jewel-spending retry prompts are always blocked by the safety guard.
- **Lesson decisions.** The agent compares playable cards, drinks and SKIP. Skipping restores up to 2 stamina but gives up the remaining plays this turn. When several options reach PERFECT with the same drink value left, it prefers more stamina after the +2 refund for each unused turn. If stamina ties, it prefers an earlier finish, then fewer card plays. For example, when 好印象 will finish the lesson at turn end, the agent can skip instead of spending a card.
- **When to drink.** The agent simulates the next exam with and without each drink. It estimates how much value would be lost by spending it now, allowing for stronger replacements from this and later scheduled lessons. A full bag and several rewards ahead can make a weak drink worth using. For example, if a drink takes a lesson from 100 to 120 against a 110 PERFECT target, it earns only 10 extra stat points. A drink worth 15 points at the next exam stays in the bag, while one likely to be replaced can help finish the lesson.
- **Exam decisions.** Midterm and final exams use the Legend 評価値 curve and pass line. Leftover HP and drinks have no score value there.

## Rerolling weak skill-card offers (`gk-produce` / `reroll.rs`)

After lessons and 活動支給 the game offers three skill cards with a `再抽選` button. The agent now decides between **taking the best card, skipping, or rerolling**. It values a reroll with the same deck rollouts it uses for picks: it rolls out the three current cards plus a sample of the cards that could be offered, and works out the average value of the best of a fresh three. It rerolls only when that beats the best current card by more than a small noise margin. When it holds just one reroll it also subtracts what that reroll would be worth on a later page, so the only one is not wasted on a mediocre offer; with two or more it spends freely but never more than one per page. The count is read from the `あとN回` label; if it cannot be read the agent assumes one reroll per run.

The reroll is never tapped blindly: a stricter guard allows it only on the plain offer screen with no currency, purchase or confirm text, so it can only spend the free per-run count. `GK_OFFER_REROLL=0` turns the feature off. The offline emulator does not model rerolls yet (it would have to resample the pool inside `sim.rs`, which is being reworked for loadouts); the A/B is deferred.

## Offline produce emulator (`produce_sim`)

`crates/gk-produce` also contains a full 18-week Legend produce emulator (`sim.rs`, command `produce_sim`). It plays whole runs offline (schedule, lessons, events, 相談, 特別指導, card and drink picks through the same decision code the live agent uses, and battles played by the Rust search), scores them with the exact Legend 評価値 (`rating.rs`), and runs ~6–8 runs a second. `--compare-hp-opt` plays the same seeds with the old schedule and with the HP-aware one and reports the paired difference; `--preset agitato-live` approximates a real support/memory loadout.

On 2026-12-12 (50 runs, 葛城リーリヤ【Agitato】) the HP-aware schedule raised the mean 評価値 from 7828 to 8867 (bare loadout) and from 8341 to 9321 (agitato-live). Mean stats moved from roughly Vo 200 / Da 450 / Vi 2300 to roughly Vo 1000 / Da 1050 / Vi 1290, and the Midterm pass rate went from about 80 % to 88 %. The Final is still passed in under 10 % of runs, so SS+ is still far off. Later the same day the emulator's exam rules were checked against the live run and fixed: exam multipliers were about a third too small, exam turn colours followed the wrong thing, the Challenge P-items' rival boost grows with each trigger (up to +125 %) instead of a flat +31 %, Legend lessons split part of their gain over all three stats, and exams were searched with only 16 rollouts per move. With those fixed the Midterm is passed in 98–100 % of runs (mean score 31–38k, humans aim for 40k), and the Final in 10–24 %. The Final is short on stats (about 3700 against the 4600–5000 humans reach) and on deck strength, which mostly comes from support cards and memories the emulator does not model yet. A later check against all nine live exam multiplier reads confirmed the multiplier formula. It also ruled out the plain master curve, which would drop the Final pass rate to 0–10 %. Later still, the weekly stat choice was rebuilt on the expected final 評価値 (above), and lessons stopped holding back HP they could not use (the search had missed PERFECT with HP to spare, so the agent almost never needed to rest). Together, over 400 paired runs on the newer offer model, the mean 評価値 rose by about 320 (default about 12550–12850 → 12830–13010, agitato-live about 13160–13230 → 13440–13880), and the Final pass rate rose from 25–44 % to 30–54 %. Full tables and ablations: [docs/architecture.md § Produce emulator results](../docs/architecture.md#produce-emulator-results).

### Which skill cards a produce offers

The emulator's card offers follow the game's master data where it says something and the live run logs where it does not. Lesson rewards, 活動支給 and the 相談 shelf offer any card of the idol's plan (and plan-neutral ones). 授業 and おでかけ offer cards of the family the player picks (好調 or 集中 for センス). One legend card is picked from the plan's five right after a passed midterm, never from lessons. The rarity mix (R 35 / SR 55 / SSR 10 %) and the 10 % chance that an offered card is already upgraded are fitted to 41 cards the live agent was shown, because the game's own reward tables are on its server. Before this, the emulator offered a 好調 idol mostly 好調 cards, so 魅惑のパフォーマンス and シュプレヒコール looked near-certain and memory choice undervalued them. With the guaranteed legend pick, 50 emulated runs pass the Final in 34–44 % instead of 22–28 %. Details: [docs/architecture.md § Skill-card offers](../docs/architecture.md#skill-card-offers).

### Loadout search (support cards + memories)

`produce_sim --search-loadout` checks the player’s inventory against the idol’s plan and proposes up to six formations of five owned supports and four memories. It weighs starting resources, growth, SP lesson chances and card effects. The shortlist favours センス and can overlook useful combinations. The emulator plays each proposal on the same simulated weeks, then compares the winner with a reference on fresh runs at full battle strength. The slot 20 report includes expected 評価値, pass rates and how often the produce offers each memory card on its own.

Use `--compare-formation` to compare against a saved team with the same rental on both sides. The default estimate uses 12 runs, so a single pass shifts the rate by about eight percentage points. Use `--final-runs 64` for a steadier estimate. The original `--slow-loadout` search tests individual cards and checks memory choices and swaps on fresh runs. On the 99-support, 177-memory inventory a smaller trial took 36 seconds on two workers. The fast pick and the earlier hand pick shared the level 60 もうすぐ本番ですね rental and each won three of six comparisons. That leaves the better choice unresolved. See [Loadout search](../docs/architecture.md#loadout-search) for assumptions and measurements.

### Writing slot 20 and the Challenge P-items

A new inventory scan can move a memory to a different number. Setup and simulation now find the same owned copy by its card, upgrade, timing, idol and abilities when saved. If two copies match or the intended copy is missing, setup stops. Older number-only teams cannot distinguish two cards of the same plan. Save a fresh search report before using those teams after a rescan.

On the way Home, the agent can close an お知らせ sheet that advertises a ガシャ. It uses only the separate 閉じる button along the bottom. If it sees a price or a confirmation prompt, it stops.

During setup, the controller looks for the scenario arrow, Legend switch and Next button on the current screen. It uses the preset number and the two buttons below the cards to find the grid and swipe across it. If a required control is missing or appears twice, the controller waits or stops. The [setup guide](../docs/architecture.md#slot-20-writer) explains how it verifies each gesture.

The live produce now sets up its own formation: preset slot 20 only, never the player's other 19. It reads the loadout search's winner (`<data dir>/produce/loadout.json`), checks every card and memory against the idol's plan (any wrong-plan pick stops the run before anything is tapped), and fills the five support slots and four memory slots with exactly those. The game shows no names on its card tiles, so the agent scans the picker once in grid order across all remaining targets (using self-calibrating wheel scrolling on DMM/x11 and card-art shortlisting to skip empty pages without weakening header verification), taps each candidate, verifies its header and abilities, and only confirms when it matches. It also equips three Challenge P-items on step 2, picked from what the player owns (for 葛城リーリヤ【Agitato】: メイクアップミラー, ポータブルスピーカー, ボイスレコーダー).

Why the Challenge P-items were never equipped before: the agent looked for them on the last setup screen, 「4. 開始確認」, where the game only shows them read-only. They are set on steps 1–3, and their list shows no item names until one is tapped. Finding none of what it expected, the agent started the produce anyway. The same check of the real screens found that step 3 (memories) was being skipped entirely and the memory picker was mistaken for the rental picker, which is how wrong-plan memories ended up equipped. A Legend produce now refuses to start while any Challenge slot is empty. Details: [docs/architecture.md § Slot 20 writer](../docs/architecture.md#slot-20-writer).

## Hard safety guardrails (`gk-produce` / `produce_guard.py`)

Because Produce spends real AP and sits one misclick away from irreversible account actions, **every** screen and tap passes through the shared Rust guardrail engine in **`crates/gk-produce-ui/src/guard.rs`** (exposed via `gk_py` behind the thin `server/gk/agent/produce_guard.py` facade so desktop automation and future Android companion advisors share one rule set):

Produce also checks whether the planned action fits the current phase and whether the detected control matches the tap. For example, a card effect that mentions acquiring a drink cannot act as a confirmation button. Returning Home cancels the previous phase's permissions.

This second check runs in **shadow mode** by default. Account danger still stops input. Other mismatches appear under `account_guard` in the tap audit so they can be reviewed before enforcement. The original guard remains mandatory. [Setup and offline checks](../docs/setup.md#7-check-it-works) cover both modes.

[Wave 76M](../docs/waves/wave-76m.md) checks reward names against the card, drink and item catalogues. It also checks the detected layout for rental scrolling and memory photos. If SKIP is dim, the controller looks for an active dialogue control. A past deletion receipt can be acknowledged, while the deletion control itself stays denied by AccountGuard.

The [offline replay](../docs/waves/wave-75i.md) checks archived plans against the exact screen the controller saw. It lists an example for each kind of denial and counts missing evidence separately. This lets us investigate cases such as a selected answer or a passive reward message without interacting with the account.

On the first idol selection screen, OCR can merge several portrait badges into a string that starts with a yen sign. The [carousel check](../docs/waves/wave-76c.md) recognizes that pattern only between the training filter and Next. A clean price label, a dialog or a purchase cue still stops navigation.

OCR can also mistake the slash under a stat for a yen sign. The [stat cap check](../docs/waves/wave-76l.md) requires all three matching limits, the values above them and a verified class reward or weekly schedule. A price elsewhere or a purchase prompt still stops the run.

| Always blocked (`GuardBlocked` → immediate abort) | Explicitly permitted |
|---|---|
| Paid currency / jewel (ジュエル / 石) spends | Verified in-produce **相談** / **特別指導** actions using **Pポイント** (including `交換確認`, `相談終了確認`, and in-produce `強化`/`削除` card pickers) |
| AP回復 / APドリンク / stamina-refill dialogs | Normal produce navigation, card/drink picks, lessons, exams, and `プロデュース再開` |
| Real-money / shop purchases & パス購入 | Bare Home screen passive chrome (while taps touching `ショップ`/`ガシャ`/`ガチャ`/`パス`/`ジュエル`/`購入` remain hard-blocked) |
| Following a producer from a rental prompt | Cancel the prompt when the controller verifies the dialog and its cancel button |
| ガシャ pulls | — |
| メモリー削除 / 変換 & サポート変換 | — |
| おまかせ編成 overwrites & 獲得量上昇アイテム ticks | — |
| Blind confirms (`はい` / `OK` / `決定`) on unexpected or caution popups | — |

If `check_tap` or `classify_danger` triggers, it raises `GuardBlocked` with the matched text, danger category, and reason, records a structured entry in the run's **Guard Audit** log, and cleanly aborts the procedure before any tap is sent to the game.

The [offline replay suite](../docs/waves/wave-75a.md) checks saved screens with repeatable OCR mistakes. It verifies that a normal choice stays recognizable and that a risky action stays blocked. The separate friend-following command still requires an explicit producer ID.

### Checking offers and training choices

The card offer log preserves the deck seen by the evaluator. A reroll confirmation needs the same positive remaining count on both screens. In special training the controller checks the upgrade marks on the actual cards, skips shaded cards and keeps hidden cards in its evaluation. It compares affordable changes with keeping the current deck. Opening a card lets it check the effect and price before committing. If a choice is unreadable it looks again and pauses if the evidence stays unclear. Restarting cannot approve a pending purchase or exit.

Live controls need a current visual target. The agent waits when a transition has no visible skip button or when only the gift screen title is readable. On a stat reward it advances through the visible gain message. For an interrupted lesson, the saved stats plus at least two matching gains must agree with the totals before the controller resumes at that banner.

### Checking the screen before playing

The controller looks for the current battle controls and card edges. It checks a lifted card's title and selection marker before confirming it. A retry by drag requires a fresh reading of the card. If a popup cannot be matched to the expected choices, the controller stops. This can require intervention when a tooltip or button is obscured. Saved desktop screenshots cover the most common controls. Android and a complete live run still need verification with this change.

The weekly planner now keeps previously identified Challenge gear when a resumed inventory view shows only part of the list. Finding the third item can raise the lesson cap from +60 to +90. Duplicate names are counted once. A conflicting fourth name cannot add another bonus.

In 相談, the agent checks that a card belongs to the idol’s plan or is available to all plans before considering deletion. The preview must show the card it selected, including any upgrade. If the name changes or a confirmation appears without an earlier selection, the agent stops short of deletion.

### Parked W5 shop

The December 12 Agitato run was paused with 23/36 HP and 330 P. Linked observations recover 533 Vo, 260 Da and 589 Vi. Two class completions and six card acquisitions are estimates from the recorded actions. The 16-card list may include temporary 眠気 from the lesson. The offline review tried one, two and three copies. With 256 paired deals per case, removing 楽観的+ ranked first in each. This is a forecast for the next exam. No purchase or deletion was made. The [reopening checklist](../docs/setup.md#recheck-the-parked-agitato-w5-shop-offline) explains how to compare a restored shop with the saved evidence.

An explicit shop receipt can restore the parked shop’s recorded week, deck, drinks, stats and counters after two matching observations. It uses the exact idol card and checks both sides of the HP display, the P balance, offers and prices. A different card with the same title, a newer campaign or an unverified exchange stops the check. The archived W5 path passed an offline replay. A real reopening has not been tested.

### Checking what the shop actually changed

The shop raises upgrade and deletion prices separately after each paid service. A free upgrade or deletion changes the deck and leaves both prices alone. For example, after a 100 P upgrade and a free upgrade, the next paid upgrade still costs 125 P. The agent checks the card, price and balance before paying.

In Week 5 the shop recommended removing 楽観的+ and then showed ステージングの基本. In Week 13 it recommended removing 眠気 and showed タイミングの基本. Both deletions were canceled. A separate 100 P upgrade went to タイミングの基本. The intended card, 成功への道筋, received a free upgrade after the shop closed. The [offline replay](../docs/setup.md#replay-the-w5-and-w13-shop-decisions-offline) checks each decision, payment and reward separately so a later reward cannot hide an earlier wrong purchase.

### What the next run records

A guarded Produce now keeps a local timeline of accepted game observations, controller actions and selected screenshots. It checks the saved run by its exact file contents. In sampled mode early lessons cannot use up the screenshot allowance for the final weeks. The result and return Home have separate space. Private or unrecognized screens are omitted, and missing images stay missing. This lets us check whether an action actually led to a fresh response while keeping a distinction between sending an action and seeing it succeed. [Recording and verification](../docs/setup.md#capture-produce-evidence-offline-for-later-review).

For a closer review, [full recording](../docs/setup.md#preserve-decisions-for-repeated-offline-replay) saves the choices and the deck, stats, drinks, spending and training state after each checkpoint. It links the battle history and records which evidence went missing. Repeated offline reviews can then compare what the controller chose with what changed. The hidden game draw order remains unknown. A request to equip a support or use a drink is not proof that the game accepted it.

A busy recorder could finish saving the setup screenshot just after sending the screen reading, leaving the start check without proof of the AP cost. Full recording now allows more time for that same screenshot. A later, unrelated screenshot cannot substitute for it.

### Resuming the same Produce

Each restart keeps a link to the original campaign and the previous segment. Inventory, card copies, P points, rest uses and previous decisions stay available across interruptions. The controller checks the exact idol card and refuses an expired automatic match. A named checkpoint can reconnect the same campaign later. Pending purchases and ticket confirmations expire. During an interrupted battle the controller reads remaining drinks again.

The offline recovery check follows all 85 interruptions in the second Agitato run. It checks 73 saved stops, including the initial setup and the final result. For the other 12 starts, it verifies that the most recent checkpoint is still usable. There is no saved observation of what changed during those starts. The [recovery checks](../docs/setup.md#campaign-continuity-checks) also exercise 25 consecutive restarts and temporary upgrades. An interrupted battle retains the previous drink list for diagnosis while requiring a fresh read for play. Loading delays between picking a card and seeing the reward no longer count it a second time. These checks cover saved state. They cannot establish uninterrupted play.

Two early Week 7 saves used the original file format. Re-saving those files now preserves their missing history instead of making each look like a new campaign.

In the December 12 run, repeated interruptions had reset the remembered deck to nine cards by the midterm. A matched opening scan and one confirmed reward recovered the 17 slots seen in the exam. The scan establishes what was visible in battle. It cannot prove that each upgrade is permanent or recover every missing Challenge trigger.

A pending deletion expires if the next screen changes unexpectedly. The controller requires the exact card title inside the confirmation and checks any displayed debit against the balance and the game price. The saved Week 5 overlay mixed background cards with an unreadable confirmation button. It now stops safely before another input.

A battle interrupted in play needs its own verified lesson or exam restart. A partial item list after the restart keeps previously confirmed support effects, and a missing stat can use the last valid reading from the same campaign.

The midterm stopped when a fresh drink check lost the remaining-turn count. Two saved images still showed four turns and a five-card hand. When OCR misses the count, the controller checks the numeral shape on the current dial before deciding whether it can proceed.

### Why some exam turns took so long

At the December 12 midterm, turn 5 spent 43.63 of 50.64 seconds waiting for a stable screen. About 21.7 seconds came after checking the status list, with the same recorded values as before. The first play of turn 6 spent 21.31 of 27.49 seconds waiting, including 9.8 seconds after that check. The second reading lost the shield value. The logs cannot say which individual observations failed in between.

Six archived midterm frames showed how hand positions could jump. One three-card hand produced two visual strips and another produced four. Reading the center of each separately recognized title removed four of six extra full-screen reads in offline replay, reducing recognition requests from 18 to 14 while keeping the same order and names. Both crowded turn 7 images still needed full verification. The clipped first label hid its upgrade, so the lifted title remains essential. A complete match after a status check can also save one HUD read. The reduction in live seconds is still unmeasured.

On an interrupted exam, the controller can skip scrolling through every pile if the original scan was complete and the recorded plays explain the current hand, stats, drinks and pile membership. The December 12 turn 4 replay matched all six actions and the independently recorded counts of 3 in hand, 6 in the draw pile, 7 discarded and 4 removed. The original scan took 67 seconds from the card tab to closing the inventory. The offline test bypassed that scan. It used the recorded pre-play hand for both HUD samples and the saved screenshot for drink verification. Live time saved remains unmeasured. Turn 2 had a shield mismatch and turn 7 had an unexplained play, so both kept the normal scan.

### Post-midterm reward audit

The December 12 midterm finished first with 36,833 points. The saved deck gained 国民的アイドル+, シュプレヒコール+ and 至高のエンタメ+, followed by 天下無双. Week 12 independently verified 21 cards. Only 15 were R or better, leaving six more for the medal to activate. The old acquisition banner had duplicated the unique Legend card in controller history. Continuation now corrects that exact double receipt while preserving legitimate duplicates.

The 32-deal final forecast ranked 天下無双 at 27,525 and 最高傑作 at 27,217. A fresh 128-deal replay reversed them, at 26,721 and 28,549 respectively. The estimated advantage for 最高傑作 was 1,827 ± 2,488 points at 95% confidence. That leaves the choice unresolved. Both simulations use the deck and stats available during the offer, so these numbers are conditional forecasts rather than actual final scores.

The post-midterm reward sequence verifies each card and item on screen. The agent waits if an item tile cannot be identified. When a lesson score is still changing after a card play, it can re-evaluate the same hand without replaying the original move.

A Week 12 inventory restart lost the grid control. In offline replay the controller now waits through a missing tab, a missing count and a delayed layout switch, then confirms the new list without tapping again. It records the last readings if verification fails. The original 21-card opening took 82 seconds to prepare, including 41 seconds across 19 list pages. A later 22-card battle inventory included a generated card. The permanent count therefore cannot be used alone to skip opening scans.

A raised card can reveal an upgrade hidden in the hand. The Week 12 capture split the upgraded title around its badge. Lesson, exam and Road checks now handle a verified change after either the first selection or a missed-input retry. A changed card triggers a fresh decision and leaves the permanent collection alone.

At Week 13 the shop suggested removing 眠気 but the grid showed only 15 distinct candidates and omitted it. A second calculation downgraded several upgraded icons and substituted タイミングの基本. The payment guard stopped the transaction. The controller now keeps the calculated shop target fixed across these screens. With the actual 22 cards, 16 counted toward the medal. A 128-deal holdout could not distinguish the two cuts before activation. After five hypothetical R-or-better additions the medal excluded the basic cards automatically, making paid deletion of one redundant.

The shop forecast compares holding points with affordable purchases and deletions when a known card-count reward could activate. It shows how the result changes if the remaining lessons and classes add fewer cards than expected. It does not count unobserved rewards as guaranteed.

With the Week 13 deck, the medal required five more eligible cards. The remaining three scheduled rewards could bring the count only to 19. In an offline example with two offers costing 110 and 130 P, a budget of 230 P reached at most 20 cards. At 240 P both purchases and three eligible rewards reached 21. The forecast compares those cases without assuming every reward arrives. On the ranking screen, a delayed transition now leaves the controller waiting after one press of Next.

### Week 17 decision after correcting the Week 15 reward

The controller recorded 始まりの合図+ on confirmation and again on the receipt banner. Week 16 opened with 25 cards and only one copy. Adding トークタイム yielded 26 cards, including 20 R or better, one short of the medal. The inflated count had activated it in forecasts.

The 32-deal candidate selection and 64-deal evaluation reproduced the original result exactly. With the extra copy, special guidance led by 425 ± 81 standard error. After correction, consultation scored 12,318, special guidance 12,065 and rest 11,845. The 253-point lead had a standard error of 160. The model would have waited for more evidence. Its consultation forecast prices known services only, because the shelf was hidden. These are simulated evaluations, not achieved scores.

### Keeping the original purchase decision

The agent follows the chosen card and price across the shop, card picker and payment. It cancels a changed purchase where a clear cancel control is available. In special training it checks the actual result, the before and after P balance and the estimated benefit before spending. An interruption can restore the selected card from the previous run. The agent must verify the current offer again. A displayed cost on the preview does not prove the game has taken the points.

### More than one improvement on a training card

One improvement can leave the same card open for another level. The agent confirms the success message and compares the next options with keeping the improved card. Other copies stay unchanged. When the per-card limit is reached, it checks the list again for another eligible card. A new purchase still needs a recognized price and result.

When training leaves the last effect selected, the agent checks the existing upgrade, the next price, the resulting card and the remaining points again. It samples more deals when deciding whether a further level is worthwhile, since the score difference can be small.

The payment check reads actual prices and level limits from the card catalog. For example, 静かな意志+ offers 好調 at 40 P and then 70 P, raising three turns to four and then six. The tests also exercise 存在感+ at 40 P. These are simulated second-card dialogs. The agent still needs to see the actual price, resulting effects and balance change on the selected card.

When an effect removes a card’s cost, the game may show a zero on the artwork and omit the old cost sentence. The payment check now requires visual evidence of that zero on the selected card, a matching change in the catalog and the full point calculation. It also checks that any visible one-use or duplicate restriction is unchanged.

A card can show a zero cost on its artwork while dropping the corresponding sentence from its description. For this change the agent checks the actual digit in multiple views, the other card effects and the exact point balance. A missing sentence alone is insufficient.

The agent now waits through slower inventory and schedule animations and checks that the exam has returned to the same hand. If it cannot read a drink before selecting it, it keeps the drink and considers other moves.

When the battle display arrives late, the agent reads the current hand again without playing the previous action twice. It checks the digits on the shield, follows cards that shift after another play and distinguishes improvements on individual copies. If the view stays ambiguous, the agent reports the specific conflict.


A free retry can still display a ticket confirmation. The agent checks that the game shows today's free use and unchanged ticket holdings before it proceeds. The second result replaces the first. A pause on the confirmation cannot create another retry allowance.

### Agitato Legend completed after a day change

The final attempt ended sixth at 75,210. The game returned to title during the daily reset. The controller reopened the same week-18 Produce, collected the official **S, 13,607** result, generated the memory and returned to Home. It used one free retry and kept the ticket count unchanged. The grade was visible as artwork, so the original structured record contains the score but no grade label. Future result parsing can recover that label from a single unambiguous final evaluation score. The [run review](agitato-second-review.md) separates the two final attempts.

### Training continuity check

The [W17 controller replay](../docs/setup.md#replay-w17-training-through-final-entry) follows 22 guarded actions from the training grid to final entry. It spends 70, 40 and 40 P on one 楽観的+ while leaving the other copy untouched, then 40 P on 存在感+. The balance falls from 270 to 80 P. Repeated screens and a missing receipt label recover without another charge. A changed price, a conflicting selected card, an absent completion or a stale balance prevents further spending. Some transitions are reconstructed from adjacent screens, so this checks part of an unattended run only.

### What a class or outing can give

The simulator now compares all three answers from a real menu for the idol's plan and the current phase. In class, any of the three stats can be attached to the free card change. The two other answers cost 5, 6 or 8 HP as the class gain rises from 100 to 150 to 200. An outing offers two 80 P card choices and one free change. All three include a drink choice and recovery of 40% of maximum HP early or 60% late, capped at full health.

A free change replaces a non-trouble card and adds 眠気. In the recorded W11 outing, 25 P stayed at 25 while HP rose from 30 to 45. The known menu combinations and prices come from the game data. How often each menu appears and which replacement will be drawn remain estimates. This correction changes offline comparisons and leaves live choices unchanged.

### Finding simulator disagreements after a run

The [offline campaign replay](../docs/setup.md#replay-a-linked-produce-with-the-current-simulator) follows recorded actions across restarts and checks what the simulator expected immediately before each screen correction. Start with the first unexplained difference. Look at the prior play, expected and observed score, HP, shield and status readings. Check the hand and any missing observations before changing a card rule.

On the second Agitato campaign, the replay linked 73 segments and 129 moves in nine traces, including separate final attempts. It found 12 unexplained battle observations and two weekly discrepancies. One was an outing recorded under week 10 after the midterm. Another was an 80 P exchange with only a 70 P balance decrease. These findings identify where to check the original screens. Older records lack full checkpoints, the final retry end marker and a linked Home receipt. The observed evaluation of 13,607 cannot by itself validate the simulated result.

**Worked example.** In the midterm trace ending 1797087333, inspect the third observation on turn one. The previous lift showed 一発勝負 and the saved hand called it 発勝負. Both names have the same compiled effects. The simulator drew 眠気 and predicted 597 points. The next hand contained 大声援+ instead. Replaying the single available copy of 大声援+ from the draw pile yielded zero, with the same 28 HP and every item still enabled. The next turn's saved image also showed zero. An item scores after card use when 眠気 is in hand, so the draw explains the discrepancy. The reverse case at week 16, move eight, reproduced 198 instead of 150 after drawing 眠気.

The earliest remaining difference is week 12, turn one after 天下無双. The simulator expected two points and the following HUD showed zero. The same card's immediate gain matched the later week 16 observation. A change to every use of the card would need stronger evidence.

The monitored setup follows the visible title prompt and login bonus. It waits if the prompt is hidden and never substitutes an empty area of the screen.

The memory search rechecks that the picker is still visible after every inspected tile. It stops applying old tile positions if the game has already gone back to the formation.

Memory setup checks likely matches first using the small card picture. Different memories can share the same picture, so the controller still verifies the selected memory using its details. It avoids tapping the orange selection twice because that can accept an unwanted memory.

The monitored Dance campaign entered with all five owned supports and four intended memories. It used one friend support and continued without renting a memory. The game displayed 100 → 80 AP and both boost controls were verified off.

To resume before spending AP, the agent checks the last recording against the saved run and the four intended memories. It stops if a prior start attempt is possible or if the final screen loses an upgrade mark. It checks both boost switches again on a fresh recorded screen.

Classroom icons and wrapped text can obscure an effect. The agent waits when it cannot identify the choice. It can acknowledge a recognizable reward message once, even if the reward name is unreadable. A schedule tap alone never proves the agent received a card or drink. A second announcement of a confirmed choice adds nothing to inventory.

When the shop groups a card name and its effects on one line, the controller checks the printed name against the card image inside that same confirmation panel before approving the expected P-point cost. Interrupted payments still require cancellation.

Training before the midterm now checks the selected visit against the controller’s schedule history. It uses the same card, price and balance checks as training before the final exam.

### Comparing decisions through the end of Produce

The simulator can compare choices from the same observed position through the final evaluation, including runs that fail an exam. For example, buying a card can help a later medal activate, while keeping points can fund training. It gives every choice the same set of possible futures and uses the regular simulation policy for later decisions. The results depend on the recorded position and how accurately the simulator predicts future offers. The [Week 8 check](../docs/setup.md#check-produce-settlement-comparisons) uses a synthetic shop.

The new controller can compare spending with saving by playing out the remaining weeks from the recorded deck and balance. It also compares card and drink offers, upgrades and training choices. Earlier runs keep their original controller until a verified switch. The forecast still has gaps in same-week follow-up rewards and earlier support effects. Lesson scheduling, events and some specialized pickers retain separate decision rules.
Exam recovery can close an interrupted drink review and reconsider the move from the current hand.

In a replay of the week 8 consultation, saving the 125 points averaged 20,772 final evaluation versus 19,554 for removing 視線の基本. Both choices passed all 32 matched simulations. This compared just those two options and took about five minutes on the busy host. After a long calculation the controller reads the screen again before acting.

A live battle still uses battle search to pick each card or drink. Only an [offline replay](agitato-simulator.md#reusing-card-definitions) follows alternative moves from a single deal through the end of Produce. School event previews and the final visit schedule also have their own rules.

When all three drink slots are full, the controller compares keeping the current drinks with replacing each one. It carries the choice through the reward or shop confirmation and checks the actual overflow list before keeping three drinks. If the names changed, it compares the four possibilities again. Missing campaign drink identities or a missing decline button pause the action.

If a shop preview reveals a stronger version of a card, the controller checks the shelf again. It can switch to another purchase, use a service or leave with the points. Paying for an upgrade requires both card titles in order and the exact balance change. Every special training payment also needs a verified card copy, effect, price and customization level.
The Legend reward comparison checks that the same choices are still on screen after the simulation finishes, even when the reader returns them in a different order.

The controller now recognizes the Legend card reveal after collection and avoids counting the same card twice.

If the map reader misses a stat, the controller can now check the number directly above its growth percentage before comparing activities.

During activity supplies the controller distinguishes an accepted drink and the following support bonus from another drink offer.

The final visit compares expected final evaluations for the available venues, including when one copy of a repeated skill was customized. The controller records uncertainty for review and proceeds with the highest estimated result once the choices and resources are verified.

If a shop preview reveals that the selected skill was already upgraded, the controller can recheck the whole shelf and compare it again before paying.

A passing final result can be verified against the recorded battle if the ranking omits the pass label. The controller still checks the displayed score, placement, opponents and free retry terms before deciding.

### Live OCR, guard, shop, and terminal reliability (Waves 9–10)

Several live-run friction points from December 15 were resolved across the Rust core and desktop controller:

- **No more unselectable `眠気` deletion loops & tighter shop pricing (Wave 9A):** Paid `相談` deletion menus exclude trouble cards (`CardType::Trouble`, such as `眠気`) in both Rust and Python so the shop evaluator never picks a card the deletion grid cannot select. Inner `shop_stock` simulation buys now require a positive 1-SE lower confidence bound (`delta - se > 0`), restoring P-point monotonicity on mid-campaign weeks. `terminal.activity` also covers `class`, `lesson`, and `rest` schedules with Legend `授業` phase fallback.
- **Unified OCR normalization and price pills (Waves 9B–9C):** Ad-hoc OCR string cleanups across `road.py`, `supply.py`, `training.py`, `training_debit.py`, `growth.py`, and `exam_resume.py` now share `server/gk/agent/ocr_norm.py` (`strip_icon_glyphs`, `fold_dakuten`, `collapse_double_plus`, `fold_jp_ocr`, and digit-strict `match_canonical(..., exact_digits=True)`—never applied to payment totals, balances, or danger checks). `upgrade_receipt.py` and consult shelf parsing normalize `☃` and other icon-glyph prefixes on preview price pills.
- **Schedule occlusion lock & anchor-scoped guards (Waves 9C–9E):** When a selected weekly tile obscures or truncates its `SELECT` badge, `last_week_pick` anchors the partial badge and frame box so the second tap still confirms the chosen activity. Rust `screen.rs` and `guard.rs` consolidated HUD parsing and anchor-relative checks, and `check_card_reroll_confirm` derives scale- and translation-invariant modal bounds from the title, cancel, and confirm anchors so background text outside the `スキルカード再抽選確認` dialog cannot spuriously block a verified free redraw.
- **Faster live shop & training visits (Waves 10A–10E):** Combining Wave 10A–10D Rust speedups (`S1a -> S1b` two-step screening, `InnerPolicy`, sharded `SharedCaches`, LPT scheduling) with Wave 10E's visit-level `terminal.shop` cache (reusing an evaluated shop report after skipped/canceled targets without re-running `produce_terminal`) and batched `特別指導` evaluation cut the December 15 W13 `相談` wide-shop (`41` legal choices × `32` seeds) from **212.86s** (`418.15s` across 3 passes) down to **70.84s** (`balanced`, Stage 1 down **12.35×** from `150.30s → 12.17s`, single pass) and **43.11s** (`fast`). Full benchmark tables: [Replaying Lilja’s second campaign](agitato-simulator.md#wave-910-simulator-fixes-speedup-architecture-and-release-benchmarks).
