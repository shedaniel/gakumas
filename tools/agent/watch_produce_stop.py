#!/usr/bin/env python3
"""Report the end of one Produce controller. Receive gateway events only."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import json
import hashlib
import os
import re
from pathlib import Path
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


class EvidenceWatch:
    """Incremental read only. Never echo recognition text or account details."""

    def __init__(self, data):
        self.data = data
        self.offset = self.seq = 0
        self.started = self.image = self.closed = False
        self.corrupt = False

    def read(self, run_id):
        if self.corrupt:
            return "recording corrupt"
        if not run_id or not re.fullmatch(r"[\w-]+", run_id):
            return "waiting for run ID"
        folder = self.data/"produce/evidence"/run_id
        path = folder/"events.jsonl"
        if not path.is_file():
            return "waiting for recording"
        try:
            with path.open("rb") as f:
                f.seek(self.offset)
                for line in iter(f.readline,b""):
                    if not line.endswith(b"\n"):
                        break
                    event = json.loads(line)
                    self.offset = f.tell()
                    if event["seq"] != self.seq+1:
                        self.corrupt=True
                        return "recording sequence gap"
                    self.seq += 1
                    if self.seq == 1:
                        self.started = (event["event"] == "start" and event["run_id"] == run_id
                                        and event.get("mode") == "full" and event["version"] == 1)
                        if not self.started:
                            return "wrong capture mode or identity"
                    if event["event"]=="scene" and (image:=event.get("image")) and not self.image:
                        name = image["file"]
                        if not re.fullmatch(r"scene-\d{3,4}\.png", name):
                            return "invalid scene receipt"
                        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=image["sha256"]:
                            self.corrupt=True
                            return "scene receipt mismatch"
                        self.image = True
                    if event["event"]=="end":
                        if (event.get("run_id")!=run_id or event.get("dropped") or not event.get("run_sha256")
                                or event.get("status")!="done"):
                            self.corrupt=True
                            return "incomplete recording"
                        snapshot = self.data/"produce/runs"/(run_id+".json")
                        if hashlib.sha256(snapshot.read_bytes()).hexdigest()!=event["run_sha256"]:
                            return "checkpoint receipt mismatch"
                        self.closed = True
            if not self.started or not self.image:
                return "waiting for first verified image"
        except (OSError, KeyError, ValueError, TypeError):
            return "recording unreadable"
        return None


async def watch(next_run: bool, quiet: float, *, evidence=None):
    tracker = Watch(cutoff=time.time() if next_run else 0)
    announced = set()
    advisory = 0.0
    last_check = 0.0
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
                        if evidence and tracker.action and result["state"]=="done":
                            for _ in range(10):
                                issue=evidence.read(tracker.latest.get("run_id"))
                                if issue or evidence.closed:
                                    break
                                await asyncio.sleep(.25)
                            if issue or not evidence.closed:
                                return tracker.report("recording_incomplete",issue or "no terminal receipt")
                        return result
                    if previous is None and tracker.action:
                        print(json.dumps({"event": "attached", "action": tracker.action}), flush=True)
                now=time.monotonic()
                if evidence and tracker.action and now-last_check>=2:
                    last_check=now
                    issue=evidence.read(tracker.latest.get("run_id"))
                    if issue and time.time()-tracker.action[1]>=20 and issue not in announced:
                        print(json.dumps(tracker.report("capture_alert",issue)),flush=True)
                        announced.add(issue)
                    if not issue and "first image" not in announced:
                        print(json.dumps(tracker.report("capture_started","first image digest verified")),flush=True)
                        announced.add("first image")
                result = tracker.timeout(now, quiet)
                if result:
                    if evidence and result["state"]=="quiet":
                        if tracker.action and now-advisory>=quiet:
                            print(json.dumps(result,ensure_ascii=False),flush=True)
                            advisory=now
                        continue
                    if evidence and result["state"]=="done" and not evidence.closed:
                        issue=evidence.read(tracker.latest.get("run_id"))
                        if issue or not evidence.closed:
                            return tracker.report("recording_incomplete",issue or "missing terminal receipt")
                    return result
    except (OSError, WebSocketException, asyncio.TimeoutError, KeyError, ValueError) as exc:
        return tracker.report("unavailable", str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--next", action="store_true", help="ignore old reports and arm before the next run")
    parser.add_argument("--quiet", type=float, default=120, help="seconds without progress before an advisory")
    parser.add_argument("--require-full",action="store_true",help="check first image and end receipts; keep listening through quiet alerts")
    args = parser.parse_args()
    if not args.quiet > 0:
        parser.error("--quiet must be positive")
    data = Path(os.getenv("GK_DATA",Path(__file__).resolve().parents[2]/"data"))
    result = asyncio.run(watch(args.next, args.quiet,evidence=EvidenceWatch(data) if args.require_full else None))
    print(json.dumps(result, ensure_ascii=False), flush=True)
    raise SystemExit(0 if result["state"] == "done" else 1)


if __name__ == "__main__":
    main()
