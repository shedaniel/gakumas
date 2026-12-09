# Roadmap

This file tracks what is built, what comes next, and what we are dropping. Each milestone ends with something usable on its own. For how the live system works today, see [architecture.md](architecture.md).

## Overview

| | Milestone | State | Depends on |
|---|---|---|---|
| M0 | Headless host, streaming console and daily chores | done | — |
| M1 | Exam engine, road agent, memory ranker and console views | done | M0 |
| M2 | Dedicated Android phone over ADB | next | M0 |
| M3 | Master-compiled rules and 3★ アイドルへの道 for every idol | in progress | M1 (M2 for unattended runs) |
| M4 | Compiled engine and deep search | next | M3 engine fixes |
| M5 | Faster live play | planned | M2, M3, M4 |
| M6 | Produce simulator and card-pick brain | planned | M3, M4 |
| M7 | Live autonomous produce runs | planned | M2, M5, M6, guardrails |
| M8 | Web console for everyday workflows | in progress | incremental over M2–M7 |
| M9 | Full stack on macOS | optional | M2 |

## Ordering

1. **Stabilise the host first (M2).** DW-Proton under CrackProof exits whenever the Linux box is busy ([display.md](display.md)). Moving the game onto a dedicated Android phone over ADB stops those crashes, frees the box's CPU and iGPU, and strips X11/Weston/PipeWire out of the hot path — which also makes a later move to macOS small.
2. **Fix the rules before porting the engine (M3 → M4).** Pinned `gakumasu-diff` master data is now an allowed source. Switching the rule DB from noisy P図鑑 OCR to master data and fixing the remaining rule gaps (such as `直接効果` trigger scoping and P drinks) comes before writing a fast compiled core, so we do not port known bugs twice.
3. **Build deep search before produce (M4 → M6).** Flat 1-ply racing in Python is already stretched on 15–18 card road decks. Full produce runs have 20–30 card decks, P drinks and dozens of card-pick decisions; those need a fast compiled engine and selective search, not brute force.
4. **Cut live latency before long produce runs (M5 → M7).** A road stage currently takes ~10–15 min. Without faster loops, a full produce run would take over an hour and be fragile to run unattended.
5. **Ship web pages as features land (M8).** Do not wait until the end for UI: every new backend capability exposes JSON routes and gets a console page instead of staying a CLI script under `tools/`.

---

## M0 — Headless host, streaming console and daily chores (`done`)

- **Goal:** Run the game reliably headless, view and control it from a browser, and automate daily chores.
- **What is done:** Weston + rootful Xwayland + DW-Proton host (`gk-gamehost`), per-viewer adaptive VAAPI H.264/HEVC/VP9 + Opus audio streaming, Starlette gateway (`gk-gateway`), generic OCR + OpenCV perception (`gk-perception` + Mac `gk-ocr` helper), P図鑑 scraper and tile matcher + synthetic-trained YOLO11s icon detector, daily chores (`daily`, `fee`, `presents`, `missions`, `work`, `home`) and `contest`.

## M1 — Exam engine, road agent, memory ranker and console views (`done`)

- **Goal:** Play アイドルへの道 battles with a calibrated simulator and search policy, pick better memory sets, and inspect everything in the web console.
- **What is done:**
  - Compiled typed rule DB (`server/gk/exam/rules/`) with zero runtime text parsing.
  - Replay-calibrated battle simulator (92% play-score exact, 84% turn-score exact, 91% status exact across traces with customisations), exact added-turn (`ターン追加`) model, choice-point handling and resume replay (`traces.resume_state`).
  - Card customisation model and master renderer (`customs.py`), pinned `gakumasu-diff` master extractor (`masterdata.py`) and client version check (`mastercache.py`).
  - Exact integer stage % formula (`stagepct.py`, 0 misses across all reads) and ladder derivation, wired into the offline memory-set ranker (`memsets.py`) and `road-clear` (`memform.py`).
  - Common-random-numbers racing search (`race`) with parallel workers, per-turn fan projections, Emulator speculation cache and live search-ahead (`ahead.py`).
  - Two battle-timing passes (`timing.py`, `stage_time.py`, pipelined popup reads, overlapped SELECT and choice races, early-stop memory picker).
  - `gakumas-bench` evaluation harness and five console views: `Live` (with Battle assist and Action cursor), `P図鑑`, `Memories`, `Emulator` (with bench browser) and `Replays`.

