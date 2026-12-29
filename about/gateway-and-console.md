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

`gk-actions` runs named automation procedures (`daily`, `fee`, `presents`, `missions`, `work`, `contest`, `road-clear`, `road-play`, `road-scout`, `road-memories`, `zukan-*`, `produce-scout`, `produce-play`, `produce-abandon`, `produce-memory`) and maintains an in-memory **FIFO run queue** (`action-queue` topic and `/api/actions/queue` REST routes):

- Queueing a procedure starts it immediately if idle, or appends it to the queue if another run is active.
- Finishing a run automatically advances to the next queued job while the game is running.
- Cancelling an active run defaults to advancing to the next queued item (`clear_queue: false`), or clears the entire queue on request (`clear_queue: true`).
- If the game stops or restarts mid-run, the active run aborts safely without blindly draining the rest of the queue.

## The `:7000` web console

The React console (`web/`) is styled like a native desktop app—resizable split panes, collapsible inspector panels, a compact sidebar (collapsing to a top strip on phones), and per-browser layout persistence in `localStorage`.

| View | Route | What it shows |
|---|---|---|
| **Live** | `#/live` | Low-latency WebCodecs (HTTPS) or MSE video + Opus audio, animated blue **Action cursor** showing the bot's taps/scrolls in real time, OCR element overlay, Audit log, Actions launcher & queue, and a collapsible **Produce / Battle Assist** panel beside the stream that auto-switches between live produce state (week progress, Vo/Da/Vi vitals, drinks/items/deck, scored decisions and recent steps) and live battle rankings/score fan charts during active lessons, exams, or Road stages. |
| **Road** | `#/road` | All-idol × stages 1–27 star/clear matrix with Stage-24 max-score highlight, rival targets, deal draw-order counts, recent trace links, and one-click `Clear`, `Climb → 27`, `Scout`, and `Memories` actions. |
| **Produce** | `#/produce` | Persisted M4 `定期公演『初』 レジェンド` runs with quick-launch buttons (`Scout Screen`, `Dry-Run 初 Legend`), weekly Vo/Da/Vi/Stamina/P-points header, a **Decisions** comparison, active deck & P-drink badges, **Guard Audit** panel highlighting any blocked taps, and chronological pick/step timelines. |
| **P図鑑** | `#/zukan` | Searchable, filterable Finder grid of scraped skill cards, P items, and P drinks alongside their compiled JSON rules and base/`+` links. |
| **Memories** | `#/memories` | Per-idol memory catalogue grouped by P idol, paired with the offline set ranker's cached top sets, greedy/race score ranges, deck diffs vs ステージ総合力, and preview-verified multipliers. |
| **Emulator** | `#/emulator` | Interactive battle sandbox backed by the Rust engine—load any saved stage or `gakumas-bench` problem, step through turns, override hands, inspect score fan charts, and run live recommendations or autoplay. |
| **Replays** | `#/replays` | Step-by-step playback of recorded アイドルへの道 traces comparing real HUD readings against the engine's replay, with one-click handoff into `#/emulator` at any exact turn. |
| **Lab** | `#/lab` | Read-only engine diagnostics: `master_pin.json` sync status and 35 master constants, Rule DB coverage, `gakumas-bench` conversion & solver-vs-`hiro` scorecards, and trace fidelity metrics. |
| **Host** | `#/host` | Live service and box health: status, PID, RSS, uptime, and restart-safety notes for all 8 `gk-*` systemd units (including `gk-gamehost-adb`), an **Android ADB Device** card (model/serial/Android version, battery & charging, temperature, viewport/override size, audio source, packet/decoded frame counters) when running on ADB, disk/RAM usage, Rust `gk_py` runtime info, and an allowlisted `journalctl` log viewer. |

## Listening to the game

On **Live**, use the speaker over HTTPS to turn sound on for this tab. Audio starts about 280 ms behind the picture so short bursts of late packets can play smoothly. Video and input stay live. The buffer grows after a gap and gradually shrinks when playback settles.

Under **Advanced**, **Sound** shows the incoming rate and queued time including speaker latency. **Audio buffer** shows the target delay, how often the player had to refill and how many decoded chunks it skipped to catch up. These counters reset when the player is recreated. If audio still crackles with steady counters, check the [Linux game audio path](display-and-gamehost.md).

## Following the weekly Produce forecast

In **Live → Produce** or a saved **Produce** run, **予測評価値** appears as soon as one week has a live-ops estimate. Since Wave 69A, the weekly forecast is derived **directly from the controller's live decisions** with zero separate web-only background predictor:

- **Weeks 1–17 (`Terminal`):** Taken directly from the winning choice's `produce_terminal` evaluation (and its already-simulated `grades` distribution, requiring zero extra simulations).
- **Week 18 (`Final Retry`):** Taken directly from `produce_final_retry`'s evaluation before deciding whether to keep or retry the final exam.
- **Legacy fallback:** Older pre-Wave-69A runs without live-ops records still display their saved legacy weekly series.

