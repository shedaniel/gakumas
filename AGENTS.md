# 学マス agent

An ML agent that plays 学マス (Gakuen Idolmaster, DMM PC version) on this headless Arch box. The game runs under DW-Proton on a GPU-backed virtual display. A game host captures and drives it, and a gateway serves a web console on `:7000`.

## Document everything

The docs must let a new agent rebuild and run this whole setup from them alone, without reading code. Treat docs as part of every change:

- A new package, path, unit, env var, port, command or manual step goes into [docs/setup.md](docs/setup.md) in the same change.
- A finding about display, rendering, Wine/Proton or the game goes into [docs/display.md](docs/display.md), including dead ends and why they failed.
- A new or changed process, endpoint, message or protocol field goes into [docs/architecture.md](docs/architecture.md).
- A one-off experiment that worked becomes a script under `tools/` and a line in the docs. A scratchpad that gets wiped is not a record.

A change is done when someone following the docs on a fresh box would end up with the same result.

## Where things are

| Need | Read |
|---|---|
| Set up a box, install, log in, enable services | [docs/setup.md](docs/setup.md) |
| Game won't render, is slow, exits, or the display changes | [docs/display.md](docs/display.md) |
| Units, code layout, wire protocol, streaming | [docs/architecture.md](docs/architecture.md) |
| Plan for recorder, labeller, perception, agent, CNN and policy (M2–M5) | [docs/roadmap.md](docs/roadmap.md) |
| Web console UI work | [web/AGENTS.md](web/AGENTS.md) |

## Working on the live box

- The game may be mid-download (セットアップ中 / データダウンロード中). Check `/api/frame.jpg` before restarting the game or the display.
- Restarting `gk-gamehost` is safe, because it adopts the running game. Restarting `gk-display` or `gk-compositor` kills the game.
- The gateway has no auth on purpose, because it is only reachable on the tailnet.
- DMM credentials never pass through the agent. The user logs in on their own machine and pastes back a one-time code ([docs/setup.md](docs/setup.md) §3).
