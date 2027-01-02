# About 学マス Agent

**学マス Agent** is an autonomous player and live AI advisor for *Gakuen Idolmaster* (学園アイドルマスター). It runs the game headlessly on a USB-connected Android phone over ADB (`gk-gamehost-adb`, `scrcpy-server v5.0.1`)—with the legacy DW-Proton/Xwayland stack kept as a fallback—reads every screen using vision and OCR, simulates battles in a compiled Rust engine, searches for strong card sequences using statistical racing and a distilled neural policy, and exposes everything through a live web console on `:7000`.

> Looking for reproducible machine setup, wire protocols, or low-level debugging notes? Those live in [`docs/`](../docs/architecture.md), which is written for coding agents and operators. This `about/` directory is written for humans.

## What it does today

- **Runs and streams the game headlessly:** Drives a USB-connected Android phone over ADB (`gk-gamehost-adb` + `scrcpy-server v5.0.1`, ~5 ms median Unix-socket frame grabs, native `1080×1920 → 540×960` framing, passthrough H.264 + Opus audio, and zero-fling touch injection), with the DW-Proton/Xwayland GPU display kept as a legacy fallback.
- **Handles daily chores and Contest:** Collects 活動費, claims presents and missions, rotates お仕事 slots, and runs skipped-stage コンテスト battles.
- **Knows the player's inventory:** Scrapes every owned support card (level, limit breaks) and memory (idol, stats, abilities, cards, P-items) read-only into masterdata ids for loadout search.
- **Plays アイドルへの道 (Idol Road) end to end:** Catalogues an idol's memories, ranks memory sets offline with 128-rollout simulations, plays live stages with search-ahead and fixed-deal exploitation, and records full battle traces for replay.
- **Drives a compiled Rust battle engine & search AI:** Compiles master card, item, and P-drink data into typed rules (163/163 clean `idolroad` coverage), runs CRN racing search, nested 2-ply expectimax, exact endgame search, and known-deal beam search in Rust using tuned per-plan heuristic rollouts by default (with optional distilled MLP support in `distill.rs`).
- **Brings up guarded 定期公演『初』 レジェンド Produce automation:** Evaluates card picks, upgrades, deletions, and P drinks in milliseconds via coupled-deal Rust rollouts, hands lessons and exams off to the battle loop, and enforces hard safety guardrails against accidental jewel spends or destructive taps.
- **Inspects everything in a Finder-style web console:** Live streaming + Battle assist overlay, all-idol Road matrix (`#/road`), Produce run inspector (`#/produce`), P図鑑 and Memory browsers, interactive Emulator, Trace Replays, Engine Lab (`#/lab`), and Host health (`#/host`).

Read the [third Agitato campaign review](agitato-third-review.md) for the SS+ result, the near miss at SSS and the next scoring tests.

## Recent Produce, Road & Public Release milestones (Waves 14C–77, Live Runs #1–#43)

