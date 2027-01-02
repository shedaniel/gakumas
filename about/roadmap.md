# Roadmap

*Back to [About overview](README.md). Detailed exit criteria and workstreams: [docs/roadmap.md](../docs/roadmap.md).*

The long-term goal is an unattended agent that plays complete **プロデュース (Produce)** runs from start to finish at high grades—while also handling daily chores, Contest, and アイドルへの道—and a shared Rust core that can also power a lightweight, read-only mobile companion overlay.

## Milestones (M1–M5)

| Milestone | Status | What it delivers |
|---|---|---|
| **M1 — Headless host, dailies & road baseline** | `done` | Headless Weston + Xwayland + DW-Proton streaming host, RapidOCR + YOLO11s perception, daily chores & skipped-stage Contest, calibrated battle simulator, 128-rollout memory ranker, fixed-deal road play, and the initial 5 console views. |
| **M2 — Android ADB host, master rules & full Road** | `in flight` | Android ADB backend live (`gk-gamehost-adb`, `scrcpy-server v5.0.1`, headless Unix-socket `Grabber` at ~5 ms median, `1080×1920 → 540×960` framing, `#/host` ADB device health) eliminating overnight Proton/CrackProof exits; master-compiled rules (163/163 `idolroad` ok, 33/33 P drinks done); `#/road`, `#/lab`, and `#/host` console views shipped; Idol Road Stage 24 cleared at **`1,326,124 Pt`**; finishing 48 h stability and full 3★ Road climbs. |
| **M3 — Rust battle engine, search & fast deck eval** | `in flight` | Single shared Rust core (`crates/`) running ~127× faster than Python; tuned per-plan heuristic rollouts (retiring legacy `q_v2.npz` in Wave 72A while retaining opt-in `distill.rs` for future `q_v3` models); nested 2-ply expectimax & exact endgame search; known-deal beam search; sub-100 ms coupled-deal Produce deck evaluation. |
| **M4 — Autonomous `定期公演『初』 レジェンド` produce** | `in flight` | Shared Rust `gk-produce` + `gk-produce-ui` core, thin `produce.py` desktop loop, `#/produce` dashboard (live-ops `予測評価値` via Wave 69A), lossless terminal deduplication (Wave 69B), and Live Runs #1–#43 completed across 14 idols with `0` guardrail violations — hitting all-time **`SSS+ 23,070`** on `葛城リーリヤ【Agitato】` (`センス 好調`, Run #22), **`SSS 21,450`** on `氷渡香名江【メタモルフォーゼ】` (`センス 集中`, Run #29), **`SS+ 19,064`** on `藤田ことね【ガラクタロード】` (`ロジック やる気`, Run #41), **`SS+ 18,960`** on `葛城リーリヤ【白線】` (`ロジック 好印象`, Run #12; **`5,208` stat PB** & **`72.5m`** active in Run #42), **`SS 17,640`** on `藤田ことね【世界一可愛い私】` (`ロジック 好印象`, Run #40 — first **1-seg `100%` active** run in **`1h 12m` IRL / `Battle 23.3m`**), **`SS 16,977`** on `花海佑芽【The Rolling Riceball】` (`ロジック やる気`, Run #15), and **`59.1m` active** speedrun records (Runs #36–#37). |
| **M5 — Continuous multi-scenario farming (`初`, `N.I.A`, `H.I.F`)** | `planned` | Expand Produce automation to N.I.A and H.I.F, run AP-paced 24/7 schedules that feed newly farmed memories back into Road climbs and Contest squads, optional single-box macOS host, and public release packaging (PR1–PR4). |

## Why this sequence

1. **Stabilize the host before multi-hour farming:** DW-Proton suffers occasional silent exits under CrackProof. Moving to a dedicated Android phone over ADB removes Xwayland, Weston, and Proton from the hot path and frees CPU/GPU on the box.
2. **Compile master rules once, port to Rust once:** Compiling cards, P items, P drinks, and customisations from pinned `gakumasu-diff` master data before finalizing the Rust engine avoided porting OCR workarounds and rule bugs twice.
3. **Fast Rust rollouts before deep trees:** Benchmarks showed that simulation throughput and rollout quality matter far more than raw tree depth in Python. With Rust + tuned per-plan heuristics in place, both live battle search and Produce deck-building decisions run in fractions of a second.
4. **Ship one Produce scenario safely before scaling:** `定期公演『初』 レジェンド` exercises every Produce loop (weekly schedule, lessons, card picks/upgrades/deletions, P drinks, 相談, 中間/最終 exams) behind `ProduceGuard` before adding N.I.A and H.I.F mechanics.

## One shared Rust core — desktop automation & mobile companion

To avoid maintaining two separate codebases as the project grows, all portable domain logic converges into `crates/`:

- **Shared core (`crates/`, Rust):** Split across `gk-rules` (master rules), `gk-exam` (battle simulator, search, and `distill.rs` distilled ML policy inference), **`gk-produce`** (`master.rs` masterdata, `pick.rs` produce decision/scoring, `sim.rs` offline emulator & terminal search, `box_v1.rs` interchange codec), **`gk-produce-ui`** (`guard.rs` safety guardrails, `screen.rs` pure OCR-box → structured-screen classification/parsing, `training_receipt.rs`, `event.rs`), and eventually ONNX-based HUD/icon perception (`ort`). Exposed via **`gk-py` (PyO3)** to desktop Python, **`gk-wasm` (`wasm-bindgen`)** to browser Web Workers, and **`gk-ffi` (C-ABI / JNI)** to Android.
- **Desktop automation & prototyping (`server/gk/` + `web/`):** Python is reserved for thin host/gateway/action glue (`gk-gamehost`, `gk-gateway`, `gk-actions`, X11/ADB transport, live tap loops) and **quick prototyping** against live screens, alongside the TypeScript web console (`web/`). Once a Python prototype stabilizes, its pure domain/decision/parsing logic is ported into `crates/` and the duplicate Python code is retired (just as `sim.py` and `search.py` were retired into `gk-exam`).
- **Public Release two-piece stack (`site/` + `android/`, Waves 68A–69C; full spec in [docs/public-release.md](../docs/public-release.md)):**
  - **100% static Computed Wiki & Client-Side WASM Optimizer (`site/`):** Runs `crates/gk-wasm` (**`1.62 MiB` gzipped** + **`0.36 MiB` (`375 KB`) gzipped** masterdata bundle exported by `tools/export_wasm_bundle.py`) in browser Web Workers, reads offline CRN sweep datasets generated by `tools/build_computed_wiki.py`, and imports a player's inventory locally via `#box=v1.<payload>` (never sent to any server, with zero manual card/ability ticking UI).
  - **Strictly read-only Android Companion Scanner (`android/` + `crates/gk-ffi`):** A passive `MediaProjection` scanner that watches as the human user scrolls their Supports, Memories, and Idols, runs the shared Rust `gk-produce-ui` / `gk-produce` parser via `crates/gk-ffi` (JNI/C-ABI), and exports a `#box=v1.<payload>` deep-link directly into the static optimizer—declaring **zero** `AccessibilityService`, **zero** input-injection permissions, and **zero** `INTERNET` permission.
