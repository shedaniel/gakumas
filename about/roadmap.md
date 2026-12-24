# Roadmap

*Back to [About overview](README.md). Detailed exit criteria and workstreams: [docs/roadmap.md](../docs/roadmap.md).*

The long-term goal is an unattended agent that plays complete **プロデュース (Produce)** runs from start to finish at high grades—while also handling daily chores, Contest, and アイドルへの道—and a shared Rust core that can also power a lightweight, read-only mobile companion overlay.

## Milestones (M1–M5)

| Milestone | Status | What it delivers |
|---|---|---|
| **M1 — Headless host, dailies & road baseline** | `done` | Headless Weston + Xwayland + DW-Proton streaming host, RapidOCR + YOLO11s perception, daily chores & skipped-stage Contest, calibrated battle simulator, 128-rollout memory ranker, fixed-deal road play, and the initial 5 console views. |
| **M2 — Android ADB host, master rules & full Road** | `in flight` | Android ADB backend live (`gk-gamehost-adb`, `scrcpy-server v5.0.1`, headless Unix-socket `Grabber` at ~5 ms median, `1080×1920 → 540×960` framing, `#/host` ADB device health) eliminating overnight Proton/CrackProof exits; master-compiled rules (163/163 `idolroad` ok, 33/33 P drinks done); `#/road`, `#/lab`, and `#/host` console views shipped; finishing 48 h stability and full 3★ Road climbs. |
| **M3 — Rust battle engine, distilled policy & fast deck eval** | `in flight` | Single shared Rust core (`crates/`) running ~127× faster than Python; `q_v2` distilled rollout MLP beating `hiro-gakumas-hero` on `idolroad` at 0.25 s (`0.6490` pure / `0.6810` hybrid / `0.7058` at 256 rollouts); known-deal beam search; sub-100 ms coupled-deal Produce deck evaluation. |
| **M4 — Autonomous `定期公演『初』 レジェンド` produce** | `in flight` | Shared Rust `gk-produce` + `gk-produce-ui` core, thin `produce.py` desktop loop, `#/produce` dashboard, and Live Runs #1–#11 completed on live `初` レジェンド with 0 guardrail violations — hitting all-time **`SSS 21,744`** on `葛城リーリヤ【Agitato】` (`センス`, Run #10) and **`SS+ 18,289`** on `葛城リーリヤ【白線】` (`ロジック 好印象`, Run #11); scaling to sustained unattended multi-idol runs. |
| **M5 — Continuous multi-scenario farming (`初`, `N.I.A`, `H.I.F`)** | `planned` | Expand Produce automation to N.I.A and H.I.F, run AP-paced 24/7 schedules that feed newly farmed memories back into Road climbs and Contest squads, optional single-box macOS host, and an optional standalone Android suggestion overlay. |

## Why this sequence

1. **Stabilize the host before multi-hour farming:** DW-Proton suffers occasional silent exits under CrackProof. Moving to a dedicated Android phone over ADB removes Xwayland, Weston, and Proton from the hot path and frees CPU/GPU on the box.
2. **Compile master rules once, port to Rust once:** Compiling cards, P items, P drinks, and customisations from pinned `gakumasu-diff` master data before finalizing the Rust engine avoided porting OCR workarounds and rule bugs twice.
3. **Fast Rust + distilled rollouts before deep trees:** Benchmarks showed that simulation throughput and rollout quality matter far more than raw tree depth in Python. With Rust + `q_v2` in place, both live battle search and Produce deck-building decisions run in fractions of a second.
4. **Ship one Produce scenario safely before scaling:** `定期公演『初』 レジェンド` exercises every Produce loop (weekly schedule, lessons, card picks/upgrades/deletions, P drinks, 相談, 中間/最終 exams) behind `ProduceGuard` before adding N.I.A and H.I.F mechanics.

## One shared Rust core — desktop automation & mobile companion

To avoid maintaining two separate codebases as the project grows, all portable domain logic converges into `crates/`:

- **Shared core (`crates/`, Rust):** Split across `gk-rules` (master rules), `gk-exam` (battle simulator, search, and `distill.rs` distilled ML policy inference), **`gk-produce`** (`master.rs` masterdata, `pick.rs` produce decision/scoring, `sim.rs` offline emulator & terminal search), **`gk-produce-ui`** (`guard.rs` safety guardrails, `screen.rs` pure OCR-box → structured-screen classification/parsing, `training_receipt.rs`, `event.rs`), and eventually ONNX-based HUD/icon perception (`ort`). Exposed via **`gk-py` (PyO3)** to desktop Python and **JNI/UniFFI** to mobile.
- **Desktop automation & prototyping (`server/gk/` + `web/`):** Python is reserved for thin host/gateway/action glue (`gk-gamehost`, `gk-gateway`, `gk-actions`, X11/ADB transport, live tap loops) and **quick prototyping** against live screens, alongside the TypeScript web console (`web/`). Once a Python prototype stabilizes, its pure domain/decision/parsing logic is ported into `crates/` and the duplicate Python code is retired (just as `sim.py` and `search.py` were retired into `gk-exam`).
- **Optional mobile "lite" companion (`android/`, Kotlin):** A thin, **read-only** suggestion overlay (`MediaProjection` + `SYSTEM_ALERT_WINDOW`, deliberately avoiding `AccessibilityService` to stay clear of anti-tamper risk). "Lite" mode is simply a tighter runtime budget knob (e.g., `150 ms` vs `1500 ms` on desktop) calling the exact same Rust engine via JNI/UniFFI and versioned data pack—no duplicated rules or perception code.