- **All-Time Overall PB (`葛城リーリヤ【Agitato】`, `初` Legend `センス 好調`, Run #22):** **`SSS+` — `評価値 23,070`** (first `SSS+` ever; Midterm 1st **`99,312 Pt`**, Final 1st **`617,667 Pt`** on Attempt 1 with `0` retries, post-Final stats **`5,469`**, `0017 + 0093` LB4 `loadout_agitato.json`).
- **Per-Idol PBs across 14 completed `初` Legend idols (`0` guardrail violations):** **`SSS` / `21,450`** on `氷渡香名江【メタモルフォーゼ】` (`センス 集中`, Run #29, Midterm 1st `52,785 Pt`, Final 1st `457,267 Pt`), **`SS+` / `19,064`** on `藤田ことね【ガラクタロード】` (`ロジック やる気`, Run #41, Midterm 1st `57,883 Pt`, Final 2nd `366,711 Pt`, `0` retries), **`SS+` / `18,960`** on `葛城リーリヤ【白線】` (`ロジック 好印象`, Run #12; plus **`5,208` post-Final stat PB** and **`72.5m` active** in Run #42), **`SS` / `17,640`** on `藤田ことね【世界一可愛い私】` (`ロジック 好印象`, Run #40 — first **1-segment `100%` active** zero-pause run in **`1h 12m` IRL / `Battle 23.3m`**), and **`SS` / `16,977`** on `花海佑芽【The Rolling Riceball】` (`ロジック やる気`, Run #15).
- **Speed & Idol Road milestones:**
  - New `初` レジェンド speed records: **`59.1m` active** (Runs #36 & #37, `memory=finish`), **`71.7m` active / `1h 12m` IRL (1 seg, `100%` active)** and **`Battle 23.3m`** in Run #40, **`72.5m` active** on `白線` (Run #42), and **`Think 16.4m–16.8m`** on full-reroll runs (down from `100m+` active / `43.9m` Think earlier in the series).
  - **Idol Road Stage 24 cleared at `1,326,124 Pt`**, alongside Waves 66C–67C hardening of Road `選択` copy overlays and post-stage ranking/clear exits.
- **Waves 64–77 engine, console & live-ops highlights:**
  - **Live-ops web `予測評価値` (Wave 69A):** The web console's weekly forecast now derives directly from live ops (`produce_terminal` W1–W17 and `produce_final_retry` W18) with zero separate web-only background predictor.
  - **Lossless terminal option deduplication (Wave 69B):** `terminal.py` deduplicates provably identical post-action states (matching drink multisets, duplicate card offers, and label-only event duplicates while failing closed on active `DrinkGet` triggers), cutting deduplicated states by `-36.7%` options (`1.17×` faster) with `+0.0000` Eval delta.
  - **Battle, HUD & Guard hardening (Waves 64–77):** Core-ROI `pixel_stable` battle settle (`89.1%` accept rate, `0%` false accepts), slots-first hand reads, merged-HUD & icon-trimmed stat recovery, `rental_picker` refresh/verify gates, `特別指導` receipt & blurred-HUD exit hardening, `相談` card-receipt & cross-kind tile guards, bounded anchor-relative `Pドリンク所持上限` overflow scrolling, post-`再挑戦` battle intro transitions, capability-based `AccountGuard` rollout, and hermetic saved-pause regression replays.
- **Public Release two-piece stack (Waves 68A–69C):**
  - **100% static Computed Wiki & client-side WASM Optimizer (`site/`):** Compiles the shared Rust core to `wasm32-unknown-unknown` (`crates/gk-wasm`, **`1.62 MiB` gzipped** + **`0.36 MiB` (`375 KB`) gzipped** masterdata bundle), pairs it with the compact `#box=v1.<payload>` codec (`box_v1`) and offline CRN Computed Wiki generator (`tools/build_computed_wiki.py`), and runs completely in the browser with zero backend compute and zero manual card/ability ticking UI.
  - **Strictly read-only Android Companion Scanner (`crates/gk-ffi` + `android/`):** Passive `MediaProjection` scanner over the shared Rust parser/resolver with **zero** `AccessibilityService`, **zero** game input injection, and **zero** `INTERNET` permission.
- **Full progress & run logs:** See [docs/waves/README.md](../docs/waves/README.md) for the reverse-chronological wave index and [docs/runs/README.md](../docs/runs/README.md) for all 43 live `初` Legend runs and personal bests.

## Which decisions still rely on estimates?

The [decision checklist](../docs/decision-policy.md#replacement-checklist) shows where fixed priorities or limits can hide a stronger move. Each entry links to the decision and describes the comparison needed to replace it. Test one change at a time on the same starting positions, then confirm the result on fresh runs. Account protections and the rules of play always apply.

## How the pieces fit together

```
┌─────────────────────────────────────────────────────────────────────────┐
│                       Web Console (:7000, React)                        │
│  Live + Battle Assist · Road · Produce · P図鑑 · Memories · Lab · Host  │
└──────────────────────────▲──────────────────────────┬───────────────────┘
                           │ WebSockets & REST        │ actions / taps
                  ┌────────┴──────────────────────────▼─────────┐
                  │         Gateway & Queue (gk-gateway)        │
                  └────▲─────────────────▲─────────────────▲────┘
                       │ video/audio/tap │ scene/elements  │ runs/traces
       ┌───────────────┴───┐     ┌───────┴───────┐   ┌─────┴──────────────┐
       │ Display & Host    │     │ Perception    │   │ Agents (gk-actions)│
       │ gk-gamehost-adb   │────▶│ gk-perception │──▶│ • Daily / Contest  │
       │ (scrcpy v5.0.1)   │sock │ RapidOCR +    │   │ • Road Agent       │
       │ or legacy X11/DMM │~5ms │ YOLO11s icons │   │ • Produce Agent    │
       │                   │     │ (+ Mac helper)│   │   + Safety Guard   │
       └───────────────────┘     └───────────────┘   └─────────┬──────────┘
                                                               │ PyO3
                                                     ┌─────────▼──────────┐
                                                     │ Rust Core (crates/)│
                                                     │ • gk-rules (AST)   │
                                                     │ • gk-exam (sim,    │
                                                     │   race, beam, MLP) │
                                                     │ • gk-produce (sim, │
                                                     │   pick, box_v1)    │
                                                     │ • gk-produce-ui    │
                                                     │   (guard, screen)  │
                                                     │ • gk-py / gk-wasm  │
                                                     │   / gk-ffi         │
                                                     └────────────────────┘
```

## Component guide

Read any component on its own—each page explains what it does, how it works, and why key design choices were made:

| Component | What it covers |
|---|---|
| [Display & Game Host](display-and-gamehost.md) | Primary Android ADB backend (`gk-gamehost-adb`, `scrcpy-server v5.0.1`, headless Unix-socket `Grabber` at ~5 ms median, `1080×1920 → 540×960` framing), plus legacy headless Weston/Xwayland + DW-Proton stack. |
| [Perception](perception.md) | Headless Unix-socket (~5 ms) or X11 frame grabbing, RapidOCR (+ optional Apple Silicon Mac helper), generic UI element detection, P図鑑 tile matching, and YOLO11s icon detection. |
| [Exam Engine](exam-engine.md) | Shared Rust workspace (`gk-rules`, `gk-exam`, `gk-py`), `gakumasu-diff` master-data compilation, 163/163 `idolroad` rule coverage, and exact backward Fisher–Yates reshuffle modeling. |
| [Search & ML](search-and-ml.md) | Common-random-numbers (CRN) racing search, nested 2-ply & exact endgame search, tuned per-plan heuristic rollouts, opt-in distilled MLP architecture (`distill.rs`), and `gakumas-bench` results. |
| [Road Agent](road-agent.md) | アイドルへの道 automation (`road-play`, `road-clear`), memory-set ranking, fixed-deal exploitation, battle timing optimizations, and live Stage-24 performance. |
| [Next Legend run](next-run-readiness.md) | What changed after Lilja’s second campaign, the 512-run results and what remains unverified. |
| [Produce readiness](produce-readiness.md) | Interruptions in the second Agitato campaign, what the offline replays prove and where unattended play remains unverified. |
| [Produce Agent](produce-agent.md) | 定期公演『初』 レジェンド automation (`produce.py`), coupled-deal & full-campaign terminal Rust scoring (`gk-produce`, Wave 10 multi-tier screening & visit caching), unified OCR normalization, and anchor-scoped hard safety guardrails (`guard.rs`). |
| [Agitato campaign validation](agitato-validation.md) | Passes, grades and medal qualification across independent slot 20 campaigns and matched policy tests. |
| [Weekly activity comparison](agitato-activities.md) | Which activities compete and how supplies, rest and an outing fared in 24 matched low-budget futures. |
| [Agitato redraw study](agitato-rerolls.md) | Matched full runs with zero or five redraws and a fresh replication. |
| [Agitato final timing](agitato-activation.md) | What early 最高傑作 contributes and whether reserving 好調 or a drink improves the grade. |
| [Agitato support receipts](agitato-supports.md) | The six equipped supports, fixed bonuses, observed triggers and lesson sensitivity. |
| [Agitato card screening](agitato-offer-check.md) | How often short rankings lose strong W15 and W16 offers, and which choices held up under turn search. |
| [Adaptive card screening](agitato-adaptive.md) | Whether extra deals on close offers improve consistency or the chance of SS+ at a comparable cost. |
| [Agitato criteria and turn order](agitato-criteria.md) | Idol-specific exam weights, the Dance shortfall and paired week 16 choices. |
| [Support level priorities](agitato-support-levels.md) | Current star limits, EXP gaps and tradeoffs for the owned Agitato support cards. |
| [Agitato search student](agitato-student.md) | How well a small model predicts searched moves and scores on two held-out final decks. |
| [Agitato search comparison](agitato-search.md) | What changes when the same deals use the fast policy or search. |
| [Agitato medal comparison](agitato-medal.md) | The 21-card threshold, paired finals and the early-shop test across whole campaigns. |
| [手毬 video ledger](hajime-video-ledger.md) | All 18 weeks of 愛幸P’s 23,565 run, with timestamps, lesson rewards and growth sources. |
| [Agitato memory review](agitato-memory-review.md) | Which of 177 memories can help before W10 and what each choice displaces in the final. |
| [Agitato weekly stats](agitato-week-ledger.md) | Recorded progression, simulation controls and comparable per-lesson gains for 手毬 and 麻央. |
| [Second Agitato run](agitato-second-review.md) | Why five basics remained, the weekly decisions and what the exam evidence establishes. |
| [Inventory Scrape](inventory-scrape.md) | Read-only scrape of every owned support card and memory (`inventory-supports`, `inventory-memories`) into masterdata-snapped JSON for loadout choice, with guarded taps and drift-free list sweeping. |
| [Gateway & Console](gateway-and-console.md) | Starlette hub (`gk-gateway`), FIFO action queue (`gk-actions`), per-viewer adaptive streaming, and the `:7000` web console (`#/road`, `#/produce`, `#/lab`, `#/host`, and more). |
| [Public Release Spec](../docs/public-release.md) | Two-piece public release architecture and shipped Waves 68A–69C stack (`crates/gk-wasm` `1.62 MiB` gzipped + `0.36 MiB` masterdata bundle, `box_v1` codec, `tools/build_computed_wiki.py`, 100% static `site/` Computed Wiki & WASM Optimizer, and `crates/gk-ffi` + read-only `android/` `MediaProjection` scanner). |
| [Roadmap](roadmap.md) | Milestones M1–M5, what is done vs in flight, the move to an Android ADB host, and the long-term shared-Rust mobile companion direction. |
