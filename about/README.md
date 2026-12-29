# About 学マス Agent

**学マス Agent** is an autonomous player and live AI advisor for *Gakuen Idolmaster* (学園アイドルマスター). It runs the game headlessly on a USB-connected Android phone over ADB (`gk-gamehost-adb`, `scrcpy-server v5.0.1`)—with the legacy DW-Proton/Xwayland stack kept as a fallback—reads every screen using vision and OCR, simulates battles in a compiled Rust engine, searches for strong card sequences using statistical racing and a distilled neural policy, and exposes everything through a live web console on `:7000`.

> Looking for reproducible machine setup, wire protocols, or low-level debugging notes? Those live in [`docs/`](../docs/architecture.md), which is written for coding agents and operators. This `about/` directory is written for humans.

## What it does today

- **Runs and streams the game headlessly:** Drives a USB-connected Android phone over ADB (`gk-gamehost-adb` + `scrcpy-server v5.0.1`, ~5 ms median Unix-socket frame grabs, native `1080×1920 → 540×960` framing, passthrough H.264 + Opus audio, and zero-fling touch injection), with the DW-Proton/Xwayland GPU display kept as a legacy fallback.
- **Handles daily chores and Contest:** Collects 活動費, claims presents and missions, rotates お仕事 slots, and runs skipped-stage コンテスト battles.
- **Knows the player's inventory:** Scrapes every owned support card (level, limit breaks) and memory (idol, stats, abilities, cards, P-items) read-only into masterdata ids for loadout search.
- **Plays アイドルへの道 (Idol Road) end to end:** Catalogues an idol's memories, ranks memory sets offline with 128-rollout simulations, plays live stages with search-ahead and fixed-deal exploitation, and records full battle traces for replay.
- **Drives a compiled Rust battle engine & distilled AI:** Compiles master card, item, and P-drink data into typed rules (163/163 clean `idolroad` coverage), runs CRN racing search and known-deal beam search in Rust, and pairs them with the `q_v2` distilled rollout MLP—beating `hiro-gakumas-hero` on `gakumas-bench` `idolroad` at 0.25 s per decision.
- **Brings up guarded 定期公演『初』 レジェンド Produce automation:** Evaluates card picks, upgrades, deletions, and P drinks in milliseconds via coupled-deal Rust rollouts, hands lessons and exams off to the battle loop, and enforces hard safety guardrails against accidental jewel spends or destructive taps.
- **Inspects everything in a Finder-style web console:** Live streaming + Battle assist overlay, all-idol Road matrix (`#/road`), Produce run inspector (`#/produce`), P図鑑 and Memory browsers, interactive Emulator, Trace Replays, Engine Lab (`#/lab`), and Host health (`#/host`).

Read the [third Agitato campaign review](agitato-third-review.md) for the SS+ result, the near miss at SSS and the next scoring tests.

## Recent Produce milestones (Waves 14C–37, Live Runs #4–#11)