---

## M2 — Dedicated Android phone over ADB (`next`)

- **Goal:** Replace DW-Proton/Xwayland with a dedicated Android phone over USB (or local TCP) ADB, behind a clean device backend, without breaking perception, actions or the console.
- **Work:**
  - Split `server/gk/gamehost/` behind a backend interface (`adb` primary, `x11` kept as legacy fallback until Android proves out): video capture, audio, input injection, app lifecycle (`am start` / `force-stop` / crash detection) and device health (battery, temperature, screen awake).
  - Stream H.264 straight from the phone via `scrcpy` server (passthrough to viewers with zero host re-encoding on default H.264, optional transcode only if a viewer asks for VP9/HEVC).
  - Replace direct X11 `XGetImage` in `server/gk/agent/frames.py` (`Grabber`) with a fast local frame feed from `gamehost` (latest decoded frame in shared memory or local socket/HTTP), so `gk-perception` and `gk-actions` no longer depend on X11.
  - Normalise phone aspect ratio, cutouts and letterbox bars into the canonical `540×960` game viewport (and map normalised taps back to device coordinates) so existing vision and road layouts keep working unchanged.
  - Replace X11 mouse-wheel scrolling (`Run.wheel`, zero fling) with calibrated touch drags that hold briefly before release so Unity lists scroll cleanly without inertial fling (`sweep_grid`, `map_list`, battle popups).
- **Done means:**
  - `Live` view streams smooth video (and audio if supported) and accepts human and action input from the Android phone.
  - `daily`, `contest` and a full `road-clear` stage run end to end on Android with no regressions in OCR, tile matching, hand taps or battle traces.
  - 24 h unattended uptime with zero unexplained game exits.
- **Dependencies:** M0.
- **Risks:**
  - Phone resolution/DPI and safe-area offsets shifting hard-coded pixel crops in `road.py`, `memories.py` and `zukan.py`. Crop to the exact active game rect and test every crop against captured Android frames before running actions.
  - Touch-drag fling momentum breaking list pagination and `scroll_shift`. Verify slow-release drags on the memory picker and battle popups first.
  - USB/ADB disconnects or battery swelling on a phone plugged in 24/7 (use charge-limit settings or smart plug, auto-reconnect in `gamehost`, and keep USB + TCP fallback).

## M3 — Master-compiled rules and 3★ アイドルへの道 for every idol (`in progress`)

