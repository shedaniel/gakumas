# Roadmap

> **Resuming?** Read [handoff.md](handoff.md) first (current state, unfinished branch, next steps).

End goal: an unattended agent that plays complete **プロデュース (produce)** runs from start to finish at a high grade — setup, weekly schedule, lessons, card picking, upgrading and removing, P items and P drinks, 中間 and 最終 exams, and results — while also handling daily chores, contest and アイドルへの道.

Five large milestones replace the earlier fine-grained M0–M9 list. Earlier items sit inside them as workstreams. For how the live system works today, see [architecture.md](architecture.md).

## Overview

| | Milestone | State | Capability leap |
|---|---|---|---|
| M1 | Headless host, daily chores and road baseline | `done` | Live streaming host, perception, dailies/contest, calibrated battle sim, memory ranker and fixed-deal road play |
| M2 | Android host, master rules and full アイドルへの道 | `in flight` | Crash-free 24/7 Android phone over ADB, master-compiled rules (incl. P drinks), faster road loop, 3★ clears and Road/Lab console |
| M3 | Rust battle engine, distilled policy and fast deck evaluator | `in flight` | Compiled Rust core with in-loop distilled rollouts, <0.5 s decisions on 20–30 card decks and fast coupled-deal deck scoring |
| M4 | Autonomous `定期公演『初』` produce runs | `in flight` | Shared Rust `gk-produce` / `gk-produce-ui` core, live end-to-end `初` レジェンド runs (Runs #1–#11; all-time `SSS 21,744` Sense & `SS+ 18,289` Logic `好印象`, 0 guardrail violations) and `#/produce` view |
| M5 | Continuous high-grade farming (`初`, `N.I.A`, `H.I.F`) | `planned` | Multi-scenario unattended farming feeding stronger memories back into road stages and contest, plus scheduler, optional macOS host and standalone Android suggestion overlay |
| PR1–PR4 | Public Release (Computed Wiki, WASM Optimizer & Read-Only Android Scanner) | `spec` | 100% static CRN Computed Wiki, client-side `wasm32` Personalized Optimizer (`#box=v1....`), and non-interactive `MediaProjection` Android scanner via UniFFI — see [public-release.md](public-release.md) |

## Why this order

1. **Move off DW-Proton before long runs (M2).** Proton crashed roughly seven times overnight under CrackProof ([display.md](display.md)). Shifting the live host onto a dedicated Android phone over ADB (`gk-gamehost-adb`, `scrcpy-server v5.0.1`) removes those crashes, drops X11/Weston/PipeWire from the hot path, and frees CPU/iGPU on the box.
2. **Compile rules from pinned master data before porting the engine (M2 → M3).** Pinned `gakumasu-diff` master data is allowed. Switching cards, P items, P drinks, stage schedules and customisations off noisy P図鑑 OCR and fixing remaining rule bugs (`直接効果` scoping, late-stage gimmicks) comes before writing Rust, so bugs are not ported twice.
3. **Rust first, then distilled rollouts, then depth (M3).** Search research showed Python `sim.py` (~7–14 ms/playout) is the real bottleneck: MCTS and successive halving cannot beat `race` at low rollout counts, raw learned state value fails as a move picker or truncated leaf, and the distilled paired-Q policy beats tuned greedy but pays a 3.4× numpy overhead in Python. Porting the rule interpreter to Rust (30–80× faster) lets the distilled model run inside the rollout loop cheaply, unlocks deeper search (`mcts:pw`, root-paired GNRPA), and powers fast produce deck evaluation (learned-value screen → 16 coupled-deal playouts).
4. **Ship one produce scenario end to end before scaling (M4 → M5).** **定期公演『初』** exercises every produce loop — weekly schedule, lessons, card picks/upgrades/removals, P drinks, 相談, 中間/最終 exams, results and resume — with a smaller mechanic surface than N.I.A or H.I.F. Guardrails become a hard code gate before the first live produce starts.
5. **Web console ships alongside each milestone.** Every backend capability exposes JSON routes and gets a Finder-style console page (`web/AGENTS.md`) instead of staying a CLI script under `tools/`.

---

## M1 — Headless host, daily chores and road baseline (`done`)

- **Outcome:** The game runs headless, streams audio/video to a browser console, completes daily chores and contest, and plays アイドルへの道 stages with a calibrated simulator, ranked memory sets and fixed-deal exploitation.
- **Exit criteria (met):**
  - `daily` (`fee`, `presents`, `missions`, `work`), `contest` and `road-clear` run end to end from the console.
  - Battle simulator reaches **92% exact play score** (84% turn score, 91% statuses) across recorded traces with customisations (`divergence.py`).
  - Overnight road runs with 128-rollout memory ranking and fixed-deal exploitation produce large live score gains (e.g. 葛城リーリヤ stage 24: `147,951` → `319,639`; 藤田ことね stage 24: `196,938` → `219,575`).
  - Five console views ship (`Live` with Battle assist and Action cursor, `P図鑑`, `Memories`, `Emulator` with `gakumas-bench` browser, `Replays`).
- **Workstreams:**
  - *Headless host & streaming (`done`):* Weston + rootful Xwayland + DW-Proton (`gk-gamehost`), per-viewer adaptive VAAPI H.264/HEVC/VP9 + Opus audio streaming, Starlette gateway (`gk-gateway`).
  - *Perception & daily actions (`done`):* RapidOCR (`gk-perception` + Mac `gk-ocr`), P図鑑 scraper/tile matcher, synthetic-trained YOLO11s icon detector, daily chores and skipped-stage `contest`.
  - *Exam simulator, ranker & live road player (`done`):* compiled rule DB (`server/gk/exam/rules/`), added-turn (`ターン追加`) and resume-replay (`traces.resume_state`) support, pinned `gakumasu-diff` extractor (`masterdata.py`) and customisation records (`customs.py`), exact integer stage % (`stagepct.py`), 128-rollout memory-set ranker (`memsets.py`, `memform.py`), CRN racing search (`race`), three battle-timing/reliability passes (pipelined popups, search-ahead, lift title check, refusal handling, SKIP pixel signal, early retire) and fixed-deal capture/exploitation (`deals.py`).
  - *Search & deck-evaluation research (`done`):* benchmarked `race`, successive halving, open-loop `mcts:pw`, learned state value and distilled paired-Q advantages (`distill.py`), plus coupled-deal deck evaluation (`deckeval.py`, `build_keyed`).
- **Key risks (carried forward into M2–M3):**
  - DW-Proton crashes ~7 times overnight on the Linux box, breaking unattended multi-hour runs.
  - Python simulation throughput caps search depth and keeps road stages at ~10–15 min each.
- **Unlocks:** Real battle traces, calibrated rules and concrete search/deck-eval designs to build M2 and M3 on evidence rather than guesses.

---

## M2 — Android host, master rules and full アイドルへの道 (`in flight`)

- **Outcome:** The game runs 24/7 on a dedicated Android phone over ADB with no Proton crashes. Rules compile directly from pinned `gakumasu-diff` master data (including P drinks and late-stage gimmicks), live battles run markedly faster, and the agent clears every unlocked idol to 3★ through her memory-limited ceiling on アイドルへの道 — driven from Road, Diagnostics and Host pages in the web console.
- **Exit criteria:**
  - **Host stability:** ≥48 h unattended uptime on Android over ADB with **0 unexplained game crashes** (down from ~7/night on Proton) and automatic recovery from USB/ADB or app hiccups.
  - **Simulator & rule accuracy:** `divergence.py` reaches **≥95% exact play score** and **≥90% exact turn score** across センス, ロジック and アノマリー; `gakumas-bench` `idolroad` clean conversion rises from 11/163 to **>90%** (master customisations, P drinks and stage 16–27 gimmicks compiled).
  - **Road clearing & latency:** every unlocked idol clears to 3★ up to her memory ceiling on stages 1–27 (`road_estimate.py` distinguishing memory caps from solver gaps); median cached road stage drops from 13–15 min to **≤7 min** with no increase in misplays or mirror divergence.
  - **Console coverage:** daily chores, contest, multi-idol road clearing, master-data refresh, fidelity/timing diagnostics and device health run from the console (`#/road`, `#/lab`, Host controls) without SSH.
- **Workstreams:**
  - *Dedicated Android ADB backend (`done` — live on `CPH2723` via `gk-gamehost-adb` & `scrcpy-server v5.0.1`):* split `server/gk/gamehost/` behind `GK_BACKEND=adb|x11` (`adb.py` primary, `x11` legacy fallback); passthrough H.264 + Opus audio from `scrcpy-server`; headless Unix-socket `Grabber` (`$GK_DATA/gamehost-frame.sock`, ~5 ms median) so `gk-perception` and `gk-actions` drop X11 `XGetImage`; native `9:16` framing via `GK_ADB_WM_SIZE=1080x1920` + `GK_ADB_CROP=none` (`540×960` / `960×540` with zero clipping); zero-fling hold-before-release touch drags for Unity lists; phone battery/thermal/charging/stream health exposed in `GET /api/host/status` and `#/host`.
  - *Master-compiled rules & parity fixes (`in flight` — master `cards.json`/`items.json` compiled, 0 OCR overrides, `直接効果` scoping, stage 16–27 gimmicks, LIFO `低下状態回復`, `不安=0.667`, `gbench` master customisations done; `idolroad` conversion **163/163 = 100% ok, 0 no**, P drinks **33/33 ok**):* remaining gaps are unexplained idol divergences (葛城リーリヤ-22/24, 十王星南, 花海佑芽, 篠澤広) and late-stage choice points.
  - *Faster road loop & multi-idol clearing (`in flight` — overnight fixed-deal runs, 3 timing passes, 128-rollout ranker, `MAX_SCORE_STAGES` full try-budget spending and added-turn resume fix done):* use master schedules and cached catalogues to skip redundant 26-page battle-setup scrolling on retries; narrow periodic status-list reads using `stage_time.py` telemetry; confirm live `キャンセル` on optional choice popups; run the scripted reshuffle experiment (`E0–E4`) to settle post-reshuffle predictability; add a batch multi-idol runner (`daily` → `contest` → scout/rank/climb to 3★).
  - *Console: Road, Lab & Host controls (`done` — `#/road`, `#/lab`, `#/host` & action queue shipped):* `#/road` all-idol 1–27 star matrix and one-click scout/rank/climb; `#/lab` master-data/rule/gbench/trace diagnostics; `#/host` systemd status (`gk-gamehost-adb` + all `gk-*` units), allowlisted `journalctl` tails, and live Android ADB device health card, alongside the FIFO action queue.
- **Key risks:**
  - Android DPI, safe-area insets and letterboxing shifting hard-coded pixel crops in `road.py`, `memories.py` and `zukan.py` — crop strictly to the active game rect and verify every crop on captured phone frames before enabling actions.
  - Touch-drag fling momentum breaking `sweep_grid`, memory picker pagination and battle popups — calibrate slow-release drags on list views first.
  - 24/7 plugged-in phone battery swelling or USB drops — use charge limiting / smart plug, keep USB + TCP ADB fallback and auto-reconnect.
  - Game updates shifting `gakumasu-diff` schemas — keep pin bumps explicit and validated by `mastercache.py`.
- **Unlocks:** Reliable unattended hardware and clean, master-compiled rules (including P drinks) ready to port once into Rust without dragging Proton bugs or rule debt along.

---

## M3 — Rust battle engine, distilled policy and fast deck evaluator (`in flight`)

- **Outcome:** A compiled Rust exam engine with an in-loop distilled move policy plays both road stages and 20–30 card produce lessons/exams (with P drinks) in under 0.5 s per decision, matching or beating `hiro-gakumas-hero` on `gakumas-bench`, and scores hundreds of candidate produce decks per second.
- **Exit criteria:**
  - **Speed & exact parity:** Rust core runs **≥30–50× faster** per playout than Python `sim.py` on one core with **0 regressions** across the unit test suite and every saved trace replay, then retires Python `sim.py` as the runtime engine.
  - **Play strength & live latency:** matches or beats `hiro-gakumas-hero` on `gakumas-bench` `idolroad` (`0.569` reference) and `hajime` (`0.734` reference) at ≤1 s/decision, holds **≥95%** of its 1 s score at **≤0.5 s/decision** on 20–30 card decks with P drinks, and cuts median live battle wall clock to **≤3–5 min**.
  - **Deck evaluator accuracy & throughput:** tiered evaluator (learned turn-1 value screen → 16 coupled-deal playouts with distilled policy/greedy → search confirmation on close calls) achieves **Spearman ρ ≥ 0.90** against search-played reference rankings across all three plans at **≥150 decks/s/core** (each card-pick / upgrade / removal decision in <1 s).
- **Workstreams:**
  - *Rust rule engine (`crates/`, `PyO3` + `UniFFI` — `in flight`: `gk-rules` deserializing 100% of 1,045 master cards & 777 items verbatim, `gk-exam` flat simulator + CRN `race` + schedule/finisher/trigger/event `value_timed` beating `hiro-gakumas-hero` on `idolroad` at `0.25s`: `0.6103` vs `0.5711` shared / `0.6178` overall, `298` coupled decks/s/core, `gk-py` PyO3 API done):* differential-test every trace against Python `sim.py` during migration, then make Rust the single runtime engine. Add produce battle mechanics: lessons (parameter caps, clear vs perfect clear, remaining stamina carried out), 3-slot P drink usage/holding, support & produce P items and produce exam gimmicks.
  - *Distilled rollout policy & expert iteration (`in flight` — `tools/exam/train_distill.py` + 2-round Rust expert iteration `q_v2.npz` across 1,049 master vocab cards / 38,387 decisions beating heuristic `rust-race` on `idolroad` at `0.25s`: `0.6490` pure / `0.6810` hybrid vs `0.6152`, `0.7058` vs `0.6114` at equal `256` rollouts winning all 3 plans, and `0.4185` vs `0.1760` pure 0 s greedy):* run the distilled paired-Q advantage network directly inside the Rust rollout loop, close the remaining `~2×` MLP rollout throughput gap (compact/SIMD `distill.rs`), and extend training to produce decks with P drinks and lesson objectives.
  - *Selective search & tiered deck evaluation:* with 30–80× simulation speed, benchmark deeper search (`mcts:pw`, root-paired GNRPA, within-turn transposition pruning) against `race` at equal wall clock and support all objectives (score, rival target, stage 26/27 clears, lesson clear + stamina preservation). Build the coupled-deal deck evaluator (`build_keyed` across every reshuffle) into both `memsets.py` and the produce card-pick API, training the turn-1 screening value net on distilled-policy outcomes rather than weak greedy ones.
  - *Console integration:* wire the Rust engine into `#/emulator`, `#/memories` rankings, live search-ahead (`ahead.py`) and `#/lab` `gakumas-bench` scorecards (`idolroad`, `hajime`, `nia`, `hif`).
- **Key risks:**
  - Maintaining two diverging simulators — keep Python `sim.py` strictly as a temporary parity oracle and retire it once Rust passes every test and trace.
  - Strategy fusion / over-optimistic lines from searching too deep in a single determinised world — pair moderate depth with strong distilled rollouts and multi-world CRN rather than chasing raw ply depth.
  - Distilled policy or screening value net overfitting to road decks — train and validate on perturbed 5–30 card decks with P drinks and lesson objectives.
- **Unlocks:** Sub-second, strong battle play and fast deck evaluation — the two prerequisites that make a full 12–18 week produce brain both smart and fast enough to run live.

---

## M4 — Autonomous `定期公演『初』 レジェンド` produce runs (`in flight`)

- **Outcome:** The agent plays entire **定期公演『初』 レジェンド (LEGEND)** produces unattended from start to finish (skipping Regular / Pro / Master — 18 weeks, midterm week 10, Vo/Da/Vi stat cap 3000, レジェンドレッスン / 特別指導) — 4-step setup, weekly schedule, Vo/Da/Vi/Legend lessons, おいこみ, 授業, 相談/特別指導, 活動支給, おでかけ, 休む, card picking, upgrading and removing, P items and P drinks, 中間 and 最終 exams, and end-of-run results/memory selection — safely guarded, resumable after interruptions, and fully inspectable in `#/produce`.
- **Exit criteria:**
  - **End-to-end completion & safety:** completes **10 consecutive unattended `定期公演『初』 レジェンド` runs** with **≥90% completion without manual rescue**, **0 guardrail violations**, and verified clean resume after forced mid-week and mid-exam interruptions.
  - **Grade & duration:** achieves **median grade ≥ S** (≥80% of runs ≥ A+, consistent 1st place in 中間 and 最終 exams) across tested idols/plans, completing a full run in **≤30 min**.
  - **Traceability:** every run writes a structured JSONL produce trace (weekly state, schedule options & choice, ranked card/drink/item picks with rationales, linked lesson/exam battle traces, final score & memory outcome) rendered in `#/produce`.
- **Workstreams:**
  - *Central safety guardrails (`done` — `crates/gk-produce/src/guard.rs` behind `produce_guard.py`):* enforce forbidden-screen and button blocks centrally in `gk-actions` (jewel spend, stamina refills, gacha, cash/jewel shop purchases, conversions, おまかせ overwrites, and leaving 獲得量上昇アイテム unticked unless explicitly requested), plus safe-stop loop breakers with audit log and console alert.
  - *Shared Rust produce brain & screen core (`done` — Phase 3 complete in `crates/gk-produce`):* all four portable zero-Python produce pillars now live in Rust (`master.rs` static tables, `pick.rs` coupled-deal deck/card/upgrade/delete/drink/week/event ranking, `guard.rs` safety guardrails, and `screen.rs` pure OCR-box → 18-state screen classification and structured parsers). `produce_master.py`, `produce_pick.py`, and `produce_guard.py` are thin facades, and `produce.py` is a thin desktop tap/control loop with duplicate Python parsers retired.
  - *Live produce navigation, assist mode & resume (`in flight` — Live Runs #1–#11 completed on `定期公演『初』 レジェンド` with 0 guardrail violations, reaching all-time **`SSS` `評価値 21,744`** on `葛城リーリヤ【Agitato】` Sense Run #10 [Midterm 1st `76,761 Pt`, Final 1st `467,530 Pt`, `5/5` PERFECT, `0 Pt` mirror error across all 7 battles] and all-time **`SS+` `評価値 18,289`** on `葛城リーリヤ【白線】` Logic `好印象` Run #11 [Midterm 1st `28,997 Pt`, Final 2nd `278,100 Pt` via guarded free `再挑戦`]):* finish calibration across edge modals/events and sustain unattended `初` レジェンド runs across plans with verified mid-run resume.
  - *Console: Produce view (`#/produce`, `done`):* live and historical produce dashboard showing week-by-week timeline, Vo/Da/Vi and stamina charts, active deck/drinks/items, card-pick score breakdowns, and guard audit log.
- **Key risks:**
  - Large UI surface area (one-off support events, timed bonuses, unfamiliar modals and dialogue branches stalling a run) — mitigate with safe stop + saved unknown-screen snapshots so every new modal is fixed once.
  - Myopic card-pick scoring bloating the deck or missing early synergy pieces — evaluate policies on full simulated `初` runs, not single-battle deltas alone.
  - Real AP cost per run (15–20 AP) — verify every flow offline and in assist mode first.
- **Unlocks:** The core end-to-end produce loop working live, safely and observably, ready to expand across scenarios and run continuously.

---

## M5 — Continuous high-grade farming across `初`, `N.I.A` and `H.I.F` (`planned`)

- **Outcome:** The agent runs continuously on a schedule — daily chores, contest, road 3★ climbs and back-to-back high-grade produces across **定期公演『初』**, **N.I.A** and **H.I.F** — farming stronger memories that feed back into higher road stages and better contest squads, managed entirely from the web console (with an optional single-box macOS host if retiring the Linux machine).
- **Exit criteria:**
  - **Multi-scenario quality:** unattended runs succeed reliably across `初`, `N.I.A` and `H.I.F`; battle solver is competitive on `gakumas-bench` `nia` (`0.373`) and `hif` (`0.371`); farmed produces reach **median ≥ S+ / SS** on target idols and generate memories that clear previously memory-capped アイドルへの道 stages (21, 25–27).
  - **Unattended endurance:** **7 consecutive days** running scheduled `daily`, `contest`, AP-paced produces and road climbs with **<1 manual intervention per week**, clean 05:00 reset and login/campaign popup handling, and **0 guardrail violations**.
  - **Operations & portability:** queue/scheduler, grade/score history and memory-farming targets run from the console; optional macOS host (`launchd` + local Apple Silicon OCR + ADB `scrcpy`) documented and verified end to end if retiring the Linux box.
- **Workstreams:**
  - *`N.I.A` and `H.I.F` scenario support:* extend the master-data produce simulator, Rust battle core (customisation point budgets, scenario audition/exam gimmicks, lesson-start effects, research cards), run-level policy and live UI readers to N.I.A and H.I.F.
  - *High-grade & memory-target policy tuning:* tune schedule, customisation and deletion policies for S+/SS grades and specific memory skill builds; close the feedback loop so newly farmed memories automatically trigger `road-memories` refresh, set re-ranking, climbing remaining memory-capped road stages and updating contest units.
  - *Continuous scheduler & self-healing ops:* AP-aware recurring queue (`daily` → `contest` → produce farming → road climbs) handling 05:00 daily resets, login/campaign banners, ADB/app recovery and alert reporting.
  - *Console scheduler & optional macOS host:* console queue/schedule editor and produce grade-distribution tracking; optional `ops/launchd/` user agents + local Apple Silicon OCR (dropping the tailnet PNG hop) + native `arm64-darwin` Rust build documented in [setup.md](setup.md).
  - *Shared Rust perception & standalone Android suggestion overlay (optional):* move the HUD/icon/digit reader and ONNX inference (`ort` running the same PP-OCRv5 mobile and icon models) into the shared Rust core so desktop and mobile share one vision + engine codebase, then wrap it in a thin Kotlin shell (`MediaProjection` + `SYSTEM_ALERT_WINDOW`, read-only with no `AccessibilityService`) for untethered live suggestions on-device. Automated runs stay on Linux/macOS.
- **Key risks:**
  - Scenario-specific mechanics and seasonal events drifting after game updates — keep scenario tables derived from pinned `gakumasu-diff` and isolate scenario logic cleanly behind common produce interfaces.
  - Maintaining two host OS setups long term — if macOS hosting is verified, pick one primary host and archive the other.
- **Unlocks:** A self-sustaining autonomous agent covering every recurring mode in 学マス at high performance with minimal human oversight.

---

## Architecture & language convergence

To avoid maintaining parallel desktop and mobile codebases as the project grows, all portable domain logic converges into one shared Rust workspace (`crates/`), with Python reserved for thin desktop glue, offline training, and quick prototyping:

| Layer | Language | Owns |
|---|---|---|
| Shared core (`crates/`) | **Rust** | `gk-rules` (master rules), `gk-exam` (battle simulation, search, `distill.rs` distilled ML policy inference), `gk-produce` (`master.rs` masterdata, `pick.rs` produce decision/scoring, `sim.rs` offline emulator & terminal search), `gk-produce-ui` (`guard.rs` safety guardrails, `screen.rs` pure OCR-box → structured-screen classification/parsing, `training_receipt.rs`, `event.rs`), and (as it matures) HUD/icon/digit perception + ONNX inference (`ort`). Exposed via `gk-py` (PyO3) to desktop Python, `gk-wasm` (`wasm32-unknown-unknown`) to the static web optimizer, and JNI/UniFFI to Android/Swift ([public-release.md](public-release.md)). |
| Web console (`web/`) | **TypeScript** | Browser UI only. |
| Offline ML & scripts (`tools/`) | **Python** | Model training (YOLO, distilled policy), benchmarks and one-off diagnostics. |
| Desktop automation (`server/gk/`) | **Python (glue & prototypes)** | Thin host/gateway/action glue (`gk-gamehost`, `gk-gateway`, `gk-actions`, X11/ADB transport, live tap loops) and **quick prototyping** against live screens. Once a prototype stabilizes, port its pure domain, decision, and parsing logic into `crates/` and retire the duplicate Python implementation (just as `sim.py` and `search.py` were retired into `gk-exam`). |
| Mobile assistant (`android/`, optional) | **Kotlin** | Thin read-only overlay shell (`MediaProjection` + `SYSTEM_ALERT_WINDOW`, no `AccessibilityService` to avoid CrackProof risk). Calls the exact same Rust core via JNI/UniFFI with a lighter budget knob (e.g. `budget_ms=150` vs `1500` on desktop) and loads the same versioned data pack (compiled rules, icon descriptors, distilled weights). |

Automated runs remain on Linux/macOS; the mobile app is strictly an untethered suggestion overlay with no duplicated rules, engine or HUD-reading logic.

---

## What we are dropping

Explicit cuts from older plans and current code:

- **Frame recorder (`gk-recorder`) and manual labeller page.** Deterministic JSONL battle/produce traces, `#/replays`, `#/produce` and synthetic detector training replace storing 150 MB/h of screenshots and hand-labelling clusters.
- **Anchor-based screen recogniser and hand-cut digit templates.** Generic OCR + OpenCV cues + P図鑑 tile matching + YOLO icon detection already work without per-screen anchor crops; keep `refs/` only for non-text glyphs.
- **MobileNetV3 shadow-mode screen CNN.** Text/element predicates (`scene.py`) are simpler to debug, need no labelled dataset and are accurate enough.
- **Behaviour cloning from human taps and live-game RL.** Replaced by the master-compiled Rust simulator, distilled rollout policy and coupled-deal deck/produce evaluators (M3–M4).
- **Learned raw state value as a battle move picker or truncated search leaf.** Tested and rejected in M1 search research (high per-stage bias, loses 37% as a leaf); keep it only as a fast turn-1 pre-screen in deck evaluation.
- **P図鑑 OCR as the primary rule database.** Replaced in M2 by pinned `gakumasu-diff` master data; keep P図鑑 scraping only for icon art.
- **Further DW-Proton / Xwayland / PipeWire investment.** Freeze the Proton backend once M2 runs cleanly on Android.

---

## Guardrails

Enforced centrally in `gk-actions` as a hard gate before M4 (live produce), and binding on every agent version:

- **Never spend paid currency or scarce items:** block purchases, gacha pulls, jewel-spending confirms, stamina-refill dialogs, パス購入, お仕事 短縮, サポート変換, メモリー変換 and おまかせ formation overwrites. On produce start confirm, leave 獲得量上昇アイテム unticked unless explicitly requested.
- **Fail safe:** stop after three failed recoveries in a row, save the offending frame and scene, and alert in the console.
- **Auditability:** log every tap, card pick, schedule choice and battle decision (audit log + JSONL trace) so any run can be replayed in the console.