- **All-Time Record (`葛城リーリヤ【Agitato】`, `初` Legend `センス`, Run #10):** **`SSS` — `評価値 21,744`** (Midterm 1st **`76,761 Pt`**, Final 1st **`467,530 Pt`**, **`5/5` PERFECT**, **`0 Pt` mirror error across all 7 battles**, `35/35` lifted cards verified, 48-deal MC `507k–523k` / `81.25% SSS`). Promoted CRN-verified loadout: Arm C (`#115 シュプレヒコール+`, `#9`, `#10`, `#21`) in `/media/gakumas/data/produce/loadout_agitato.json` (**`19,261`** mean, **`70% >=SS+`**, **`44% >=SSS`**).
- **All-Time `白線` Record (`葛城リーリヤ【白線】`, `初` Legend `ロジック 好印象`, Run #11):** **`SS+` — `評価値 18,289`** (Midterm 1st **`28,997 Pt`**, Final 2nd **`278,100 Pt`** via guarded free `再挑戦`, `5,113` post-Final stats, `21 R+`). Promoted CRN-verified loadout: Wave 33A Arm H2 (`#35`, `#38`, `#113 オトメゴコロ+`, `#121`) in `/media/gakumas/data/produce/loadout_hakusen.json` (**`+559.0 ± 236.9`**, `t=+2.36`, `p=0.0223`, `33W–17L`, `98%` Final pass).
- **Waves 30–37 engine, search & controller milestones:**
  - Live production runs use `GK_TERMINAL_EFFORT=balanced` with adaptive paired-SE deal refinement (`16 → 32 → 48` retaining `base_rep`, Wave 33B).
  - `gk-exam` parity fixes: `RepeatEntry::turns`/`fresh` expiration, `王者の風格` delayed seal + dimmed-hand guard, and Wave 36D Logic `好印象` parity (`好調`/`絶好調`/`集中`/`熱意` excluded from `好印象` scoring, no T4 gimmick on SP lessons, top-level card `Effect::If` pre-effect bitmask — bringing Run #11 Midterm to **`0 Pt` error** and lifting `白線` 50-run CRN `p90 +1,057`, `>=SSS 10% → 16%`).
  - Wave 34A (`contest.py` `0/5` exhausted-lobby exit + W17 exam-excluded `基本` pruning under active `remove_basic`), Wave 36A (multi-copy trained card fallback, Turn-1 opening `X → X+` upgrade promotion, calibrated `POLICY[RETRY-03]` free daily retry for `18,000 <= eval < 20,000`), and Wave 37A (optional `q_v2.npz` with Heuristic fallback + unified Logic `好印象` Heuristic bypass, backed by Wave 37 ablations showing pure Heuristic matches or beats `q_v2.npz` on Sense and Logic `好印象` while running **`8.8%–20.1%` faster** per live Final Exam decision).
- **Earlier baseline milestones (Waves 14C–21C):** Wave 14C Agitato **`SS 16,031`** (`3.11×` Battle OCR speedup), Wave 15 first Logic `白線` **`SS 16,543`**, and Waves 21A–C `produce_sim` live-parity calibration (`max_stamina = 45`, `base_sp_rate = 0.10`; see [docs/architecture.md](../docs/architecture.md#waves-3037-benchmarks-parity--live-run-records-runs-411)).
- **Full wave progress log:** See [docs/waves/README.md](../docs/waves/README.md) for the reverse-chronological wave index, CRN results, and per-wave step reports.
- **Live Produce run index:** See [docs/runs/README.md](../docs/runs/README.md) for the reverse-chronological table of live `初` Legend runs, personal bests, and key highlights.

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
                                                     │   pick, master)    │
                                                     │ • gk-produce-ui    │
                                                     │   (guard, screen)  │
                                                     │ • gk-py (bindings) │
                                                     └────────────────────┘
```

## Component guide

Read any component on its own—each page explains what it does, how it works, and why key design choices were made:

| Component | What it covers |
|---|---|
| [Display & Game Host](display-and-gamehost.md) | Primary Android ADB backend (`gk-gamehost-adb`, `scrcpy-server v5.0.1`, headless Unix-socket `Grabber` at ~5 ms median, `1080×1920 → 540×960` framing), plus legacy headless Weston/Xwayland + DW-Proton stack. |
| [Perception](perception.md) | Headless Unix-socket (~5 ms) or X11 frame grabbing, RapidOCR (+ optional Apple Silicon Mac helper), generic UI element detection, P図鑑 tile matching, and YOLO11s icon detection. |
| [Exam Engine](exam-engine.md) | Shared Rust workspace (`gk-rules`, `gk-exam`, `gk-py`), `gakumasu-diff` master-data compilation, 163/163 `idolroad` rule coverage, and exact backward Fisher–Yates reshuffle modeling. |
| [Search & ML](search-and-ml.md) | Common-random-numbers (CRN) racing search, known-deal multi-turn beam search, the `q_v2` distilled rollout MLP, and `gakumas-bench` results vs `hiro-gakumas-hero`. |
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
| [Public Release Spec](../docs/public-release.md) | Two-piece public release architecture (100% static CRN Computed Wiki + client-side WASM Personalized Optimizer, and strictly read-only Android `MediaProjection` companion scanner), `box_v1` export schema, and PR1–PR4 roadmap. |
| [Roadmap](roadmap.md) | Milestones M1–M5, what is done vs in flight, the move to an Android ADB host, and the long-term shared-Rust mobile companion direction. |
