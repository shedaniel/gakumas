#!/usr/bin/env python3
"""Report the end of one Produce controller. Receive gateway events only."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import json
import time

import websockets
from websockets.exceptions import WebSocketException

URL = "ws://127.0.0.1:7000/ws/rpc"


@dataclass
class Watch:
    # A positive cutoff arms for a new run and ignores all previous snapshots.
    cutoff: float = 0.0
    action: tuple[int, float] | None = None
    latest: dict = field(default_factory=dict)
    last_step: str = ""
    activity: float = field(default_factory=time.monotonic)
    ended: float | None = None
    terminal: str | None = None

    def report(self, state, reason):
        return {"event": "produce_watch", "state": state,
                "action": self.action[0] if self.action else None,
                "started": self.action[1] if self.action else None,
                **self.latest, "reason": reason}

    def event(self, msg):
        p = msg.get("payload") or {}
        topic = msg.get("topic")
        if topic == "layers" and not p.get("actions") and (self.action or not self.cutoff):
            return self.report("unavailable", "actions layer disconnected")
        if topic == "action-run":
            identity = (p["id"], p["started"])
            if self.action and identity != self.action:
                if self.terminal:
                    return self.report(self.terminal, self.last_step)
                return self.report("replaced", "a different controller action started")
            if p.get("proc") != "produce-play" or identity[1] < self.cutoff:
                return None
            self.action = identity
            self.activity = time.monotonic()
            if p.get("steps"):
                self.last_step = p["steps"][-1].get("text", "")[:500]
            state = p["state"]
            if state != "running":
                # A safe stop is a successful function return at the action
                # layer, including early exits before the first saved JSON.
                if state == "done":
                    if self.last_step.startswith("stopped safely"):
                        state = "stopped"
                    elif self.last_step.startswith("reached max_steps"):
                        state = "max_steps"
                    elif self.latest.get("status") in {"stopped", "guard_blocked", "failed", "max_steps"}:
                        state = self.latest["status"]
                # On connection the cached action arrives before the cached
                # Produce details. Allow one second to attach them, even if
                # this failure happened before any JSON was persisted.
                self.terminal = state
                if self.latest:
                    return self.report(state, self.last_step)
                self.ended = self.activity
        elif topic == "produce" and self.action:
            if (p.get("updated") or 0) < self.action[1]:
                return None
            if self.latest.get("run_id") and p.get("run_id") != self.latest["run_id"]:
                return self.report("replaced", "Produce run changed")
            self.latest = {k: p.get(k) for k in ("run_id", "week", "step", "screen", "status", "in_battle")}
            self.activity = time.monotonic()
            if self.terminal:
                state = self.terminal
                if state == "done" and p.get("status") in {"stopped", "guard_blocked", "failed", "max_steps"}:
                    state = p["status"]
                return self.report(state, self.last_step)
            if p.get("active") is False:
                self.ended = self.activity
        return None

    def timeout(self, now, quiet):
        if self.ended is not None and now - self.ended >= 1:
            return self.report(self.terminal or self.latest.get("status") or "inactive", self.last_step)
        elapsed = now - self.activity
        if not self.action and not self.cutoff and elapsed >= 3:
            return self.report("idle", "no Produce action in gateway snapshot")
        if elapsed >= quiet:
            return self.report("quiet", f"no controller progress in {quiet:g}s; stop not confirmed")
        return None


async def watch(next_run: bool, quiet: float):
    tracker = Watch(cutoff=time.time() if next_run else 0)
    try:
        async with websockets.connect(URL, max_size=None, open_timeout=5, close_timeout=1) as ws:
            print(json.dumps({"event": "armed", "mode": "next" if next_run else "current"}), flush=True)
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                except asyncio.TimeoutError:
                    raw = None
                if raw is not None:
                    previous = tracker.action
                    result = tracker.event(json.loads(raw))
                    if result:
                        return result
                    if previous is None and tracker.action:
                        print(json.dumps({"event": "attached", "action": tracker.action}), flush=True)
                result = tracker.timeout(time.monotonic(), quiet)
                if result:
                    return result
    except (OSError, WebSocketException, asyncio.TimeoutError, KeyError, ValueError) as exc:
        return tracker.report("unavailable", str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next", action="store_true", help="ignore old reports and arm before the next run")
    parser.add_argument("--quiet", type=float, default=120, help="seconds without progress before an advisory")
    args = parser.parse_args()
    if not args.quiet > 0:
        parser.error("--quiet must be positive")
    result = asyncio.run(watch(args.next, args.quiet))
    print(json.dumps(result, ensure_ascii=False), flush=True)
    raise SystemExit(0 if result["state"] == "done" else 1)


if __name__ == "__main__":
    main()
