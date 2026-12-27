# 学マス agent

An ML agent that plays 学マス (Gakuen Idolmaster, DMM PC version) on this headless Arch box. The game runs under DW-Proton on a GPU-backed virtual display. A game host captures and drives it, and a gateway serves a web console on `:7000`.

## Orchestration and publishing

The main agent (the one talking to the human) must not do anything other than trivial jobs — it must orchestrate, delegate non-trivial implementation, investigation, and supervision to subagents or delegated tasks, integrate verified results, and push every few coherent commits once verified. Subagents and delegated tasks must not push.

## Code quality and Critic reviews

- **Fast live-ops loop:** During an active live produce run, prioritize diagnosis → fix → fast saved-frame replay → resume the live run immediately, then run the full test suite and independent Critic review in parallel before pushing to `origin/main`.
- **No tech debt in Critic reviews:** Every Critic review must explicitly check and fail commits that introduce tech debt — including band-aid / symptom-specific workarounds instead of fixing the root cause, DRY violations (copy-pasted OCR normalization, guard logic, or parsing that should reuse or extract a shared helper across modules or Rust/Python), dead code or stray unrelated edits, weakened fail-closed guards, or hardcoded coordinates/names.

## Document everything

The docs must let a new agent rebuild and run this whole setup from them alone, without reading code. Treat docs as part of every change:

- A new package, path, unit, env var, port, command or manual step goes into [docs/setup.md](docs/setup.md) in the same change.
- A finding about display, rendering, Wine/Proton or the game goes into [docs/display.md](docs/display.md), including dead ends and why they failed.
- A new or changed process, endpoint, message or protocol field goes into [docs/architecture.md](docs/architecture.md).
- A one-off experiment that worked becomes a script under `tools/` and a line in the docs. A scratchpad that gets wiped is not a record.
- Keep **`about/`** (human-facing overview and per-component docs, indexed at [about/README.md](about/README.md)) up to date alongside **`docs/`** (agent-facing technical specs and runbooks) whenever a component, capability, benchmark, or milestone changes.
- Every wave delegate must save its concise step report to `docs/waves/wave-<id>.md` and add a reverse-chronological row to [docs/waves/README.md](docs/waves/README.md).

A change is done when someone following the docs on a fresh box would end up with the same result.

## Strategic decisions

Prefer the move with the best calculated outcome among legal alternatives using current evidence. Actively improve evaluations to find stronger moves, including ones people miss. Treat human SS+ runs as hypotheses and comparisons, never as labels, ceilings, required strategies or ground truth. Prioritize higher live scores today and promote changes on evidence from matched tests.

Hardcoded strategic choices are allowed only if you document their scope, rationale, effect and limitations, and how to validate them in [docs/decision-policy.md](docs/decision-policy.md) in the same change. User constraints, game mechanics, legal-action checks and mandatory safety guards define what is allowed and must be respected regardless of score.

## Language boundary (Rust core vs Python glue)

- **Shared Rust core (`crates/`):** All portable domain logic belongs in Rust crates — battle simulation and search (`gk-rules`, `gk-exam`), distilled ML policy inference (`distill.rs`), and stabilized produce logic (planned `gk-produce`: masterdata loading, decision/scoring, safety guardrails, and pure OCR-box → structured-screen parsing/classification). Exposing one core via `gk-py` (PyO3) for desktop automation and JNI/UniFFI for a future untethered Android companion advisor avoids duplicated effort.
- **Python (`server/gk/`):** Reserved for thin desktop host/gateway/action glue (`gk-gamehost`, `gk-gateway`, `gk-actions`, X11/ADB transport, live tap loops) and **quick prototyping** (e.g., iterating rapidly against live screens). Once a Python prototype stabilizes, port its pure domain, decision, and parsing logic into `crates/` and retire the duplicate Python implementation (just as `sim.py` and `search.py` were retired into `gk-exam`).

## Where things are

`about/` is for humans (plain-English overview and per-component guides); `docs/` is for agents (reproducible specs, protocols, and runbooks).

| Need | Audience | Read |
|---|---|---|
| Plain-English overview & per-component docs | Humans | [about/README.md](about/README.md) |
| Set up a box, install, log in, enable services | Agents | [docs/setup.md](docs/setup.md) |
| Game won't render, is slow, exits, or the display changes | Agents | [docs/display.md](docs/display.md) |
| Units, code layout, wire protocol, streaming | Agents | [docs/architecture.md](docs/architecture.md) |
| Detailed milestone exit criteria and workstreams (M1–M5) | Agents | [docs/roadmap.md](docs/roadmap.md) |
| Track wave progress, CRN results, and per-wave reports | Agents | [docs/waves/README.md](docs/waves/README.md) |
| Live Produce run index, personal bests, and run highlights | Agents & Humans | [docs/runs/README.md](docs/runs/README.md) |
| Web console UI work | Agents | [web/AGENTS.md](web/AGENTS.md) |

## No hardcoded coordinates

Never tap, crop or read at a fixed pixel position. Find every target on the current frame: by OCR text from perception or `/api/scene`, by template or detector match, or by layout derived from detected anchors (for example, a row's offset from a found header). Hardcoded points break when the backend (Android vs DW-Proton), the resolution, the device or the game's layout changes, and the account is real, so a mis-tap can spend things. If a target can't be found, stop and report; never fall back to a fixed point. Existing hardcoded coordinates are debt: replace them when you touch that code.

## Live Ops and game input

Only the automated controller may interact with the game. No agent, including Live Ops, may manually tap, click, swipe, press keys or otherwise drive the game, even to clear a dialog, recover a run or test a fix. Use read-only observations for diagnosis.

Monitor controller action results automatically for failures, blocked decisions, repeated screens and missing progress. When progress stops, promptly identify the exact paused screen and failed decision, fix the underlying controller, and test the fix against the saved screen and action history. Resume only through the guarded controller when the repair is verified. If recovery is still blocked, report the blocker and keep the game paused. Preserve all account protections, input guards and existing authorization boundaries.

## Working on the live box

- The game may be mid-download (セットアップ中 / データダウンロード中). Check `/api/frame.jpg` before restarting the game or the display.
- Restarting `gk-gamehost` is safe, because it adopts the running game. Restarting `gk-display` or `gk-compositor` kills the game.
- The gateway has no auth on purpose, because it is only reachable on the tailnet.
- DMM credentials never pass through the agent. The user logs in on their own machine and pastes back a one-time code ([docs/setup.md](docs/setup.md) §3).