The dashed line tracks the average. The shaded band covers the middle 80% of simulated outcomes (`p10`–`p90`). Horizontal lines mark grade cutoffs. A filled dot means a live-ops **Terminal** / **Final Retry** point (or legacy **Live**), an open dot means a **Replay** from recorded observations, and a blue diamond marks the recorded **Final** evaluation. Missing weeks break the line. A lone forecast shows its range as a vertical bar.

Hover or tap a week to see its numbers, source (`Terminal` or `Final Retry`), and winning decision label below the plot. With the chart focused, use the arrow keys to move by week, Home and End for W1 and W18, or Escape to follow the latest forecast again.

## Reading a Produce decision

Open **Live → Produce** or choose a run in **Produce**. The arrows move between decisions. The menu jumps to a week and step. Reading an older choice pauses automatic selection until you return to **Latest**. Routine taps stay in Recent steps or Timeline.

**Final Produce 評価値** compares the predicted final evaluation of each choice on one scale. The dot is the average across simulations. The whiskers show the 95% confidence interval for that average. The interval reflects sampling uncertainty under the assumed remaining weeks. A single run can finish well outside those whiskers. The agent still follows its recorded decision policy, so the check can appear beside a lower predicted mean. Hover, tap or focus a plot for the number of simulations and, when available, the middle 80% of simulated outcomes (p10–p90). **No estimate** means the run has no usable interval for that choice.

In Live → Produce and saved decisions, the grade beside the mean uses the exact score before rounding. Dashed lines mark grade cutoffs. **A+ only** keeps the entire mean interval in A+. **A+ → S** means the interval includes values on both sides of 13,000. Exactly 13,000 counts as S. Plot details show the gap from the mean to the next grade and the separate grade range for individual outcomes. For example, the week 14 replay averages 12,299.19, about 701 points short of S. Its mean interval stays in A+ while the middle 80% of simulated runs spans A through S.

The check identifies the option in the recorded decision. **Preview** marks an answer under inspection. **Waiting** means the agent still needs evidence. **Confirmation** identifies the answer chosen after comparison. None of these labels proves receipt of a reward. Open the info icon for scoring details or **All … options** for a longer list.

- **Priority** ranks weekly activities and event responses separately. **Unscored** means the agent lacked enough evidence for a rating. Unknown effects can differ even if an older log recorded zero for every title.
- **Avg. gain vs unchanged** is the estimated change in points for the upcoming exam, usually the midterm until cleared and the final afterwards. It does not measure a single move or the final Produce evaluation. P-item offers use the lowest projected offer as their reference. When a decision lacks final evaluation forecasts, the exam plot shows negative gains to the left, positive gains to the right and, where available, one standard error (±1 SE) around the gain. An ≈ marks a baseline recovered from rounded estimates. The gap beside a recommendation compares it with the best other available option.
- **Stats** tracks recorded Vo, Da and Vi by step in this run when they change. Hover or tap a point, or focus the chart and use the arrow keys. Home selects the first reading and End returns to the latest.
- **Reroll** compares the expected improvement over the best offer with the margin required to spend a reroll.
- **Avg. move value** is the solver’s average rating for each move across simulations. It can differ from exam points. Battle comparisons are live only.
- **Lesson value** includes the estimated lesson reward and resources saved for later. Saving a drink can make a lower-scoring move the better choice. Small differences between Perfect finishes can reflect remaining HP and how soon the lesson ends. **Score details** shows a separate average score when available.

In **Produce** and **Live → Produce**, expand **Deck**, **P-Items** or **P-Drinks**. A deck row groups identical copies and keeps upgrades separate. The header counts every card. **Live → Battle** keeps the order of each pile and shows remaining uses on limited items. A confirmed drink use marks its slot **Used** during the battle, even if another slot holds the same drink.

In **Decisions** and **Live → Battle**, the chosen move and ranked options show the same catalogue art as the inventory. Open a card, drink or item directly from its name or icon. The preview keeps the drink slot and upgrade level. A known shortened name such as 発勝負 appears as 一発勝負. Skip and reroll have their own symbols.

Hover an icon or row to see its effects. Click, tap or press Enter to keep the preview open. Tab to a status for its explanation or select **原文** for the game text when available. Escape or a click outside dismisses the preview.

In **Live → Battle** the same Produce move list includes cards, drinks and Skip. **Pending** means the agent has picked a move. **Played** appears after confirmation and follows any change to the move.

**Drink forecast** shows what each drink was worth saving at the start of a lesson. The number beside a drink is its estimated **Keep value** in lesson stat points, adjusted for later offers before the named exam. Higher means more reason to save it. Open **Details** to compare the exam value before that adjustment, the chance of replacement and the weeks with expected offers. The list keeps its original order even after a drink is used. If a lesson resumes, the new forecast starts with the remaining drinks. The forecast also appears in **Live → Battle** during a lesson. Saved lessons show it when the run recorded it.

On a stopped run, the notice above Decisions shows the saved reason when present. For older logs ending in at least three matching plans, it shows how many times the agent planned the same action on the same screen. Plans do not prove the game received a tap.

A reroll leaves the current offers unchecked. Older logs can only show the scores they recorded.
