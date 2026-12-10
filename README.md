<img src="assets/icon.svg" width="64" height="64" alt="">

# gakumas

An ML agent and live AI advisor that plays 学マス (*Gakuen Idolmaster*, DMM PC version) on a headless Linux box. Created in [T3 Code](https://t3.codes).

## Documentation

Documentation is split by audience:

- **[`about/`](about/README.md) is for humans** — plain-English overview, system diagram, and one readable page per component (display & host, perception, Rust exam engine, search & ML, Road agent, Produce agent, gateway & console, roadmap).
- **[`docs/`](docs/architecture.md) is for agents** — reproducible machine setup, wire protocols, display/Proton quirks, and low-level implementation details.

### For humans ([`about/`](about/README.md))

- [Overview & component index](about/README.md)
- [Display & Game Host](about/display-and-gamehost.md)
- [Perception](about/perception.md)
- [Exam Engine](about/exam-engine.md)
- [Search & ML](about/search-and-ml.md)
- [Road Agent (アイドルへの道)](about/road-agent.md)
- [Produce Agent (定期公演『初』 レジェンド)](about/produce-agent.md)
- [Gateway & Web Console](about/gateway-and-console.md)
- [Roadmap (M1–M5)](about/roadmap.md)

### For agents ([`docs/`](docs/architecture.md))

- [Setup from scratch](docs/setup.md)
- [Display and rendering](docs/display.md)
- [Architecture and protocol](docs/architecture.md)
- [Roadmap (M1–M5)](docs/roadmap.md)
- [Agent rules](AGENTS.md)

Quick start on a set-up box: `systemctl --user start gk-gateway gk-gamehost gk-perception gk-actions`, then open `http://<tailnet-ip>:7000`.
