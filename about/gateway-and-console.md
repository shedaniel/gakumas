# Gateway & Web Console

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Wire protocol](../docs/architecture.md#wire-protocol), [§ Console](../docs/architecture.md#console), [§ Streaming](../docs/architecture.md#streaming).*

Everything in the system—game video/audio, touch input, OCR scenes, automated runs, battle live feeds, and offline diagnostics—flows through a single hub (`gk-gateway`) and surfaces in a React web console on `:7000` (or HTTPS `:7443` via `tailscale serve`).

## The gateway hub (`gk-gateway`)

Built on Starlette and uvicorn (`server/gk/gateway/app.py`), `gk-gateway` has no login layer by design because it is only exposed on the private tailnet. It connects four kinds of clients over WebSockets and REST:

- **Internal bus (`/ws/bus`, loopback only):** Connects `gk-gamehost`, `gk-perception`, and `gk-actions`, routing status heartbeats, media packets, taps, scenes, and live battle feeds.
- **RPC socket (`/ws/rpc`):** Connects browsers and CLI tools—streaming status, scenes, action logs, queue state, `exam-live`, and `produce` live telemetry updates while accepting human taps, game start/stop controls, and action requests.
- **Per-viewer media socket (`/ws/media`):** Each open browser tab gets its own hardware video encoder (H.264, HEVC, VP9, or JPEG) and optional Opus audio stream. Congestion is measured via per-frame browser ACKs rather than TCP backpressure (since `tailscale serve` buffers locally), so a slow mobile viewer steps down its own bitrate and resolution without affecting anyone else.
- **Read-only data & emulator APIs:** Serves `/api/frame.jpg`, `/api/zukan`, `/api/memories`, `/api/road/overview`, `/api/road/traces`, `/api/produce/live`, `/api/produce/runs`, `/api/lab/summary`, `/api/host/status`, and the in-memory `/api/exam/*` emulator.

## FIFO action queue (`gk-actions`)

`gk-actions` runs named automation procedures (`daily`, `fee`, `presents`, `missions`, `work`, `contest`, `road-clear`, `road-play`, `road-scout`, `road-memories`, `zukan-*`, `produce-scout`, `produce-play`) and maintains an in-memory **FIFO run queue** (`action-queue` topic and `/api/actions/queue` REST routes):

- Queueing a procedure starts it immediately if idle, or appends it to the queue if another run is active.
- Finishing a run automatically advances to the next queued job while the game is running.
- Cancelling an active run defaults to advancing to the next queued item (`clear_queue: false`), or clears the entire queue on request (`clear_queue: true`).
- If the game stops or restarts mid-run, the active run aborts safely without blindly draining the rest of the queue.

## The `:7000` web console

The React console (`web/`) is styled like a native desktop app—resizable split panes, collapsible inspector panels, a compact sidebar (collapsing to a top strip on phones), and per-browser layout persistence in `localStorage`.

| View | Route | What it shows |
|---|---|---|
| **Live** | `#/live` | Low-latency WebCodecs (HTTPS) or MSE video + Opus audio, animated blue **Action cursor** showing the bot's taps/scrolls in real time, OCR element overlay, Audit log, Actions launcher & queue, and a collapsible **Produce / Battle Assist** panel beside the stream that auto-switches between live produce state (week progress, Vo/Da/Vi vitals, drinks/items/deck, ranked picks & deltas, decision log) and live battle rankings/score fan charts during active lessons, exams, or Road stages. |
| **Road** | `#/road` | All-idol × stages 1–27 star/clear matrix with Stage-24 max-score highlight, rival targets, deal draw-order counts, recent trace links, and one-click `Clear`, `Climb → 27`, `Scout`, and `Memories` actions. |
| **Produce** | `#/produce` | Persisted M4 `定期公演『初』 レジェンド` runs with quick-launch buttons (`Scout Screen`, `Dry-Run 初 Legend`), weekly Vo/Da/Vi/Stamina/P-points header, active deck & P-drink badges, **Guard Audit** panel highlighting any blocked taps, and chronological pick/step timelines. |
| **P図鑑** | `#/zukan` | Searchable, filterable Finder grid of scraped skill cards, P items, and P drinks alongside their compiled JSON rules and base/`+` links. |
| **Memories** | `#/memories` | Per-idol memory catalogue grouped by P idol, paired with the offline set ranker's cached top sets, greedy/race score ranges, deck diffs vs ステージ総合力, and preview-verified multipliers. |
| **Emulator** | `#/emulator` | Interactive battle sandbox backed by the Rust engine—load any saved stage or `gakumas-bench` problem, step through turns, override hands, inspect score fan charts, and run live recommendations or autoplay. |
| **Replays** | `#/replays` | Step-by-step playback of recorded アイドルへの道 traces comparing real HUD readings against the engine's replay, with one-click handoff into `#/emulator` at any exact turn. |
| **Lab** | `#/lab` | Read-only engine diagnostics: `master_pin.json` sync status and 35 master constants, Rule DB coverage, `gakumas-bench` conversion & solver-vs-`hiro` scorecards, and trace fidelity metrics. |
| **Host** | `#/host` | Live service and box health: status, PID, RSS, uptime, and restart-safety notes for all 8 `gk-*` systemd units (including `gk-gamehost-adb`), an **Android ADB Device** card (model/serial/Android version, battery & charging, temperature, viewport/override size, audio source, packet/decoded frame counters) when running on ADB, disk/RAM usage, Rust `gk_py` runtime info, and an allowlisted `journalctl` log viewer. |