- **Goal:** Clear every unlocked idol to 3★ through stages 1–27 on アイドルへの道 (as far as the account's memories allow), while closing the rule and fidelity gaps shared with produce.
- **Work:**
  - **Compile rules from pinned master data:** use `gakumasu-diff` (fetched at setup/update, kept out of git, verified by `mastercache.py`) to build cards, P items, P drinks, stage schedules and customisations directly. Retire the noisy OCR card/item overrides; keep P図鑑 scraping only for icon art and visual matching.
  - **Fix remaining engine & parser gaps** flagged by `divergence.py` and `gakumas-bench`:
    - `直接効果` trigger scoping (do not fire on P items, stage gimmicks or non-timer enchants; fixes the stage 19 スランプ bug and 76 bench problems).
    - Late-stage 16, 17, 23, 26 and 27 stage items/events (rarity filters, debuff-count conditions, 体力-consumed %, 低下状態回復, 緊張/回復無効).
    - Stage 26 (≥2 低下状態 at clear) and stage 27 (≤5 SSR in 除外) clear conditions in both simulator and search objective.
    - P drinks execution, `再演`, and the remaining choice-point card effects (free-play / deck-top picks).
    - Resolve the unexplained 葛城リーリヤ-24/22 divergence and calibrate idols where the sim is currently pessimistic (十王星南, 花海佑芽, 篠澤広).
  - **Live road reliability:** fix remaining crowded-hand partial reads and neighbouring-card misplays; confirm `キャンセル` on optional choice popups; add a batch multi-idol runner that catalogues memories, ranks sets and climbs stages to 3★ across all unlocked idols.
  - **Ranker accuracy:** fix the 32-rollout bias in `memsets.py` that under-ranks 集中 decks relative to 好印象 (either higher rollout budget on finalists or M4's fast engine).
- **Done means:**
  - `divergence.py` shows ≥95% play-score exact and ≥90% turn-score exact across all plans (センス, ロジック, アノマリー), with the stage 19 スランプ and リーリヤ-24 gaps closed.
  - `gakumas-bench` `idolroad` convertible problems jump from 11 clean to >90% clean (with master customisations applied in conversion).
  - Every unlocked idol reaches 3★ through her memory-limited ceiling (target: all stages 1–27 where memories can pass, with clear reach estimates showing which idols need fresh produce memories from M7).
- **Dependencies:** M1. M2 makes multi-idol unattended clearing practical.
- **Risks:**
  - Game updates changing master table schemas (`mastercache.py` detects drift; pin updates stay explicit).
  - Some idols simply lack strong enough memories for 3★ on stages 21 and 25–27 until M7 farms better ones — distinguish engine/search limits from memory limits via `road_estimate.py`.

## M4 — Compiled engine and deep search (`next`)

- **Goal:** Build a chess-engine-style search — fast, deep and selective, without brute force — that handles both late road stages and 20–30 card produce decks in under 0.5 s per decision.
- **Why:** Python `sim.py` (~35 µs/step) limits us to flat 1-ply Monte Carlo racing. Deeper algorithms (`plan`, `depth=2`, `gnrpa`) all lost to flat `race` in Python purely because Python cannot afford enough playouts. Hand-tuned linear `WEIGHTS` only exist for センス and undervalue multi-turn setups.
- **Work:**
  - **Compiled core (Rust via PyO3, or C++):** port `sim` and `search` to a native extension reading the same compiled JSON rule DB. Validate bit-for-bit against the Python test suite and every saved battle trace, then make the compiled core the single runtime engine so rules never diverge.
  - **Selective search over determinised worlds** (not brute force):
    - Deduplicate equivalent states and commutative card orders within a turn (transposition / turn-order pruning) and order moves by prior/killer heuristics.
    - Replace flat 1-ply rollouts with multi-ply tree or nested search over sampled draw-order worlds (benchmark determinised IS-MCTS/PUCT, iterative beam search and prior-guided GNRPA head-to-head on `gakumas-bench` at equal wall clock).
    - Sample unseen turn types per world and support all objectives cleanly (score, 1st-place rival target, stage 26/27 clear conditions, lesson clear + stamina preservation).
  - **Compact learned evaluator (NNUE-style):** train small, CPU-fast value and policy networks (per plan: センス, ロジック, アノマリー) from self-play and recorded battles. Evaluate leaves in microseconds so search can truncate deep trees instead of rolling every leaf to the last turn.
  - Wire the compiled engine into `memsets.py` (removing the greedy/32-rollout ranker gap) and `Emulator`.
- **Done means:**
  - ≥50× simulation throughput over Python `sim.py` on one core, 0 trace-replay regressions.
  - Matches or beats `hiro-gakumas-hero` on `gakumas-bench` `idolroad` (currently 0.569 reference) at ≤1 s/decision, and holds ≥95% of its 1 s score at 0.25–0.5 s/decision.
  - Handles 20–30 card decks (with P drinks and choice points) cleanly within a 0.5 s budget.
- **Dependencies:** M3 engine rule fixes (so we port clean mechanics, including `直接効果` and P drinks).
- **Risks:**
  - Maintaining two simulator implementations. Avoid this: keep Python `sim.py` only during migration as a parity oracle, then retire it once Rust passes every trace and unit test.
  - Hidden draw order caps the value of raw search depth in a single determinised world ("strategy fusion" / over-optimistic lines). Pair determinised search with a strong calibrated value evaluator rather than chasing extreme ply depth.
  - Value-net overfitting to road decks; train and validate across both road and produce-shaped (20–30 card) decks.

## M5 — Faster live play (`planned`)

- **Goal:** Cut live battle wall-clock time by 2–4× (a road stage from ~10–15 min down to ~3–5 min) so clearing all idols and running full produces are practical.
- **Work:**
  - **Drop redundant battle-setup scrolling (~49 s):** with master schedules, cached memory catalogues and known customisations, verify the battle state rather than scrolling 26 popup pages (所持スキルカード, Pアイテム, schedule) on every retry of the same stage and set.
  - **Narrow status-list reads (~5 s each):** use the `statuses T…: as the mirror` telemetry from `stage_time.py` to skip periodic every-4-turns reads when no unmodelled/random effect fired and the HUD matches the mirror.
  - **Replace fixed sleeps with fast state checks:** over M2's local frame buffer, detect settled hands, animations and tap confirmation cheaply (fast local ROI checks + selective OCR) instead of waiting on fixed 0.7–1.2 s sleeps and full-frame remote OCR hops.
  - **Sub-second think + search-ahead:** combine M4's <0.5 s search with `ahead.py`, so most same-turn and post-status-check plays have near-zero visible think time.
  - Check Android in-game speed/skip settings (animation speed, confirm toggles) and keep `stage_time.py` + `divergence.py` as regression checks.
- **Done means:**
  - Median road stage (18–20 turns, cached memory set) completes in ≤4–5 min (down from 13–15 min) with no increase in missed taps, partial hand reads or mirror divergence.
  - Within-turn play median drops from ~6.8 s to ≤2.5 s.
- **Dependencies:** M2 (fast local ADB frames), M3 (master-compiled stage data), M4 (fast search).
- **Risks:**
  - Tapping before animations finish causes neighbouring-card misplays or skipped clicks. Every sleep cut must be measured against `prev_landed` and `divergence.py` on real runs.
  - Skipping status reads can mask engine drift; always read on HUD mismatch, stage events, unparsed items and misplays.

## M6 — Produce simulator and card-pick brain (`planned`)

- **Goal:** Simulate and plan full produce runs offline — including lessons, exams, P drinks, weekly schedule picks, 相談/shop and dozens of card-pick decisions over 20–30 card decks.
- **Work:**
  - **Produce battle mode** in the compiled engine (M4): lessons (parameter caps, clear vs perfect clear, remaining stamina carried into the next week), P drinks (3-slot inventory, when to drink vs hold for exams), support-card / produce P items and produce exam gimmicks.
  - **Produce run model:** represent weekly state (week, scenario, Vo/Da/Vi stats and growth %, stamina, P points, drinks, P items, 20–30 card deck with upgrades/customisations, upcoming schedule options). Start with **定期公演『初』**, then extend to **N.I.A** and **H.I.F**.
  - **Card-pick and schedule policy** (no brute force over the full produce tree):
    - Score candidate card picks (3 cards + skip), upgrades, deletions and customisations by combining fast exam-engine rollouts of the resulting deck (marginal value on the upcoming mid/final exam + next lesson) with a compact run-level value heuristic (deck thinness, synergy tags, stamina budget, stat targets).
    - Score weekly schedule choices (Vo/Da/Vi lesson, おいこみ, 授業, 相談, 活動支給, おでかけ, 休む) and 相談/shop purchases against final evaluation rank targets (A+ / S / SS) and memory-farming goals.
  - **Benchmark:** evaluate produce battles on `gakumas-bench` `hajime`, `nia` and `hif` sets, and run offline end-to-end produce simulations.
- **Done means:**
  - `gakumas-bench` `hajime` (and `nia`/`hif` exam problems) convert cleanly and score competitively against `hiro-gakumas-hero` (0.734 on `hajime`, 0.371 on `hif`).
  - Offline produce policy completes simulated `初` runs consistently above target rank, with every card-pick decision completing in ≤1–2 s and logging its ranked rationale.
- **Dependencies:** M3 (master data for drinks, produce cards/items, scenarios), M4 (fast compiled engine).
- **Risks:**
  - Produce has far more mechanics than road (support events, drink tables, customisation point budgets, scenario-specific gimmicks). Scope strictly to **定期公演『初』** first; do not model N.I.A/H.I.F until `初` runs cleanly end to end.
  - Myopic card-pick scoring can undervalue early synergy pieces or over-bloat decks; validate deck size and final scores in full-run simulation, not single-battle deltas alone.

## M7 — Live autonomous produce runs (`planned`)

- **Goal:** Run full produce runs unattended on the live game — first **定期公演『初』**, then **N.I.A** and **H.I.F** — safely and resumable after any interruption.
- **Work:**
  - **Enforce guardrails in code first** (hard gate before starting any produce): central safety check in `gk-actions` blocking forbidden screens and buttons (jewel spend, stamina refills, gacha, shop purchases, conversion, おまかせ overwrite, and unticking 獲得量上昇アイテム unless explicitly requested).
  - **Produce navigation & screen readers:** 4-step produce setup (idol, support set + friend rental, memory set, start confirm), weekly schedule screen, lesson/exam battles (reusing the battle loop + P drink usage), card-pick and drink-pick modals, 相談/shop, dialogue/event choices (skip + choice selection), and end-of-run results / memory pick.
  - **Produce state mirror & resume:** persist produce state per week so a cancelled run or phone hiccup resumes cleanly from whatever screen the game is on.
  - **Live assist mode first:** support human-in-the-loop assist (agent ranks card picks and plays on `exam-live` with `source: "produce"` while user watches or confirms) before full unattended runs.
  - Record full produce traces (every week decision, card pick, battle trace and final evaluation) for replay and tuning.
- **Done means:**
  - Runs a full 定期公演『初』 produce from start to finish unattended with zero manual intervention, zero guardrail violations, and repeatable high-rank clears that produce usable memories.
  - Resumes cleanly if interrupted mid-week or mid-exam.
  - Extended to N.I.A and H.I.F once `初` is stable.
- **Dependencies:** M2 (stable Android host), M5 (fast battle play), M6 (produce brain), guardrails.
- **Risks:**
  - Huge UI surface area: one-off event popups, timed bonuses, unfamiliar modals and dialogue branches can stall a run. Mitigate with a generic "stop safely and alert console" fallback and recorded unknown-screen snapshots so each new modal is fixed once.
  - Real stamina cost per run (15–20 AP). Always verify new flows in assist mode and offline tests first.

## M8 — Web console for everyday workflows (`in progress`)

- **Goal:** Replace CLI-only scripts and SSH/journal inspection with Finder-style console pages (`web/AGENTS.md`) for almost everything.
- **Work** (shipped incrementally alongside M2–M7, reusing `BattleBoard`, `RuleView` and `common.tsx`):
  - **Road (`#/road`):** all-idol 1–27 star matrix from `road/scout/list.json`, reach estimates (`road_estimate`), memory-catalogue freshness, and one-click actions (scout, rank sets, climb to 3★).
  - **Produce (`#/produce`):** live and historical produce runs — week-by-week timeline, Vo/Da/Vi and stamina chart, current 20–30 card deck + drinks + items, and card-pick rankings showing why each card was taken or skipped.
  - **Diagnostics / Lab (`#/lab`):** replaces CLI `divergence.py`, `stage_time.py`, `bench.py`, `mastercache.py` and `customs_from_reads.py` — engine fidelity trends across traces, battle timing breakdowns, solver benchmark tables, and master-data pin status with one-click refresh.
  - **Queue & Host controls:** action queue (e.g. `daily` → `contest` → list of idols for `road-clear`, or repeated produce runs), guardrail switches, ADB device health / reconnect and OCR backend status right in the console.
- **Done means:**
  - Day-to-day play (starting queues, checking all-idol road progress, inspecting produce runs, checking trace fidelity/timing and refreshing master data) needs no terminal commands.
- **Dependencies:** Incremental — `Road` and `Diagnostics` can start now; `Produce` lands with M6/M7; device health lands with M2.
- **Risks:**
  - UI sprawl slowing down core engine work. Keep every new page a thin view over existing JSON files/routes; never duplicate simulation or parsing logic in TypeScript.

## M9 — Full stack on macOS (`optional`)

- **Goal:** Run the entire system (`gk-gateway`, `gk-gamehost` over ADB, `gk-perception`, `gk-actions`, compiled search) directly on macOS if we retire the headless Linux box.
- **Work:**
  - Add `launchd` user agents under `ops/launchd/` (generalising `tools/setup/mac-ocr.sh`) and make service/config paths OS-agnostic.
  - Run OCR locally on Apple Silicon inside `gk-perception` / `gk-actions` (eliminating the tailnet PNG hop) and pass through `scrcpy` H.264 directly (no VAAPI dependency).
  - Verify compiled Rust core (M4) builds and runs natively on `arm64-darwin`.
- **Done means:**
  - Plugging the Android phone into the Mac runs the full console, perception, actions and search with zero Linux box involved, documented end to end in [setup.md](setup.md).
- **Dependencies:** M2 (already decouples the stack from X11, Weston, Proton and PipeWire).
- **Risks:**
  - Keeping a Mac awake and USB ADB stable 24/7 (`caffeinate` / power settings).
  - Maintaining two host setups if Linux is kept live — pick one primary host once M9 is verified.

---

## What we are dropping

Explicit cuts from the old roadmap and current codebase:

- **Frame recorder (`gk-recorder`) and manual labeller page (old M2).** Saving 150 MB/h of WebP screenshots and hand-clicking perceptual-hash clusters is unnecessary. Deterministic JSONL battle/produce traces + the `Replays` view + synthetic detector training already cover debugging and data collection at a fraction of the cost.
- **Anchor-based screen recogniser and hand-cut digit templates (old M3).** Generic OCR + OpenCV cues + P図鑑 tile matching + YOLO icon detection already work without maintaining per-screen anchor crops. Keep small `refs/` icons only for glyphs OCR cannot read.
- **MobileNetV3 shadow-mode screen CNN (old M4).** Text/element predicates (`scene.py`) are easier to debug, need no labelled frame dataset, and are already accurate enough.
- **Behaviour cloning from human taps and live-game RL (old M5).** Replaced by the calibrated simulator, compiled deep search and compact self-play evaluators inside M4 and M6.
- **P図鑑 OCR as the primary rule database.** Once M3 compiles rules from pinned `gakumasu-diff` master data, stop hand-patching OCR card/item overrides.
- **Further DW-Proton / Xwayland / PipeWire investment.** Freeze the Proton backend in maintenance-only mode once M2 runs cleanly on Android. Do not spend more time chasing CrackProof exits, DXVK updates or X11 capture freezes.

---

## Guardrails

These still hold for every agent version, and must be enforced centrally in `gk-actions` before M7 (live produce):

- **Never spend paid currency or scarce items:** block purchases, gacha pulls, jewel-spending confirms, stamina-refill dialogs, パス購入, お仕事 短縮, サポート変換, メモリー変換 and おまかせ formation overwrites. On produce start confirm, leave 獲得量上昇アイテム unticked unless explicitly requested.
- **Fail safe:** stop after three failed recoveries in a row, save the offending frame and scene, and show why in the console.
- **Auditability:** every agent tap, card pick and decision is logged (audit log + JSONL trace) so any bad run can be replayed in the console.
